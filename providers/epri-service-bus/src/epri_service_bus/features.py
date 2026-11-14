"""Bounded temporal features with explicit slot/endpoint and missing-data rules."""
from collections import deque
from copy import deepcopy
from datetime import datetime, timezone
import math
import hashlib
import json
import operator

from pydantic import TypeAdapter
from .computation_contracts import FeatureOptions
from .computation_inputs import validate
from .analytics import _time

POWER_UNITS = {'W':'Wh','kW':'kWh','MW':'MWh','GW':'GWh'}
COMPARISONS = {'gt':operator.gt,'gte':operator.ge,'lt':operator.lt,'lte':operator.le}
MAX_OBJECTS = 5000
MAX_BUFFER = 100000


def iso(seconds):
    return datetime.fromtimestamp(seconds,timezone.utc).isoformat()


def options(value):
    return TypeAdapter(FeatureOptions).validate_python(value).model_dump()


def checked(data):
    rows, meta = validate([data])
    if len(rows[0]) != len(data['rows']):
        raise ValueError('Duplicate sample coordinates are not accepted')
    return rows[0], meta


def prepare_inputs(datasets, spec, max_total_rows):
    spec = options(spec)
    if not datasets or len(datasets)>128:
        raise ValueError('1..128 datasets required')
    total, bounds, identity = 0, [], None
    grid_origin=None
    ordered = sorted(datasets,key=lambda d:_time(d['metadata']['start_time']))
    for data in ordered:
        rows, meta = checked(data)
        total += len(rows)
        if total>max_total_rows:
            raise ValueError('Feature input row budget exceeded')
        key = tuple(meta.get(k) for k in ('source_fingerprint','measurement_id','source_id','data_type','unit','step_seconds'))
        if identity is not None and identity!=key:
            raise ValueError('Incompatible temporal feature inputs')
        identity = key
        step = meta['step_seconds']
        if spec['mode']=='rolling' and (spec['window_seconds']%step or not 1<=spec['window_seconds']/step<=10000):
            raise ValueError('Rolling window must span 1..10000 whole sampling slots')
        if spec['mode']=='integral' and (meta['unit'] not in POWER_UNITS or meta.get('data_type') in (10,11)):
            raise ValueError('Power integration requires W/kW/MW/GW, not an energy series')
        start,end = _time(meta['start_time']).timestamp(),_time(meta['end_time']).timestamp()
        if spec['mode']=='ramp':
            if grid_origin is not None and (start-grid_origin)%step:
                raise ValueError('Ramp output requires the same sampling grid phase')
            grid_origin=start if grid_origin is None else grid_origin
        objects = set(meta.get('requested_objects',[])) | {r['object_id'] for r in rows}
        for left,right,previous in bounds:
            if max(start,left)<min(end,right) and objects & previous:
                raise ValueError('Overlapping feature input windows')
        bounds.append((start,end,objects))
    return ordered,spec


def initial():
    return {'objects':{},'buffer_points':0,'processed_rows':0,'gaps':[], 'gap_count':0,'inputs_complete':True}


def issue(state,reason,oid=None):
    state['gap_count']+=1
    if len(state['gaps'])<1000:
        state['gaps'].append({'reason':reason,**({'object_id':oid} if oid else {})})


def close_run(obj,oid,output,reason,step):
    if obj.get('run_start') is None:
        return
    output.append({'object_id':oid,'start_time':iso(obj['run_start']),
        'end_time':iso(obj['run_end']-step),'interval_end_exclusive':iso(obj['run_end']),
        'duration_seconds':obj['run_end']-obj['run_start'],
        'left_censored':obj['run_left_censored'],'right_censored':reason!='condition_ended','end_reason':reason})
    obj['episodes']+=1
    obj['longest_run_seconds']=max(obj['longest_run_seconds'],obj['run_end']-obj['run_start'])
    obj['run_start']=None


def reset_window(obj,state):
    state['buffer_points']-=len(obj.get('queue',[]))
    obj.update(queue=deque(),minimum=deque(),maximum=deque(),n=0,mean=0.0,m2=0.0)


def rolling(obj,state,value,at,step,width):
    queue=obj.setdefault('queue',deque());minimum=obj.setdefault('minimum',deque());maximum=obj.setdefault('maximum',deque())
    index=obj.get('index',0)+1;obj['index']=index
    old_size=len(queue)
    if len(queue)==width:
        _,old=queue.popleft()
        if old is not None:
            count=obj['n']-1
            mean=obj['mean']-(old-obj['mean'])/count if count else 0.0
            obj['m2']=max(0.0,obj['m2']-(old-obj['mean'])*(old-mean)) if count else 0.0
            obj['n'],obj['mean']=count,mean
    queue.append([index,value])
    for extreme in (minimum,maximum):
        while extreme and extreme[0][0]<=index-width:extreme.popleft()
    if value is not None:
        count=obj.get('n',0)+1;delta=value-obj.get('mean',0.0)
        mean=obj.get('mean',0.0)+delta/count
        obj['m2']=obj.get('m2',0.0)+delta*(value-mean);obj['n'],obj['mean']=count,mean
        while minimum and minimum[-1][1]>value:minimum.pop()
        while maximum and maximum[-1][1]<value:maximum.pop()
        minimum.append([index,value]);maximum.append([index,value])
    state['buffer_points']+=len(queue)-old_size
    if state['buffer_points']>MAX_BUFFER:raise ValueError('Rolling state exceeds 100000 slots')
    obj.update(queue=queue,minimum=minimum,maximum=maximum)
    valid=len(queue)==width and obj.get('n',0)==width
    if not all(math.isfinite(obj.get(k,0)) for k in ('mean','m2')):raise ValueError('Rolling numeric overflow')
    return {'time':iso(at),'window_start':iso(at-(width-1)*step),'window_end':iso(at),
        'sample_count':obj.get('n',0),'valid':valid,'mean':obj['mean'] if valid else None,
        'min':minimum[0][1] if valid else None,'max':maximum[0][1] if valid else None,
        'std':math.sqrt(max(0.0,obj['m2'])/width) if valid else None}


def consume(state,data,spec,final=False):
    rows,meta=checked(data);step=meta['step_seconds'];mode=spec['mode'];output=[]
    for obj in state['objects'].values():
        for key in ('queue','minimum','maximum'):
            if key in obj:obj[key]=deque(obj[key])
    start,end=_time(meta['start_time']).timestamp(),_time(meta['end_time']).timestamp()
    state['scope_start']=min(state.get('scope_start',start),start)
    state['scope_end']=max(state.get('scope_end',end),end)
    objects=set(meta.get('requested_objects',[])) | {r['object_id'] for r in rows}
    for gap in meta.get('gaps',[]):issue(state,gap.get('reason',gap.get('type','input_gap')),gap.get('object_id'))
    state['inputs_complete'] &= meta.get('complete') is True
    for oid in sorted(objects):
        if oid not in state['objects']:
            if len(state['objects'])>=MAX_OBJECTS:raise ValueError('Feature object budget exceeded')
            state['objects'][oid]={'scope_seconds':0,'valid_slot_seconds':0,'covered_seconds':0,
                'integral':0.0,'last_time':None,'last_value':None,'boundary_unknown':True,
                'run_start':None,'episodes':0,'longest_run_seconds':0,'qualifying_seconds':0}
        obj=state['objects'][oid]
        if obj.get('scope_end') is not None and start!=obj['scope_end']:
            if mode=='ramp':issue(state,'ramp_input_window_gap',oid)
            close_run(obj,oid,output,'window_gap',step);reset_window(obj,state)
            obj.update(last_time=None,last_value=None,boundary_unknown=True)
        obj['scope_seconds']+=end-start;obj['scope_end']=end
    present=set()
    for row in rows:
        oid=row['object_id'];obj=state['objects'][oid];present.add(oid)
        at=_time(row['time']).timestamp();valid=row['valid'] and row.get('value') is not None
        value=row['value'] if valid else None
        adjacent=obj['last_time'] is not None and at-obj['last_time']==step
        if obj['last_time'] is not None and not adjacent:
            issue(state,'missing_sampling_slots',oid);close_run(obj,oid,output,'missing_or_invalid',step)
            reset_window(obj,state);obj['boundary_unknown']=True
        if valid:obj['valid_slot_seconds']+=min(step,end-at)
        else:issue(state,'invalid_sample',oid)
        if mode=='rolling':
            width=int(spec['window_seconds']/step)
            item=rolling(obj,state,value,at,step,width);item['object_id']=oid;output.append(item)
            if item['valid']:
                obj['valid_windows']=obj.get('valid_windows',0)+1
                for field,target,compare in [('mean','peak_mean',operator.gt),('mean','minimum_mean',operator.lt),('std','peak_std',operator.gt)]:
                    if target not in obj or compare(item[field],obj[target]):
                        obj[target]=item[field];obj[target+'_time']=item['time']
        elif mode=='ramp':
            previous=obj['last_value'];available=valid and adjacent and previous is not None
            rate=None;difference=None
            if available:
                factor=spec['rate_period_seconds']/step
                rate=(value-previous)*factor if factor>=1 else value*factor-previous*factor
                if not math.isfinite(rate):raise ValueError('Ramp numeric overflow')
                difference=value-previous
                if not math.isfinite(difference):difference=None
                obj['covered_seconds']+=step;obj['valid_rates']=obj.get('valid_rates',0)+1
                for target,compare in [('maximum_rate',operator.gt),('minimum_rate',operator.lt)]:
                    if target not in obj or compare(rate,obj[target]):obj[target]=rate;obj[target+'_time']=iso(at)
            else:issue(state,'ramp_requires_adjacent_valid_samples',oid)
            output.append({'object_id':oid,'time':iso(at),'value':rate,'valid':available,
                'interval_start':iso(obj['last_time']) if adjacent else None,'interval_end':iso(at),
                'elapsed_seconds':step if adjacent else None,'input_value':value,'previous_value':previous if adjacent else None,
                'difference':difference})
        elif mode=='duration':
            if valid and COMPARISONS[spec['operator']](value,spec['threshold']):
                if obj['run_start'] is None:
                    obj['run_start']=at;obj['run_left_censored']=obj['boundary_unknown']
                obj['run_end']=min(at+step,end);obj['qualifying_seconds']+=obj['run_end']-at
            else:close_run(obj,oid,output,'condition_ended' if valid else 'missing_or_invalid',step)
        else:
            seconds=0;area=0
            if valid and spec['method']=='left_hold':seconds=min(step,end-at);area=value*(seconds/3600)
            elif valid and adjacent and obj['last_value'] is not None:
                seconds=step;area=(obj['last_value']/2+value/2)*seconds/3600
            obj['covered_seconds']+=seconds;obj['integral']+=area
            if not math.isfinite(obj['integral']):raise ValueError('Integral numeric overflow')
        obj.update(last_time=at,last_value=value,boundary_unknown=not valid)
    for oid in sorted(objects-present):
        obj=state['objects'][oid];issue(state,'empty_object_window',oid)
        close_run(obj,oid,output,'missing_or_invalid',step);reset_window(obj,state)
        obj.update(last_time=None,last_value=None,boundary_unknown=True)
    state['processed_rows']+=len(rows)
    if final:
        for oid,obj in sorted(state['objects'].items()):
            if mode=='duration':close_run(obj,oid,output,'end_of_scope',step)
        if mode=='integral':output=summary(state,spec)
    for obj in state['objects'].values():
        for key in ('queue','minimum','maximum'):
            if key in obj:obj[key]=list(obj[key])
    return output


def summary(state,spec):
    result=[]
    for oid,obj in sorted(state['objects'].items()):
        covered=obj['covered_seconds'] if spec['mode'] in {'integral','ramp'} else obj['valid_slot_seconds']
        result.append({'object_id':oid,'scope_seconds':obj['scope_seconds'],'covered_seconds':covered,
            'unknown_seconds':max(0,obj['scope_seconds']-covered),
            **({'integral':obj['integral'] if covered else None} if spec['mode']=='integral' else {}),
            **({'qualifying_seconds':obj['qualifying_seconds'],'episodes':obj['episodes'],
                'longest_run_seconds':obj['longest_run_seconds']} if spec['mode']=='duration' else {}),
            **({k:obj.get(k,0 if k=='valid_rates' else None) for k in ('valid_rates','maximum_rate','maximum_rate_time','minimum_rate','minimum_rate_time')} if spec['mode']=='ramp' else {}),
            **({k:obj.get(k,0 if k=='valid_windows' else None) for k in ('valid_windows','peak_mean','peak_mean_time','minimum_mean','minimum_mean_time','peak_std','peak_std_time')} if spec['mode']=='rolling' else {})})
    return result


def metadata(state,first,spec):
    meta={k:deepcopy(first.get(k)) for k in ('source_fingerprint','source_lineage_fingerprint','source_environment','origin','data_environment','model_source_id','model_source_fingerprint','measurement_id','source_id','data_type','unit','unit_basis','unit_evidence','mapping_evidence','step_seconds')}
    incomplete=any(row['unknown_seconds']>0 for row in summary(state,spec))
    meta.update(series_kind='temporal_features',parameters=spec,algorithm='temporal_features/v1',
        processed_rows=state['processed_rows'],gaps=state['gaps'],gap_count=state['gap_count'],
        complete=state['inputs_complete'] and not state['gap_count'] and not incomplete,
        source_access={'status':'not_attempted'},missing_data='not zero-filled; no interpolation',
        event_endpoint_semantics='start/end_time are sample endpoints; interval_end_exclusive is hold coverage')
    meta['scope_definition']='sum of selected non-overlapping object windows; see parent inputs or plan'
    meta['coverage_definition']='integral: quadrature intervals; ramp: adjacent backward intervals; rolling/duration: valid input slots'
    meta['rolling_semantics']='trailing N slots including current sample; std is population; invalid windows have null statistics'
    if spec['mode']=='integral':
        meta.update(input_unit=first['unit'],unit=POWER_UNITS[first['unit']],output_unit=POWER_UNITS[first['unit']])
    elif spec['mode']=='duration':meta.update(input_unit=first['unit'],unit='s',output_unit='s')
    elif spec['mode']=='ramp':
        suffix={1:'s',60:'min',3600:'h'}[spec['rate_period_seconds']]
        identity=json.dumps({'source_measurement_id':first['measurement_id'],'options':spec},sort_keys=True)
        meta.update(series_kind='series',source_measurement_id=first['measurement_id'],
            measurement_id='ramp:'+hashlib.sha256(identity.encode()).hexdigest()[:24],
            input_unit=first['unit'],unit=first['unit']+'/'+suffix,output_unit=first['unit']+'/'+suffix,
            start_time=iso(state['scope_start']),end_time=iso(state['scope_end']),
            requested_objects=sorted(state['objects']),
            rate_timing='backward difference over adjacent valid samples, timestamped at interval end')

    return meta


def run(datasets,spec):
    datasets,spec=prepare_inputs(datasets,spec,50000);state=initial();rows=[]
    for index,data in enumerate(datasets):rows.extend(consume(state,data,spec,index==len(datasets)-1))
    if len(rows)>50000:raise ValueError('Feature output row budget exceeded')
    rows.sort(key=lambda row:(row['object_id'],row.get('time',row.get('start_time',''))))
    return {'kind':output_kind(spec),'rows':rows,
            'metadata':metadata(state,datasets[0]['metadata'],spec)}


def output_kind(spec):
    return 'dataset' if spec['mode']=='ramp' else 'events' if spec['mode']=='duration' else 'analysis'
