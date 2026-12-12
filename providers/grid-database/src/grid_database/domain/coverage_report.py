"""Incremental bounded daily coverage reports with snapshot-aware persistent reuse."""
from datetime import timedelta
import hashlib
import json
import time
import sqlite3
from zoneinfo import ZoneInfo
from uuid import uuid4
from data_gateway.contracts import validate_window, result, gap
from data_gateway.source_errors import SourceError
from grid_database.domain.coverage_index import CoverageIndex, assess_window, check_source_revision, source_revision


def incomplete_windows(items):
    """Point to the original input and exact clipped day, never replay a stale reference."""
    actions = {
        'metric_revision_changed': 'rediscover_metric',
        'invalid_metric_reference': 'rediscover_metric',
        'source_response_limit': 'split_window',
        'source_timeout': 'split_window',
        'report_budget_exhausted': 'retry_window',
        'missing_annual_partition': 'check_partition',
    }
    windows = []
    for item in items:
        if item['assessment']['scan_complete']:
            continue
        response = item['result']
        gaps = response.get('gaps') or []
        if (response.get('data') or {}).get('missing_tables'):
            reason = 'missing_annual_partition'
        else:
            reason = gaps[0]['reason'] if gaps else 'scan_incomplete'
        windows.append({'query_index': item['query_index'], 'start_time': item['start_time'],
                        'end_time': item['end_time'], 'reason': reason,
                        'action': actions.get(reason, 'inspect_gaps')})
    return windows


class CoverageReport:
    def __init__(self, gateway):
        self.gateway = gateway

    def query(self, queries, start_time, end_time, cache_mode='use'):
        start, end = validate_window(start_time, end_time)
        if not isinstance(queries,list) or not 1<=len(queries)<=10 or end-start>timedelta(days=31):
            raise ValueError('Select 1..10 metrics and at most 31 days')
        if cache_mode not in {'use','refresh','bypass'}:
            raise ValueError('Unknown cache mode')
        for q in queries:
            if not isinstance(q,dict) or set(q)!={'metric_ref'} or not isinstance(q['metric_ref'],dict):
                raise ValueError('Each query requires a metric_ref')
        windows=[];cursor=start.astimezone(ZoneInfo('Asia/Shanghai'))
        while cursor<end:
            stop=min(end,cursor.replace(hour=0,minute=0,second=0,microsecond=0)+timedelta(days=1))
            windows.append((cursor.isoformat(),stop.isoformat()));cursor=stop
        if len(windows)*len(queries)>64:
            raise ValueError('At most 64 metric-day windows; split the request')
        gateway=self.gateway;cache=gateway.cache;items=[];deadline=time.monotonic()+60
        revision = source_revision(gateway)
        # Defer publication until the entire scan has passed its revision guard.
        # Pending observations share the existing bounded response objects.
        pending = []
        reusable = {}
        for index,q in enumerate(queries):
            for left,right in windows:
                identity={'format':'daily-coverage-v4','revision':revision,**q,'start':left,'end':right}
                key=hashlib.sha256(json.dumps(identity,sort_keys=True,default=str).encode()).hexdigest()
                hit=False;age=None;cached=None
                observation_ref = None
                if cache_mode=='use':
                    if key in reusable:
                        value, observed = reusable[key]
                        cached = value, cache.effective_now() - observed, 300
                    else:
                        with cache.lock:cached=cache._read(key,1000,50_000_000)
                if cached:
                    saved,age,_=cached;hit=True
                    response = saved['result']
                    observation_ref = saved['observation_ref']
                elif time.monotonic()>deadline:
                    response=result('unavailable',gaps=[gap('report_budget_exhausted','Request budget reached; retry remaining windows')])
                else:
                    try:
                        response=gateway.discover_metric_sources(metric_ref=q['metric_ref'],start_time=left,end_time=right)
                    except ValueError:
                        response=result('error',gaps=[gap('invalid_metric_reference','Rediscover the object metric reference')])
                # A nested read may have detected a transient change even if
                # the original binding has already been restored.
                if any(g.get('reason') == 'source_changed' for g in response.get('gaps') or []):
                    raise SourceError('source_changed', 'Coverage read changed source. Rediscover metrics and restart the entire request.')
                check_source_revision(gateway, revision)
                if not hit and response['status'] in {'ok','partial'}:
                    observation_ref = uuid4().hex
                item = {'observation_ref':observation_ref, 'index_written':False,'query_index':index,'metric_ref':q['metric_ref'],
                        'start_time':left,'end_time':right,'cache_hit':hit,'cache_age_seconds':age,
                        'assessment':assess_window(response),'result':response}
                items.append(item)
                if not hit and response['status'] in {'ok','partial'}:
                    observed = cache.effective_now()
                    saved = {'observation_ref': observation_ref, 'result': response}
                    pending.append((key, item, observed, saved))
                    if cache_mode == 'use':
                        reusable[key] = saved, observed

        for key, item, observed, saved in pending:
            if cache_mode != 'bypass':
                with cache.lock:
                    remaining = 300 - (cache.effective_now() - observed)
                    if remaining > 0:
                        cache._store(key, saved, remaining, 1000, 50_000_000)
            if cache.path is not None:
                try:
                    item['index_written'] = CoverageIndex(cache.path.with_name(cache.path.stem+'.coverage.sqlite')).put(
                        revision, item['metric_ref'], item['start_time'], item['end_time'], item['result'],
                        observed_at=observed, observation_ref=item['observation_ref'])
                except (OSError, sqlite3.Error):
                    item['index_written'] = False
        check_source_revision(gateway, revision)
        incomplete = incomplete_windows(items)
        return {'items':items,'source_revision':revision,'cache_storage':cache.storage,'cache_ttl_seconds':300,
                'all_windows_queried':not incomplete, 'incomplete_windows':incomplete,
                'whole_database_indexed':False,'sources_merged':False,
                'limitations':['Daily boundaries use Asia/Shanghai; edge days may be partial windows',
                               'Only requested metrics/windows are indexed; absent sources are not filled',
                               'Cache observations retain their original provenance and expire after 300 seconds']}
