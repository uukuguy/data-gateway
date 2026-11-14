"""Checkpointed exact aggregation of disjoint bounded artifacts, never all raw rows."""
from copy import deepcopy
from datetime import datetime
import math
import time
from .aggregation import run as aggregate, bucket_timestamp
from .analytics import _time


def prepare(service, refs, spec, max_total_rows):
    if not isinstance(refs,list) or not 1 <= len(refs) <= 128 or len(set(refs)) != len(refs):
        raise ValueError('1..128 distinct dataset references required')
    if type(max_total_rows) is not int or not 1 <= max_total_rows <= 1000000:
        raise ValueError('Total row budget must be 1..1000000')
    bounds, total, identity = [], 0, None
    began=time.monotonic()
    for ref in refs:
        if time.monotonic()-began>service.max_seconds:raise ValueError('Plan validation time budget exceeded')
        data=service.store.get(ref,'dataset')['data'];meta=data['metadata']
        if not getattr(service,'accepts_source',lambda fp:fp==service.source_fingerprint)(meta.get('source_fingerprint')):raise ValueError('Source mismatch')
        aggregate([data],spec)  # Full validation of each bounded artifact, not a raw union.
        key=tuple(meta.get(f) for f in ('source_fingerprint','measurement_id','source_id','data_type','unit','step_seconds'))
        if identity is not None and key!=identity:raise ValueError('Incompatible aggregation inputs')
        identity=key;total+=len(data['rows'])
        if total>max_total_rows:raise ValueError('Total row budget exceeded')
        start,end=_time(meta['start_time']),_time(meta['end_time'])
        objects=set(meta.get('requested_objects',[])) | {r['object_id'] for r in data['rows']}
        for oldstart,oldend,oldobjects in bounds:
            if max(start,oldstart)<min(end,oldend) and objects & oldobjects:
                raise ValueError('Overlapping object windows; select disjoint artifacts')
        bounds.append((start,end,objects))
    ref=service.store.put('plan',{'mode':'streaming_aggregate','dataset_refs':refs,'options':deepcopy(spec),
                                 'max_total_rows':max_total_rows,'estimated_rows':total,
                                 'limits':{'max_groups':spec.get('max_groups',10000),'max_memberships':100000},
                                 'execution':'explicit advances over saved artifacts; no source calls'},parents=refs)
    return {'plan_ref':ref,'dataset_count':len(refs),'estimated_rows':total,'max_total_rows':max_total_rows,
            'source_access':{'status':'not_attempted'}}


def advance(service, job, plan, max_steps):
    store=service.store;ref=job['job_ref'];index=job['next_step'];outputs=dict(job['outputs'])
    checkpoint=job.get('aggregation_checkpoint')
    state=store.get(checkpoint,'aggregation_state')['data'] if checkpoint else {'groups':{},'processed_rows':0,'memberships':0,'metadata':None}
    store.update_job(ref,state='running')
    began=time.monotonic()
    try:
        for _ in range(max_steps):
            if index>=len(plan['dataset_refs']) or time.monotonic()-began>=service.max_seconds:break
            if store.get_job(ref)['state']=='cancelled':break
            source_ref=plan['dataset_refs'][index]
            dataset=store.get(source_ref,'dataset')['data']
            page=aggregate([dataset],plan['options'])
            if plan.get('require_clean_source') and any(g['reason']!='no_records' for g in page['metadata']['gaps']):
                raise ValueError('Source samples contain ambiguous or invalid identities; inspect source_page_ref')
            page_gap_count=len(page['metadata']['gaps'])
            if state['metadata'] is None:state['metadata']=page['metadata']
            else:
                m=state['metadata'];other=page['metadata']
                m['complete']=m['complete'] and other['complete']
                m['start_time']=min(m['start_time'],other['start_time'],key=_time)
                m['end_time']=max(m['end_time'],other['end_time'],key=_time)
                m['gaps'].extend(other['gaps'])
            # Preserve counts without allowing diagnostic detail to grow without bound.
            m=state['metadata'];m['gap_count']=m.get('gap_count',0)+page_gap_count
            m['gaps']=m['gaps'][:1000]
            member_map={}
            width=plan['options']['bucket_seconds'];mapping=plan['options']['group_map']
            for row in dataset['rows']:
                bucket=bucket_timestamp(_time(row['time']),plan['options'])
                key=(mapping[row['object_id']],bucket)
                member_map.setdefault(key,set()).add(row['object_id'])
            for row in page['rows']:
                key=row['object_id']+'\x00'+row['time']
                group=state['groups'].get(key)
                if group is None:
                    if len(state['groups'])>=plan['limits']['max_groups']:raise ValueError('Group budget exceeded')
                    group=state['groups'][key]={**row,'members':[]}
                    group.update(count=0,sum=0.0,invalid_count=0,min=None,max=None,min_time=None,max_time=None,min_object_id=None,max_object_id=None)
                members=set(group['members']);oldlen=len(members)
                members.update(member_map[(row['object_id'],int(datetime.fromisoformat(row['time']).timestamp()))])
                state['memberships']+=len(members)-oldlen
                if state['memberships']>plan['limits']['max_memberships']:raise ValueError('Membership state budget exceeded')
                group['members']=sorted(members);group['object_count']=len(members)
                group['count']+=row['count'];group['sum']+=row['sum'] or 0;group['invalid_count']+=row['invalid_count']
                if not math.isfinite(group['sum']):raise ValueError('Aggregate overflow')
                for field in ('min','max'):
                    value=row[field]
                    if value is None:continue
                    better=group[field] is None or (value<group[field] if field=='min' else value>group[field])
                    tied=group[field]==value and row.get(field+'_time') and (group.get(field+'_time') is None or (row[field+'_time'],row[field+'_object_id'])<(group[field+'_time'],group[field+'_object_id']))
                    if better or tied:group.update({field:value,field+'_time':row.get(field+'_time'),field+'_object_id':row.get(field+'_object_id')})
                group['mean']=group['sum']/group['count'] if group['count'] else None
            state['processed_rows']+=len(dataset['rows']);index+=1
            if state['processed_rows']>plan['max_total_rows']:raise ValueError('Total row budget exceeded')
            # Commit state and cursor together; an interruption before this update replays from prior checkpoint.
            saved=store.put('aggregation_state',state,parents=[job['plan_ref']])
            store.update_job(ref,next_step=index,aggregation_checkpoint=saved,processed_rows=state['processed_rows'])
        if store.get_job(ref)['state']!='cancelled':
            if index==len(plan['dataset_refs']):
                rows=[{k:v for k,v in row.items() if k!='members'} for _,row in sorted(state['groups'].items())]
                for row in rows:
                    if not row['count']:row['sum']=None
                meta=state['metadata'];meta.update(algorithm='checkpointed_group_bucket/v1',processed_rows=state['processed_rows'],
                    input_windows='see plan input artifacts',source_access=store.get_job(ref).get('source_access',{'status':'not_attempted'}))
                if plan.get('require_clean_source'):
                    meta['source_pages']=store.get_job(ref).get('source_pages',[])
                    meta['execution']='local aggregation after explicit source chunks; no source pushdown'
                response=service._saved('analysis',{'rows':rows,'metadata':meta},[job['plan_ref']])
                outputs['aggregate']=response['data']['result_ref']
                store.update_job(ref,state='succeeded',outputs=outputs)
            else:store.update_job(ref,state='queued')
    except (ValueError,KeyError,TypeError) as exc:
        store.update_job(ref,state='failed',error={'message':str(exc)})
    return store.get_job(ref)
