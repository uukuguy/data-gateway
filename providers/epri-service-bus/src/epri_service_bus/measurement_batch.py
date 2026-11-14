"""Bounded, resumable source queries; never recompute source feature values."""
from datetime import timedelta
import hashlib
import json
import math
import time

from pydantic import Field

from data_gateway.contracts import gap, result, validate_window
from .measurement import METHODS, SourceError
from .measurement_api import MeasurementObject, MeasurementRequest, PREFIX, live_methods, prepare, query


class BatchRequest(MeasurementRequest):
    ids: list[MeasurementObject] = Field(min_length=1, max_length=500)


def plan(gateway, service, method, request):
    req = BatchRequest.model_validate(request)
    start, end = validate_window(req.startTime, req.endTime)
    if end-start > timedelta(days=31):
        raise ValueError('Batch window must not exceed 31 days')
    keys = [(obj.sgDevId, obj.sgStId or '') for obj in req.ids]
    if len(keys) != len(set(keys)):
        raise ValueError('Duplicate source object keys')
    if service not in METHODS or method not in METHODS[service]:
        raise ValueError('Unknown source method')
    feature = 'Calculate' in service
    advertised = {service: {method: PREFIX+('CalMeasDataRequest' if feature else 'MeasDataRequest')}}
    source = req.model_dump(exclude_none=True)
    # Validate source semantics without imposing the unsplit request's scan size.
    probe = {**source, 'ids': source['ids'][:1], 'endTime': min(end,start+timedelta(milliseconds=1)).isoformat()}
    prepare(gateway, service, method, probe, advertised)
    minute_series = not feature and req.interval != 101
    input_seconds = 1 if req.interval == 101 else (60 if req.dataType in {10,11} else (req.interval or 1)*60)
    step_seconds = req.timeSpace*60 if minute_series else None
    width = min(50, gateway.limits.max_output_points)
    if minute_series:
        # A full output step can consume several source records.
        width = min(width, max(1, gateway.limits.max_scan_points // math.ceil(step_seconds/input_seconds)))
    chunks = []
    for index in range(0, len(source['ids']), width):
        ids = source['ids'][index:index+width]
        if minute_series:
            scan_span = gateway.limits.max_scan_points // len(ids) * input_seconds
            output_span = gateway.limits.max_output_points // len(ids) * step_seconds
            span = math.floor(min(scan_span,output_span)/step_seconds)*step_seconds
            if span < step_seconds and (end-start).total_seconds() > min(scan_span, output_span):
                raise ValueError('A source sampling step exceeds page limits; increase configured limits')
            duration = timedelta(seconds=span) if span else end-start
        else:
            # Unknown second-step semantics and source feature buckets are never repartitioned in time.
            duration = end-start
        cursor = start
        while cursor < end:
            stop = min(end, cursor+duration)
            part = {**source, 'ids':ids, 'startTime':cursor.isoformat(), 'endTime':stop.isoformat()}
            prepare(gateway, service, method, part, advertised)
            scan = 0 if feature else math.ceil((stop-cursor).total_seconds()/input_seconds)*len(ids)
            chunks.append((part, scan))
            if len(chunks) > 10000:
                raise ValueError('Batch plan exceeds 10000 chunks; narrow the request')
            cursor = stop
    identity = {'version':1, 'service':service, 'method':method, 'request':source,
                'max_scan_points':gateway.limits.max_scan_points, 'max_output_points':gateway.limits.max_output_points}
    fingerprint = hashlib.sha256(json.dumps(identity, sort_keys=True, separators=(',',':')).encode()).hexdigest()
    return chunks, fingerprint


def query_batch(gateway, service, method, request, max_chunks=4, offset=0, plan_id=None, *, deadline=None):
    started = time.monotonic()
    if type(max_chunks) is not int or not 1 <= max_chunks <= 20 or type(offset) is not int or offset < 0:
        raise ValueError('max_chunks must be 1..20 and offset must be nonnegative')
    chunks, fingerprint = plan(gateway, service, method, request)
    if offset >= len(chunks) or (offset and plan_id != fingerprint) or (plan_id is not None and plan_id != fingerprint):
        raise ValueError('Invalid offset or changed batch plan; restart from offset 0')
    deadline = min(started + gateway.limits.max_query_seconds, deadline) if deadline is not None else started + gateway.limits.max_query_seconds
    entries = []
    failed = []
    records = scanned = attempted = succeeded = failed_requests = 0
    next_offset = offset
    gaps = []
    stop_reason = 'page_chunk_limit'
    try:
        remaining = deadline-time.monotonic()
        if remaining <= 0:
            raise SourceError('source_timeout', 'Batch time budget exhausted before discovery')
        advertised = live_methods(gateway, timeout=remaining)
        # Check live registration once before executing any chunk.
        prepare(gateway, service, method, chunks[offset][0], advertised)
        for index in range(offset, min(len(chunks),offset+max_chunks)):
            part, estimate = chunks[index]
            remaining = deadline-time.monotonic()
            if remaining <= 0:
                stop_reason = 'time_budget'
                break
            if scanned + estimate > gateway.limits.max_scan_points:
                stop_reason = 'scan_budget'
                break
            if records >= gateway.limits.max_output_points:
                stop_reason = 'output_budget'
                break
            packet = query(gateway, service, method, part, advertised=advertised, timeout=remaining,
                           output_limit=gateway.limits.max_output_points-records)
            entries.append({'index':index, 'request':part, 'result':packet})
            scanned += estimate
            records += (packet.get('data') or {}).get('record_count',0)
            access = packet['provenance']['source_access']
            attempted += access['attempted_requests']
            succeeded += access['successful_requests']
            failed_requests += access['failed_requests']
            if packet['status'] == 'error':
                failed.append(index)
            for item in packet.get('gaps',[]):
                gaps.append({**item, 'scope':{**item.get('scope',{}), 'chunk_index':index}})
            next_offset = index+1
    except SourceError as error:
        stop_reason = 'discovery_failed'
        gaps.append(gap(error.reason,str(error)))
    exhausted = next_offset == len(chunks)
    if not exhausted:
        gaps.append(gap('batch_incomplete', 'Continue with unchanged request, plan_id and next_offset; failed chunks are not retried',
                        stop_reason=stop_reason))
    data = {'plan_id':fingerprint, 'total_chunks':len(chunks), 'offset':offset,
            'next_offset':None if exhausted else next_offset, 'plan_exhausted':exhausted,
            'chunks':entries, 'failed_chunks':failed, 'record_count':records,
            'scan_points_estimate':None if 'Calculate' in service else scanned, 'scope':'this_page_only',
            'retry_policy':'No automatic retries; failed chunks retain their exact single-query request',
            'snapshot_consistency':'Source queried separately per chunk; no cross-chunk snapshot guarantee'}
    status = 'partial' if records else ('error' if failed or not entries else 'unavailable')
    return result(status, data, gaps=gaps, provenance={'origin':'source','source_environment':gateway.catalog.settings.measurement.source_environment,'served_from_cache':False,
        'service':service,'method':method,'elapsed_seconds':round(time.monotonic()-started,3),
        'source_access':{'status':'partial' if succeeded and failed_requests else 'failed' if failed_requests else 'succeeded' if succeeded else 'not_attempted',
                         'attempted_requests':attempted,'successful_requests':succeeded,'failed_requests':failed_requests,
                         'scope':'this_page_only'}})
