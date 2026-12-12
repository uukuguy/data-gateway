"""Shared time bins for independent metrics, with no imputation or cross-object summing."""
from collections import defaultdict
from datetime import timedelta
import math
from data_gateway.contracts import validate_window, result, gap
from data_gateway.source_errors import SourceError
from grid_database.domain.weather_services import instant
from grid_database.domain.object_metrics import ObjectMetrics


def align_points(points, start_time, end_time, bin_seconds, sample_seconds):
    start,end=validate_window(start_time,end_time)
    if type(bin_seconds) is not int or bin_seconds<sample_seconds or bin_seconds%sample_seconds:
        raise ValueError('Bin width must be a positive multiple of every native sample interval')
    if (start.timestamp()%sample_seconds) or (end-start).total_seconds()%bin_seconds:
        raise ValueError('Use a native-grid start and an integral number of bins')
    count=int((end-start).total_seconds()/bin_seconds)
    if count>2000:raise ValueError('At most 2000 bins')
    grouped=defaultdict(lambda:defaultdict(list))
    for p in points:
        stamp=instant(p['time'])
        if start<=stamp<end:
            grouped[int((stamp-start).total_seconds()//bin_seconds)][stamp].append(p)
    rows=[]
    for i in range(count):
        left=start+timedelta(seconds=i*bin_seconds); values=[];conflicts=invalid=offgrid=duplicates=0
        for stamp, entries in grouped[i].items():
            duplicates += len(entries) - 1 + sum(p.get('duplicate_records', 0) for p in entries)
            if (stamp-start).total_seconds()%sample_seconds:
                offgrid+=1;continue
            raw={p.get('value') if p.get('valid') else None for p in entries}
            if len(raw)>1:conflicts+=1;continue
            value=next(iter(raw))
            if not isinstance(value,(int,float)) or not math.isfinite(value):invalid+=1;continue
            values.append(value)
        expected=bin_seconds//sample_seconds
        rows.append({'start_time':left.isoformat(),'end_time':(left+timedelta(seconds=bin_seconds)).isoformat(),
            'valid_points':len(values),'expected_points':expected,'invalid_points':invalid,
            'missing_points':expected-len(values)-invalid-conflicts,
            'conflicting_points':conflicts,'off_grid_points':offgrid,'duplicate_records':duplicates,
            'mean':sum(values)/len(values) if values else None,'min':min(values) if values else None,
            'max':max(values) if values else None,
            'complete':len(values)==expected and not duplicates and not offgrid})
    return rows


class MetricAlignment:
    def __init__(self,gateway):self.gateway=gateway

    def query(self,queries,start_time,end_time,bin_seconds):
        start,end=validate_window(start_time,end_time)
        if not isinstance(queries,list) or not 1<=len(queries)<=5 or end-start>timedelta(days=1):
            raise ValueError('Select 1..5 explicitly sourced metrics and at most 24 hours')
        metrics=ObjectMetrics(self.gateway);items=[];partial=False
        revision = metrics._revision()

        def check_revision():
            if metrics._revision() != revision:
                raise SourceError('source_changed', 'Source changed during alignment. Rediscover all metrics and restart.')

        for q in queries:
            if (not isinstance(q, dict) or set(q) != {'metric_ref', 'source_id'}
                    or not isinstance(q['source_id'], str) or not q['source_id'].strip()):
                raise ValueError('Each query requires metric_ref and explicit source_id')
            mapping=metrics._validate_ref(q['metric_ref'])
            align_points([],start_time,end_time,bin_seconds,mapping.sample_seconds)
        for q in queries:
            mapping=metrics._validate_ref(q['metric_ref'])
            response=metrics.query(q['metric_ref'],start_time,end_time,q['source_id'], retain_invalid_points=True)
            check_revision()
            if any(g['reason'] == 'source_changed' for g in response.get('gaps', [])):
                raise SourceError('source_changed', 'Source changed during alignment. Rediscover all metrics and restart.')
            rows=align_points((response.get('data') or {}).get('points',[]),start_time,end_time,bin_seconds,mapping.sample_seconds)
            partial |= response['status']!='ok' or any(not r['complete'] for r in rows)
            items.append({**q,'sample_seconds':mapping.sample_seconds,'bins':rows,'unit':(response.get('data') or {}).get('unit'),
                          'source_status':response['status'],'gaps':response.get('gaps',[]),
                          'provenance':response.get('provenance',{})})
        # This intersection concerns native sample coverage only. It does not
        # certify compatible units, aggregation rules or operational semantics.
        total = len(items[0]['bins'])
        common = [i for i in range(total) if all(item['bins'][i]['complete'] for item in items)]
        check_revision()
        return result('partial' if partial else 'ok',{'series':items,'bin_seconds':bin_seconds,'source_revision':revision,
            'common_coverage': {'total_bins': total, 'complete_bin_indices': common,
                                'basis': 'all_native_samples_present_zero_based_bins_only'},
            'cross_source_filling_performed':False,'interpolation_performed':False,
            'statistics_semantics':'Sample mean/min/max per independent metric; not time-weighted mean or energy',
            'numeric_representation':'float64; obtain original values with query_object_series'},
            gaps=[gap('alignment_incomplete','Some bins or source queries are incomplete')] if partial else [])
