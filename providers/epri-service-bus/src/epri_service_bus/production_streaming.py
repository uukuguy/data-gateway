"""Prepare bounded production-query chunks for the existing durable source job."""
from copy import deepcopy
from datetime import timedelta
import math
from .aggregation import run as aggregate
from .analytics import _time


def prepare(service, refs, spec, max_total_rows, max_source_requests):
    parts=[];bounds=[];identity=None;estimated=0
    for ref in refs:
        query=service.store.get(ref,'production_query')['data'];route_id=query['route_id']
        if route_id not in service.production.routes or service.production.fingerprint(route_id)!=query['source_fingerprint']:
            raise ValueError('Production source mapping changed; prepare a new query')
        route=service.production.routes[route_id];metric=service.production._metric(route,query['metric_id'])
        if not route['semantics_confirmed']:raise ValueError('Accepted time mapping required for source aggregation')
        meta={'source_fingerprint':query['source_fingerprint'],'source_environment':'production',**service.production.environment(route),
              'measurement_id':query['metric_id'],'source_id':query['data_source_id'],'data_type':'source_model_slots',
              'unit':metric.get('unit'),'step_seconds':route['step_seconds'],'series_kind':'series',
              'start_time':query['start_time'],'end_time':query['end_time'],'complete':False,'gaps':[]}
        aggregate([{'rows':[],'metadata':meta}],spec)
        objects={query['object_id']}
        if not objects<=set(spec['group_map']):raise ValueError('Missing group membership for requested objects')
        key=tuple(meta[k] for k in ['source_fingerprint','measurement_id','source_id','unit','step_seconds'])
        if identity is not None and identity!=key:raise ValueError('Incompatible production aggregation queries')
        identity=key;start,end=_time(query['start_time']),_time(query['end_time'])
        for oldstart,oldend,oldobjects in bounds:
            if max(start,oldstart)<min(end,oldend) and objects&oldobjects:raise ValueError('Overlapping object windows in production queries')
        bounds.append((start,end,objects))
        # One source request per chunk; its enclosing hourly buckets fit one page.
        from data_gateway.contracts import parse_time
        cursor=parse_time(query['start_time']);finish=parse_time(query['end_time'])
        while cursor<finish:
            edge=min(finish,cursor.replace(minute=0,second=0,microsecond=0)+timedelta(hours=24))
            estimated+=math.ceil((edge-cursor.replace(minute=0,second=0,microsecond=0)).total_seconds()/3600)*60
            parts.append((query,cursor.isoformat(),edge.isoformat()))
            if len(parts)>max_source_requests or estimated>max_total_rows:raise ValueError('Production source request or estimated row budget exceeded')
            cursor=edge
    subqueries=[]
    for query,start,end in parts:
        subqueries.append(service.production.prepare(query['route_id'],query['object_id'],query['metric_id'],query['data_source_id'],start,end,key_ref=query.get('key_ref'))['query_ref'])
    plan=service.store.put('plan',{'mode':'source_streaming_aggregate','source_kind':'production_model',
        'query_refs':subqueries,'options':deepcopy(spec),'max_total_rows':max_total_rows,'estimated_rows':estimated,
        'max_source_requests':max_source_requests,'production_page_size':24,
        'limits':{'max_groups':spec.get('max_groups',10000),'max_memberships':100000},
        'execution':'explicit production requests followed by local checkpoint aggregation',
        'retry_policy':'uncertain or failed source request stops; no automatic retry'},parents=refs)
    return {'plan_ref':plan,'source_chunks':len(subqueries),'estimated_source_samples':estimated,
            'max_total_rows':max_total_rows,'max_source_requests':max_source_requests,'source_access':{'status':'not_attempted'}}
