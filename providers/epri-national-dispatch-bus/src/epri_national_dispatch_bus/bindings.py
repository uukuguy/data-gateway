"""Read bounded, source-local successful RPC evidence; never guess a source key."""
import hashlib
import json
import time
from .binding_atlas import BINDING_MAX_AGE_SECONDS, fresh_verification
from .planning import QueryPlan
from .source import BridgeError

MAX_JOBS=200
MAX_PAGES=400
MAX_PAGE_BYTES=2_162_688

def observed_bindings(service,method,object_ids,metric_id,*,max_pages=None,max_evidence_per_source=None):
    from .measurements import ROUTES,normalize_measurements
    if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
    if max_pages is None:max_pages=MAX_PAGES
    wanted=set(object_ids)
    matched_jobs=[]
    now=time.time()
    excluded=0
    cutoff=service.binding_atlas.catalog_revision(method,wanted,metric_id)
    changed=0
    with service.engine._db() as db:
        # Text predicates only narrow candidates; restored plans are compared exactly below.
        jobs=list(db.execute('SELECT id,plan FROM jobs WHERE plan LIKE ? AND plan LIKE ? ORDER BY rowid DESC LIMIT ?',
            ('%'+method+'%','%'+metric_id+'%',MAX_JOBS+1)))
        complete=len(jobs)<=MAX_JOBS
        for job in jobs[:MAX_JOBS]:
            plan=QueryPlan.restore(json.loads(job['plan']));q=json.loads(plan.query_json)
            if plan.source_fingerprint!=service.fingerprint or q.get('method')!=method or q.get('metric_id')!=metric_id:continue
            if not wanted.intersection(q.get('object_ids',[])):continue
            matched_jobs.append((job['id'],plan,q))
        shards_by_job={}
        bindings_by_shard={}
        if matched_jobs:
            revisions={jid:q.get('binding_revision',0) for jid,_,q in matched_jobs}
            job_ids=[jid for jid,_,_ in matched_jobs]
            placeholders=','.join('?' for _ in job_ids)
            for row in db.execute(f"""SELECT s.job,s.idx,s.evidence_id,s.evidence_sha256,
                (SELECT max(a.updated) FROM attempts a WHERE a.job=s.job AND a.shard=s.idx
                 AND a.state='committed') AS verified_at
                FROM shards s WHERE s.state='done' AND s.job IN ({placeholders}) ORDER BY s.idx""",job_ids):
                if not fresh_verification(row['verified_at'], now):
                    excluded+=1
                    continue
                if row['verified_at']<=cutoff or revisions[row['job']]<cutoff:
                    changed+=1
                    excluded+=1
                    continue
                shards_by_job.setdefault(row['job'],[]).append(row)
            for row in db.execute(f"SELECT job,idx,evidence_id,evidence_sha256,observed_objects FROM shard_bindings WHERE job IN ({placeholders})",job_ids):
                bindings_by_shard[(row['job'],row['idx'])]=row
    scanned=0;found={};backfill=[]
    for job_id,plan,q in matched_jobs:
        existing=found.get(q['data_source_id'])
        if max_evidence_per_source is not None and existing is not None and wanted<=existing['objects'] and len(existing['evidence'])>=max_evidence_per_source:
            continue
        folder=service.root/'source-pages'/job_id
        if not folder.is_dir():continue
        for committed in shards_by_job.get(job_id,()):
            if scanned>=max_pages:complete=False;break
            scanned+=1
            index=committed['idx']
            # Legacy committed shards predate evidence digests and used idx.json.
            path=folder / ((committed['evidence_id'] or str(index))+'.json')
            try:
                if path.is_symlink() or not path.is_file():complete=False;continue
                if path.stat().st_size>MAX_PAGE_BYTES:complete=False;continue
                shard=plan.shards[index]
                raw=path.read_bytes()
                digest=hashlib.sha256(raw).hexdigest()
                if committed['evidence_sha256'] and digest!=committed['evidence_sha256']:
                    complete=False;continue
                cached=bindings_by_shard.get((job_id,index))
                expected_id=committed['evidence_id'] or str(index)
                if cached is not None and cached['evidence_id']==expected_id and cached['evidence_sha256']==digest:
                    observed=set(json.loads(cached['observed_objects'])) & wanted
                else:
                    page=json.loads(raw)
                    if page['request']!=service.source_request(q,shard):continue
                    normalized=normalize_measurements(page['response'],q['object_ids'],shard.start,shard.end,q['sample_minutes'],metric_id,q['data_source_id'])
                    all_observed={p['source_metadata']['object_id'] for p in normalized['points'] if p['quality']=='valid'}
                    observed=all_observed & wanted
                    backfill.append((job_id,index,expected_id,digest,json.dumps(sorted(all_observed))))
            except OSError:
                complete=False;continue
            except (ValueError,KeyError,IndexError,TypeError,BridgeError):continue
            if not observed:continue
            source=q['data_source_id'];entry=found.setdefault(source,{'data_source_id':source,'objects':set(),'evidence':[]})
            entry['objects'].update(observed)
            entry['evidence'].append({'job_id':job_id,'shard_index':index,'start_time':shard.start,'end_time_exclusive':shard.end,
                'sample_minutes':q['sample_minutes'],'observed_object_ids':sorted(observed),'sha256':digest})
            if max_evidence_per_source is not None and wanted<=entry['objects'] and len(entry['evidence'])>=max_evidence_per_source:
                break
        if scanned>=max_pages:complete=False;break
    if backfill:
        with service.engine._db() as db:
            db.executemany('INSERT OR REPLACE INTO shard_bindings(job,idx,evidence_id,evidence_sha256,observed_objects) VALUES(?,?,?,?,?)',backfill)
    bindings=[]
    for source,entry in sorted(found.items()):
        if wanted<=entry['objects']:
            bindings.append({'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':source,
                'source_fingerprint':service.fingerprint,'verification':'numeric_samples_observed;not_requested_window_coverage',
                'evidence':entry['evidence'][:10],'evidence_truncated':len(entry['evidence'])>10})
    return {'verified_bindings':bindings,'verification_max_age_seconds':BINDING_MAX_AGE_SECONDS,
            'excluded_unfresh_shards':excluded,'catalog_changed_shards':changed,'binding_scan_complete':complete,'evidence_pages_examined':scanned,
            'binding_status':'scan_incomplete' if not complete else 'not_observed' if not bindings else 'unique_observed' if len(bindings)==1 else 'ambiguous'}


def _confirm_history_key_schema(service,table,fields):
    from .operations import literal
    from .source import query_sql
    table_cache=getattr(service,'_history_table_cache',None)
    if isinstance(table_cache,dict):
        cached_at=table_cache.get(table)
        if cached_at is not None and time.monotonic()-cached_at<300:
            return None
    catalog_fn=getattr(service,'directory_catalog',None)
    if callable(catalog_fn):
        catalog=catalog_fn()
        declared_res=catalog.directory('tables',query=table,limit=20)
        codes_list=declared_res.get('codes') or []
        table_found=any(
            ((codes_list[i].get('TABLE_NAME_ENG') if i<len(codes_list) else None) or row.get('TABLE_NAME_ENG'))==table
            for i,row in enumerate(declared_res.get('rows',[]))
        )
        if not table_found:
            if declared_res.get('next_page') is None:
                return 'history_key_table_not_confirmed'
            declared=query_sql(service.call,'SG_META_TABLE',['TABLE_NAME_ENG'],"SELECT TABLE_NAME_ENG FROM SG_DB:SG_META_TABLE WHERE TABLE_NAME_ENG="+literal(table),page_size=20)
            if declared['reported_count']!=1 or declared.get('next_page') or not declared['rows'] or declared['rows'][0].get('TABLE_NAME_ENG')!=table:
                return 'history_key_table_not_confirmed'
        defs_res=catalog.directory('fields',table=table,limit=200)
        if defs_res.get('next_page') is None:
            if set(fields)-{r.get('PROPERTY_NAME_ENG') for r in defs_res.get('rows',[])}:
                return 'history_key_fields_not_confirmed'
        else:
            defs=query_sql(service.call,'SG_META_PROPERTY',['PROPERTY_NAME_ENG'],"SELECT PROPERTY_NAME_ENG FROM SG_DB:SG_META_PROPERTY WHERE TABLE_NAME_ENG="+literal(table)+" AND PROPERTY_NAME_ENG IN ("+','.join(literal(x) for x in fields)+')',page_size=200)
            if defs.get('next_page') or set(fields)-{r['PROPERTY_NAME_ENG'] for r in defs['rows']}:
                return 'history_key_fields_not_confirmed'
    else:
        declared=query_sql(service.call,'SG_META_TABLE',['TABLE_NAME_ENG'],"SELECT TABLE_NAME_ENG FROM SG_DB:SG_META_TABLE WHERE TABLE_NAME_ENG="+literal(table),page_size=20)
        if declared['reported_count']!=1 or declared.get('next_page') or not declared['rows'] or declared['rows'][0].get('TABLE_NAME_ENG')!=table:
            return 'history_key_table_not_confirmed'
        defs=query_sql(service.call,'SG_META_PROPERTY',['PROPERTY_NAME_ENG'],"SELECT PROPERTY_NAME_ENG FROM SG_DB:SG_META_PROPERTY WHERE TABLE_NAME_ENG="+literal(table)+" AND PROPERTY_NAME_ENG IN ("+','.join(literal(x) for x in fields)+')',page_size=200)
        if defs.get('next_page') or set(fields)-{r['PROPERTY_NAME_ENG'] for r in defs['rows']}:
            return 'history_key_fields_not_confirmed'
    if isinstance(table_cache,dict):
        table_cache[table]=time.monotonic()
    return None


def _lookup_history_key_rows(service,method,object_ids,metric_ids,start_time,end_time):
    from datetime import timedelta
    from zoneinfo import ZoneInfo
    from .measurements import ROUTES
    from .planning import aware
    from .operations import literal
    from .source import query_sql
    if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
    if not metric_ids or len(metric_ids)>8 or len(set(metric_ids))!=len(metric_ids):
        raise ValueError('Select 1–8 unique metrics for history key lookup')
    start,end=(aware(t).astimezone(ZoneInfo('Asia/Shanghai')) for t in (start_time,end_time))
    if start>=end:raise ValueError('Increasing original window required')
    replay = getattr(service, 'replay_candidates', None)
    if replay is not None:
        return replay(method, object_ids, metric_ids, start_time, end_time)
    anchor=start.replace(minute=0,second=0,microsecond=0);stop=anchor+timedelta(hours=1)
    table=ROUTES[method][1].removesuffix('_B')+'_H1_MEA_'+str(anchor.year)
    window_info={'table':table,'start':anchor.isoformat(),'end_exclusive':stop.isoformat(),'basis':'first source hour intersecting original window; key evidence only, not replacement of business query'}
    base={'candidate_bindings':[],'source_key_scan_complete':False,'requested_window_coverage_verified':False,'requested_start_time':start_time,'requested_end_time_exclusive':end_time,'key_lookup_record_window':window_info}
    fields=['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']
    schema_error=_confirm_history_key_schema(service,table,fields)
    if schema_error is not None:
        return {mid:{**base,'source_lookup_state':schema_error} for mid in metric_ids}
    if len(metric_ids)==1:
        metric_pred='MEAS_TYPE='+literal(metric_ids[0])
        order_by='ID,DATASOURCE_ID,CREATE_TIME'
    else:
        metric_pred='MEAS_TYPE IN ('+','.join(literal(m) for m in metric_ids)+')'
        order_by='MEAS_TYPE,ID,DATASOURCE_ID,CREATE_TIME'
    sql=('SELECT '+','.join(fields)+' FROM SG_DB:'+table+' WHERE ID IN ('+','.join(literal(x) for x in object_ids)+') AND '
         +metric_pred+" AND CREATE_TIME>="+literal(anchor.strftime('%Y-%m-%d %H:%M:%S'))+' AND CREATE_TIME<'
         +literal(stop.strftime('%Y-%m-%d %H:%M:%S'))+' ORDER BY '+order_by)
    data=query_sql(service.call,table,fields,sql,page_size=200,timeout_seconds=60,query_class='history_detail')
    covered_by_metric={mid:{} for mid in metric_ids}
    rows_by_metric={mid:0 for mid in metric_ids}
    allowed_objs=set(object_ids);allowed_metrics=set(metric_ids)
    for i,row in enumerate(data['rows']):
        codes=(data.get('codes') or [{}]*len(data['rows']))[i]
        raw=lambda k:codes.get(k) or row.get(k)
        raw_id=str(raw('ID'));raw_mid=str(raw('MEAS_TYPE'))
        if raw_id not in allowed_objs or raw_mid not in allowed_metrics:raise BridgeError('source_binding_identity_mismatch')
        rows_by_metric[raw_mid]+=1
        source=raw('DATASOURCE_ID')
        if not isinstance(source,str) or not source:continue
        covered_by_metric[raw_mid].setdefault(source,set()).add(raw_id)
    scan_complete=data['next_page'] is None
    out={}
    for mid in metric_ids:
        candidates=[{'method':method,'object_ids':object_ids,'metric_id':mid,'data_source_id':source,'source_fingerprint':service.fingerprint,
                     'verification':'source_record_key_observed; formal_RPC_not_yet_verified','evidence':window_info}
                    for source,objects in sorted(covered_by_metric[mid].items()) if allowed_objs<=objects]
        entry={**base,'candidate_bindings':candidates,'source_key_scan_complete':scan_complete,'source_lookup_state':'source_record_keys_read','reported_key_rows':rows_by_metric[mid]}
        if len(metric_ids)>1:
            entry['batch_reported_key_rows']=data['reported_count']
        out[mid]=entry
    return out


def source_record_candidates(service,method,object_ids,metric_id,start_time,end_time):
    """Discover actual series keys in one bounded source hour, never guess a key.

    A history record establishes a candidate key, not formal RPC equivalence or
    numeric coverage. The subsequent exact RPC must verify those separately.
    """
    return _lookup_history_key_rows(service,method,object_ids,[metric_id],start_time,end_time)[metric_id]


def source_record_candidates_batch(service,method,object_ids,metric_ids,start_time,end_time):
    """Discover candidate series keys across 1–8 metrics in one bounded SQL query."""
    return _lookup_history_key_rows(service,method,object_ids,metric_ids,start_time,end_time)
