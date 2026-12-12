"""Read bounded, source-local successful RPC evidence; never guess a source key."""
import hashlib
import json
from .planning import QueryPlan
from .source import BridgeError

MAX_JOBS=200
MAX_PAGES=400
MAX_PAGE_BYTES=2_162_688

def observed_bindings(service,method,object_ids,metric_id):
    from .measurements import ROUTES,normalize_measurements
    if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
    with service.engine._db() as db:
        # Text predicates only narrow candidates; restored plans are compared exactly below.
        jobs=list(db.execute('SELECT id,plan FROM jobs WHERE plan LIKE ? AND plan LIKE ? ORDER BY rowid DESC LIMIT ?',
            ('%'+method+'%','%'+metric_id+'%',MAX_JOBS+1)))
    complete=len(jobs)<=MAX_JOBS;scanned=0;found={}
    wanted=set(object_ids)
    for job in jobs[:MAX_JOBS]:
        plan=QueryPlan.restore(json.loads(job['plan']));q=json.loads(plan.query_json)
        if plan.source_fingerprint!=service.fingerprint or q.get('method')!=method or q.get('metric_id')!=metric_id:continue
        if not wanted.intersection(q.get('object_ids',[])):continue
        folder=service.root/'source-pages'/job['id']
        if not folder.is_dir():continue
        with service.engine._db() as db:
            shards=list(db.execute("SELECT idx,evidence_id,evidence_sha256 FROM shards WHERE job=? AND state='done' ORDER BY idx",(job['id'],)))
        for committed in shards:
            if scanned>=MAX_PAGES:complete=False;break
            scanned+=1
            index=committed['idx']
            # Legacy committed shards predate evidence digests and used idx.json.
            path=folder / ((committed['evidence_id'] or str(index))+'.json')
            try:
                if path.is_symlink() or not path.is_file():complete=False;continue
                if path.stat().st_size>MAX_PAGE_BYTES:complete=False;continue
                shard=plan.shards[index]
                raw=path.read_bytes();page=json.loads(raw)
                if committed['evidence_sha256'] and hashlib.sha256(raw).hexdigest()!=committed['evidence_sha256']:
                    complete=False;continue
                if page['request']!=service.source_request(q,shard):continue
                normalized=normalize_measurements(page['response'],q['object_ids'],shard.start,shard.end,q['sample_minutes'],metric_id,q['data_source_id'])
            except OSError:
                complete=False;continue
            except (ValueError,KeyError,IndexError,TypeError,BridgeError):continue
            observed={p['source_metadata']['object_id'] for p in normalized['points'] if p['quality']=='valid'} & wanted
            if not observed:continue
            source=q['data_source_id'];entry=found.setdefault(source,{'data_source_id':source,'objects':set(),'evidence':[]})
            entry['objects'].update(observed)
            entry['evidence'].append({'job_id':job['id'],'shard_index':index,'start_time':shard.start,'end_time_exclusive':shard.end,
                'sample_minutes':q['sample_minutes'],'observed_object_ids':sorted(observed),'sha256':hashlib.sha256(raw).hexdigest()})
        if scanned>=MAX_PAGES:complete=False;break
    bindings=[]
    for source,entry in sorted(found.items()):
        if wanted<=entry['objects']:
            bindings.append({'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':source,
                'source_fingerprint':service.fingerprint,'verification':'numeric_samples_observed;not_requested_window_coverage',
                'evidence':entry['evidence'][:10],'evidence_truncated':len(entry['evidence'])>10})
    return {'verified_bindings':bindings,'binding_scan_complete':complete,'evidence_pages_examined':scanned,
            'binding_status':'scan_incomplete' if not complete else 'not_observed' if not bindings else 'unique_observed' if len(bindings)==1 else 'ambiguous'}


def source_record_candidates(service,method,object_ids,metric_id,start_time,end_time):
    """Discover actual series keys in one bounded source hour, never guess a key.

    A history record establishes a candidate key, not formal RPC equivalence or
    numeric coverage. The subsequent exact RPC must verify those separately.
    """
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from .measurements import ROUTES
    from .planning import aware
    from .operations import literal
    from .source import query_sql
    if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
    start,end=(aware(t).astimezone(ZoneInfo('Asia/Shanghai')) for t in (start_time,end_time))
    if start>=end:raise ValueError('Increasing original window required')
    anchor=start.replace(minute=0,second=0,microsecond=0);stop=anchor+timedelta(hours=1)
    table=ROUTES[method][1].removesuffix('_B')+'_H1_MEA_'+str(anchor.year)
    base={'candidate_bindings':[],'source_key_scan_complete':False,'requested_window_coverage_verified':False,'requested_start_time':start_time,'requested_end_time_exclusive':end_time,
          'key_lookup_record_window':{'table':table,'start':anchor.isoformat(),'end_exclusive':stop.isoformat(),'basis':'first source hour intersecting original window; key evidence only, not replacement of business query'}}
    declared=query_sql(service.call,'SG_META_TABLE',['TABLE_NAME_ENG'],"SELECT TABLE_NAME_ENG FROM SG_DB:SG_META_TABLE WHERE TABLE_NAME_ENG="+literal(table),page_size=20)
    if declared['reported_count']!=1 or declared.get('next_page') or not declared['rows'] or declared['rows'][0].get('TABLE_NAME_ENG')!=table:return {**base,'source_lookup_state':'history_key_table_not_confirmed'}
    fields=['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']
    defs=query_sql(service.call,'SG_META_PROPERTY',['PROPERTY_NAME_ENG'],"SELECT PROPERTY_NAME_ENG FROM SG_DB:SG_META_PROPERTY WHERE TABLE_NAME_ENG="+literal(table)+" AND PROPERTY_NAME_ENG IN ("+','.join(literal(x) for x in fields)+')',page_size=200)
    if defs.get('next_page') or set(fields)-{r['PROPERTY_NAME_ENG'] for r in defs['rows']}:return {**base,'source_lookup_state':'history_key_fields_not_confirmed'}
    sql='SELECT '+','.join(fields)+' FROM SG_DB:'+table+' WHERE ID IN ('+','.join(literal(x) for x in object_ids)+') AND MEAS_TYPE='+literal(metric_id)+" AND CREATE_TIME>="+literal(anchor.strftime('%Y-%m-%d %H:%M:%S'))+' AND CREATE_TIME<'+literal(stop.strftime('%Y-%m-%d %H:%M:%S'))+' ORDER BY ID,DATASOURCE_ID,CREATE_TIME'
    data=query_sql(service.call,table,fields,sql,page_size=200,timeout_seconds=60,query_class='history_detail')
    covered={}
    for i,row in enumerate(data['rows']):
        codes=(data.get('codes') or [{}]*len(data['rows']))[i]
        raw=lambda k:codes.get(k) or row.get(k)
        if str(raw('ID')) not in object_ids or str(raw('MEAS_TYPE'))!=metric_id:raise BridgeError('source_binding_identity_mismatch')
        source=raw('DATASOURCE_ID')
        if not isinstance(source,str) or not source:continue
        covered.setdefault(source,set()).add(str(raw('ID')))
    candidates=[{'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':source,'source_fingerprint':service.fingerprint,
                 'verification':'source_record_key_observed; formal_RPC_not_yet_verified','evidence':base['key_lookup_record_window']} for source,objects in sorted(covered.items()) if set(object_ids)<=objects]
    return {**base,'candidate_bindings':candidates,'source_key_scan_complete':data['next_page'] is None,'source_lookup_state':'source_record_keys_read','reported_key_rows':data['reported_count']}
