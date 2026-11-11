"""Incremental bounded daily coverage reports with snapshot-aware persistent reuse."""
from datetime import timedelta
import hashlib
import json
import time
import sqlite3
from zoneinfo import ZoneInfo
from data_gateway.contracts import validate_window, result, gap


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
        revision={'data':gateway.database.driver.cache_identity(),
                  'metadata':gateway.metadata_database.driver.cache_identity() if gateway.metadata_database else None,
                  'source':gateway.database.source_id}
        for index,q in enumerate(queries):
            for left,right in windows:
                identity={'format':'daily-coverage-v1',**revision,**q,'start':left,'end':right}
                key=hashlib.sha256(json.dumps(identity,sort_keys=True,default=str).encode()).hexdigest()
                hit=False;age=None;cached=None
                if cache_mode=='use':
                    with cache.lock:cached=cache._read(key,1000,50_000_000)
                if cached:
                    response,age,_=cached;hit=True
                elif time.monotonic()>deadline:
                    response=result('unavailable',gaps=[gap('report_budget_exhausted','Request budget reached; retry remaining windows')])
                else:
                    try:
                        response=gateway.discover_metric_sources(metric_ref=q['metric_ref'],start_time=left,end_time=right)
                    except ValueError:
                        response=result('error',gaps=[gap('invalid_metric_reference','Rediscover the object metric reference')])
                    if cache_mode!='bypass' and response['status'] in {'ok','partial'}:
                        with cache.lock:cache._store(key,response,300,1000,50_000_000)
                indexed=False
                if cache.path is not None and response['status'] in {'ok','partial'} and not hit:
                    from grid_database.domain.coverage_index import CoverageIndex, source_revision
                    try:
                        indexed=CoverageIndex(cache.path.with_name(cache.path.stem+'.coverage.sqlite')).put(
                            source_revision(gateway),q['metric_ref'],left,right,response)
                    except (OSError, sqlite3.Error):
                        indexed=False
                items.append({'index_written':indexed,'query_index':index,'metric_ref':q['metric_ref'],'start_time':left,'end_time':right,
                              'cache_hit':hit,'cache_age_seconds':age,'result':response})
        return {'items':items,'cache_storage':cache.storage,'cache_ttl_seconds':300,
                'all_windows_queried':all(x['result']['status'] in {'ok','partial'} for x in items),
                'whole_database_indexed':False,'sources_merged':False,
                'limitations':['Daily boundaries use Asia/Shanghai; edge days may be partial windows',
                               'Only requested metrics/windows are indexed; absent sources are not filled',
                               'Cache observations retain their original provenance and expire after 300 seconds']}
