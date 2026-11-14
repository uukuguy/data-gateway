"""Explicit source-chunk acquisition followed by checkpointed local statistics.

A durable inflight marker prevents uncertain source requests from being silently
reissued. Saved source artifacts can be replayed locally without another request.
"""
from copy import deepcopy
import time

from .aggregation import run as aggregate
from .analytics import _time
from .measurement_batch import plan as batch_plan
from .streaming import advance as aggregate_page
from .measurement import SourceError


def prepare(service, refs, spec, max_total_rows, max_source_requests):
    if not isinstance(refs, list) or not 1 <= len(refs) <= 128 or len(set(refs)) != len(refs):
        raise ValueError('1..128 distinct query references required')
    if type(max_total_rows) is not int or not 1 <= max_total_rows <= 1000000:
        raise ValueError('Total row budget must be 1..1000000')
    if type(max_source_requests) is not int or not 1 <= max_source_requests <= 128:
        raise ValueError('Source request budget must be 1..128')
    kinds={service.store.get(ref)['kind'] for ref in refs}
    if kinds=={'production_query'}:
        from .production_streaming import prepare as production_prepare
        return production_prepare(service,refs,spec,max_total_rows,max_source_requests)
    if kinds!={'query'}:raise ValueError('Do not mix legacy and production source query references')
    parts, bounds, identity, estimated = [], [], None, 0
    began = time.monotonic()
    for ref in refs:
        if time.monotonic()-began > service.max_seconds:
            raise ValueError('Source plan validation time budget exceeded')
        query = service.store.get(ref, 'query')['data']
        req = query['request']
        if query['metadata']['source_fingerprint'] != service.source_fingerprint:
            raise ValueError('Source mismatch')
        if 'Calculate' in query['service'] or req.get('interval') == 101:
            raise ValueError('Only regular minute time series can be source-aggregated')
        meta = {'source_fingerprint':service.source_fingerprint, 'measurement_id':req['measType'],
                'source_id':req.get('dataSourceId'), 'data_type':req['dataType'],
                'unit':query['unit'], 'step_seconds':req['timeSpace']*60,
                'series_kind':'series', 'start_time':req['startTime'], 'end_time':req['endTime'],
                'complete':False, 'gaps':[]}
        aggregate([{'rows':[], 'metadata':meta}], spec)  # Validate even if the source will be empty.
        objects = {o['sgDevId'] for o in req['ids']}
        if not objects <= set(spec['group_map']):
            raise ValueError('Missing group membership for requested objects')
        key = (query['service'], query['method'], *(meta.get(k) for k in (
            'measurement_id','source_id','data_type','unit','step_seconds')), req.get('interval'))
        if identity is not None and identity != key:
            raise ValueError('Incompatible source aggregation queries')
        identity = key
        start, end = _time(req['startTime']), _time(req['endTime'])
        for oldstart, oldend, oldobjects in bounds:
            if max(start, oldstart) < min(end, oldend) and objects & oldobjects:
                raise ValueError('Overlapping object windows in source queries')
        bounds.append((start, end, objects))
        chunks, fingerprint = batch_plan(service.native, query['service'], query['method'], req)
        if fingerprint != query['plan_id']:
            raise ValueError('Query plan changed; prepare query again')
        for request, scan in chunks:
            estimated += scan
            parts.append((query, request))
            if len(parts) > max_source_requests or estimated > max_total_rows:
                raise ValueError('Source request or estimated row budget exceeded')
    # Persist the exact disjoint requests only after every input has passed preflight.
    subqueries = []
    for query, request in parts:
        subqueries.append(service.prepare_measurement_query(query['service'], query['method'], request,
            unit=query['unit'], unit_evidence=query['unit_evidence'])['data']['query_ref'])
    plan_ref = service.store.put('plan', {
        'mode':'source_streaming_aggregate', 'query_refs':subqueries, 'options':deepcopy(spec),
        'max_total_rows':max_total_rows, 'estimated_rows':estimated,
        'max_source_requests':max_source_requests,
        'limits':{'max_groups':spec.get('max_groups',10000),'max_memberships':100000},
        'execution':'explicit disjoint source requests, durable source artifacts, checkpointed local aggregation',
        'source_snapshot':'separate requests; no transaction snapshot guarantee',
        'retry_policy':'uncertain or failed source requests stop the task; no automatic retry'
    }, parents=refs)
    return {'plan_ref':plan_ref, 'source_chunks':len(subqueries), 'estimated_source_samples':estimated,
            'max_total_rows':max_total_rows, 'max_source_requests':max_source_requests,
            'source_access':{'status':'not_attempted'}}


def advance(service, job, plan, max_steps):
    store, ref = service.store, job['job_ref']
    began = time.monotonic()
    store.update_job(ref, state='running')
    try:
        for _ in range(max_steps):
            if time.monotonic()-began >= service.max_seconds:
                break
            job = store.get_job(ref)
            if job['state'] in {'cancelled','failed','succeeded'}:
                return job
            index = job['next_step']
            if index == len(plan['query_refs']):
                # Last input was committed but output publication was interrupted.
                finalplan = dict(plan, dataset_refs=[None]*index, require_clean_source=True)
                return aggregate_page(service,job,finalplan,1)
            if job.get('source_inflight') is not None:
                raise ValueError('Source request outcome uncertain after interruption; no automatic retry')
            if job.get('source_page_index') == index:
                dataset_ref = job['source_page_ref']
            else:
                started = job.get('source_steps_started',0)
                if started >= plan['max_source_requests']:
                    raise ValueError('Source request budget exhausted')
                marked = store.update_job(ref, source_inflight=index, source_steps_started=started+1)
                if marked['state'] == 'cancelled':
                    return marked
                if plan.get('source_kind')=='production_model':
                    remaining=service.max_seconds-(time.monotonic()-began)
                    if remaining<=0:raise ValueError('Source execution time budget exhausted')
                    data=service.production.fetch(plan['query_refs'][index],page_size=plan['production_page_size'],timeout=remaining)
                    page={'data':data,'provenance':{'source_access':{'attempted_requests':1,'successful_requests':1,'failed_requests':0}}}
                else:
                    page = service.fetch_measurements(plan['query_refs'][index], max_chunks=1, deadline=began+service.max_seconds)
                dataset_ref = page['data']['dataset_ref']
                access = deepcopy(job.get('source_access', {
                    'status':'not_attempted', 'attempted_requests':0, 'successful_requests':0,
                    'failed_requests':0, 'scope':'business measurement requests; discovery overhead separate'}))
                current = page['provenance']['source_access']
                for key in ('attempted_requests','successful_requests','failed_requests'):
                    access[key] += current[key]
                access['status'] = 'failed' if access['failed_requests'] else 'succeeded' if access['successful_requests'] else 'not_attempted'
                saved = store.update_job(ref, source_inflight=None, source_page_index=index,
                                         source_page_ref=dataset_ref, source_access=access,
                                         source_pages=job.get('source_pages',[])+[{'index':index,'dataset_ref':dataset_ref}])
                if saved['state'] == 'cancelled':
                    return saved
            data = store.get(dataset_ref,'dataset')['data']
            meta = data['metadata']
            if meta.get('complete') is not True or any(g['reason']!='no_records' for g in meta.get('gaps',[])) or meta.get('failed_chunks') or meta.get('next_offset') is not None:
                raise ValueError('Source chunk incomplete, failed or contains gaps; inspect source_page_ref; no automatic retry')
            # The existing engine consumes exactly this single new artifact. Its
            # cursor/checkpoint commit is unchanged; earlier raw pages are never loaded.
            pageplan = dict(plan, dataset_refs=[None]*len(plan['query_refs']), require_clean_source=True)
            pageplan['dataset_refs'][index] = dataset_ref
            job = aggregate_page(service, store.get_job(ref), pageplan, 1)
            if job['state'] in {'cancelled','failed','succeeded'}:
                return job
            store.update_job(ref, state='running')
        if store.get_job(ref)['state'] == 'running':
            store.update_job(ref, state='queued')
    except (ValueError, KeyError, TypeError, SourceError) as exc:
        store.update_job(ref, state='failed', error={'message':str(exc)})
    return store.get_job(ref)
