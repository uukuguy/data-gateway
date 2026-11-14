"""Checkpoint temporal state and bounded output pages together; no source calls."""
from copy import deepcopy
import time
from . import features
from .analytics import _time


def prepare(service,refs,spec,max_total_rows):
    if not isinstance(refs,list) or not 1<=len(refs)<=128 or len(set(refs))!=len(refs):
        raise ValueError('1..128 distinct dataset references required')
    if type(max_total_rows) is not int or not 1<=max_total_rows<=1000000:
        raise ValueError('Total row budget must be 1..1000000')
    descriptors=[];total=0;began=time.monotonic()
    for ref in refs:
        if time.monotonic()-began>service.max_seconds:raise ValueError('Feature validation time budget exceeded')
        data=service.store.get(ref,'dataset')['data'];rows,meta=features.checked(data)
        if not getattr(service,'accepts_source',lambda fp:fp==service.source_fingerprint)(meta['source_fingerprint']):raise ValueError('Source mismatch')
        total+=len(rows)
        if total>max_total_rows:raise ValueError('Feature input row budget exceeded')
        meta['requested_objects']=sorted(set(meta.get('requested_objects',[]))|{r['object_id'] for r in rows})
        descriptors.append({'rows':[],'metadata':meta,'ref':ref})
    ordered,spec=features.prepare_inputs(descriptors,spec,max_total_rows)
    plan={'mode':'feature_streaming','dataset_refs':[d['ref'] for d in ordered],
          'options':spec,'max_total_rows':max_total_rows,'estimated_rows':total,
          'first_metadata':{k:deepcopy(ordered[0]['metadata'].get(k)) for k in (
              'source_fingerprint','source_lineage_fingerprint','source_environment','origin','data_environment','model_source_id','model_source_fingerprint','measurement_id','source_id','data_type','unit','unit_basis','unit_evidence','mapping_evidence','step_seconds')},
          'execution':'explicit checkpoint advances over saved, non-overlapping datasets; no source calls'}
    ref=service.store.put('plan',plan,parents=refs)
    return {'plan_ref':ref,'dataset_count':len(refs),'estimated_rows':total,'max_total_rows':max_total_rows,
            'source_access':{'status':'not_attempted'}}


def advance(service,job,plan,max_steps):
    store=service.store;ref=job['job_ref'];index=job['next_step'];outputs=dict(job['outputs'])
    checkpoint=job.get('feature_checkpoint')
    state=store.get(checkpoint,'feature_state')['data'] if checkpoint else features.initial()
    store.update_job(ref,state='running');began=time.monotonic()
    try:
        for _ in range(max_steps):
            if index==len(plan['dataset_refs']) or time.monotonic()-began>=service.max_seconds:break
            if store.get_job(ref)['state']=='cancelled':return store.get_job(ref)
            dataset=store.get(plan['dataset_refs'][index],'dataset')['data']
            gap_start=len(state['gaps']);gap_count_start=state['gap_count']
            rows=features.consume(state,dataset,plan['options'],final=index==len(plan['dataset_refs'])-1)
            if state['processed_rows']>plan['max_total_rows']:raise ValueError('Feature row budget exceeded')
            meta=features.metadata(state,plan['first_metadata'],plan['options'])
            meta.update(output_scope='this output page; integral rows, when present, are cumulative',input_ref=plan['dataset_refs'][index])
            if plan['options']['mode']=='ramp':
                local_gaps=deepcopy(state['gaps'][gap_start:]);local_gap_count=state['gap_count']-gap_count_start
                if local_gap_count>len(local_gaps):local_gaps.append({'reason':'ramp_page_gap_details_truncated'})
                requested=set(dataset['metadata'].get('requested_objects',[]))|{r['object_id'] for r in rows}
                expected=(_time(dataset['metadata']['end_time'])-_time(dataset['metadata']['start_time'])).total_seconds()/meta['step_seconds']*len(requested)
                valid_count=sum(row['valid'] for row in rows)
                if valid_count<expected and not local_gap_count:
                    local_gaps.append({'reason':'ramp_unavailable_output_slots'});local_gap_count+=1
                meta.update(gaps=local_gaps,gap_count=local_gap_count,
                    complete=dataset['metadata'].get('complete') is True and not local_gap_count and valid_count==expected,
                    valid_output_samples=valid_count,expected_output_samples=expected,
                    start_time=dataset['metadata']['start_time'],end_time=dataset['metadata']['end_time'],
                    requested_objects=sorted(set(dataset['metadata'].get('requested_objects',[]))|{r['object_id'] for r in rows}))
            response=service._saved(features.output_kind(plan['options']),
                {'rows':rows,'metadata':meta},[job['plan_ref'],plan['dataset_refs'][index]])
            outputs['page_%04d'%index]=response['data']['result_ref']
            saved=store.put('feature_state',state,parents=[job['plan_ref']])
            # Neither output-page visibility nor rolling/integral state advances
            # until this single durable job update commits both with the cursor.
            store.update_job(ref,next_step=index+1,feature_checkpoint=saved,outputs=outputs,processed_rows=state['processed_rows'])
            index+=1
        if store.get_job(ref)['state']=='cancelled':return store.get_job(ref)
        if index==len(plan['dataset_refs']):
            meta=features.metadata(state,plan['first_metadata'],plan['options'])
            index_rows=[{'page':i,'result_ref':outputs['page_%04d'%i], 'input_ref':input_ref}
                        for i,input_ref in enumerate(plan['dataset_refs'])]
            index_meta={**meta,'series_kind':'feature_page_index','read_tool':'read_measurement_result'}
            outputs['features']=service._saved('analysis',{'rows':index_rows,'metadata':index_meta},[job['plan_ref']])['data']['result_ref']
            outputs['summary']=service._saved('analysis',{'rows':features.summary(state,plan['options']),
                'metadata':{**meta,'series_kind':'feature_summary'}},[job['plan_ref']])['data']['result_ref']
            store.update_job(ref,state='succeeded',outputs=outputs)
        else:store.update_job(ref,state='queued')
    except (ValueError,KeyError,TypeError) as exc:
        store.update_job(ref,state='failed',error={'message':str(exc)})
    return store.get_job(ref)
