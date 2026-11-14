"""Exact bounded group/time aggregation, with mergeable count/sum statistics."""
from datetime import datetime, timezone
import math
from .computation_inputs import validate, options, evidence
from .analytics import _time


def bucket_timestamp(at,spec):
    origin=_time(spec['bucket_origin']).timestamp() if spec.get('bucket_origin') is not None else 0
    width=spec['bucket_seconds']
    return math.floor((at.timestamp()-origin)/width)*width+origin


def run(datasets, spec):
    options(spec, {'group_map','mapping_evidence','bucket_seconds','max_groups','bucket_origin'}, {'group_map','mapping_evidence','bucket_seconds'})
    evidence(spec['mapping_evidence'])
    width, limit = spec['bucket_seconds'], spec.get('max_groups',10000)
    if type(width) is not int or width < 1 or type(limit) is not int or not 1 <= limit <= 10000:
        raise ValueError('Positive bucket and 1..10000 group budget required')
    if spec.get('bucket_origin') is not None:_time(spec['bucket_origin'])
    mapping=spec['group_map']
    if not isinstance(mapping,dict) or not mapping or len(mapping)>5000 or any(not isinstance(k,str) or not k or not isinstance(v,str) or not v for k,v in mapping.items()):
        raise ValueError('Bounded object-to-group mapping required')
    inputs,meta=validate(datasets)
    seen,groups=set(),{}
    for rows in inputs:
        for row in rows:
            oid=row['object_id'];at=datetime.fromisoformat(row['time'])
            if oid not in mapping:raise ValueError('Missing group membership')
            identity=(oid,row['time'])
            if identity in seen:raise ValueError('Overlapping input samples; select one cumulative branch')
            seen.add(identity)
            bucket=bucket_timestamp(at,spec)
            key=(mapping[oid],bucket)
            if key not in groups:
                if len(groups)>=limit:raise ValueError('Output group budget exceeded')
                groups[key]={'count':0,'sum':0.0,'min':None,'max':None,'invalid_count':0,'objects':set(),'min_time':None,'max_time':None,'min_object_id':None,'max_object_id':None}
            group=groups[key];group['objects'].add(oid)
            if not row['valid'] or row.get('value') is None:
                group['invalid_count']+=1;continue
            value=row['value'];group['count']+=1;group['sum']+=value
            if not math.isfinite(group['sum']):raise ValueError('Aggregate overflow')
            for field in ('min','max'):
                better=group[field] is None or (value<group[field] if field=='min' else value>group[field])
                tied=group[field]==value and (row['time'],oid)<(group[field+'_time'],group[field+'_object_id'])
                if better or tied:group.update({field:value,field+'_time':row['time'],field+'_object_id':oid})
    output=[]
    for (group,bucket),state in sorted(groups.items()):
        count=state['count']
        output.append({'object_id':group,'time':datetime.fromtimestamp(bucket,timezone.utc).isoformat(),
                       **{k:state[k] for k in ('count','min','max','invalid_count','min_time','max_time','min_object_id','max_object_id')},
                       'sum':state['sum'] if count else None,'mean':state['sum']/count if count else None,'object_count':len(state['objects'])})
    meta.update(series_kind='group_statistics',algorithm='exact_group_bucket/v1',parameters=spec,
                requested_objects=sorted(set(mapping.values())),
                bucket_alignment={'origin':spec.get('bucket_origin') or '1970-01-01T00:00:00+00:00','width_seconds':width,'calendar_timezone_handling':False},aggregation_semantics='sample statistics; sum is not energy',
                start_time=min((d['metadata']['start_time'] for d in datasets),key=_time),end_time=max((d['metadata']['end_time'] for d in datasets),key=_time))
    return {'kind':'analysis','rows':output,'metadata':meta}
