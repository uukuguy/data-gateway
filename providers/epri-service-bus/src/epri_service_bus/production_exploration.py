"""Source-free production planning and durable budgets for explicitly linked fetches."""
from copy import deepcopy
import json
import math
import os
import time
import uuid
from data_gateway.contracts import parse_time
from .analytics import _clean,_time
from .model_sources import integer
from .measurement import SourceError


class ProductionExploration:
    def __init__(self,production,store):self.production,self.store=production,store

    def _query(self,ref):
        query=self.store.get(ref,'production_query')['data'];route=query['route_id']
        if route not in self.production.routes or query['source_fingerprint']!=self.production.fingerprint(route):
            raise ValueError('Production mapping changed; prepare the query again')
        return query

    def _endpoint(self,query):
        route=self.production.routes[query['route_id']]
        config=self.production.models._source(route['source_id'])
        return f"{config['host']}:{config.get('port',20880)}"

    def plan(self,query_refs,budget=None):
        if not isinstance(query_refs,list) or not 1<=len(query_refs)<=128 or len(set(query_refs))!=len(query_refs):raise ValueError('Supply 1..128 unique production query_refs')
        limits={'page_size':24,'max_source_attempts':128,'max_estimated_points':1000000}
        budget=budget or {}
        if set(budget)-limits.keys():raise ValueError('Unknown production exploration budget')
        limits.update(budget)
        for key,maximum in [('page_size',120),('max_source_attempts',128),('max_estimated_points',1000000)]:integer(limits[key],key,1,maximum)
        queries=[];scopes=set();expected=slots=requests=0;overlaps=[]
        for ref in query_refs:
            q=self._query(ref);start,end=parse_time(q['start_time']),parse_time(q['end_time'])
            scope=tuple(q[k] for k in ['source_fingerprint','object_id','metric_id','data_source_id','start_time','end_time'])
            if scope in scopes:raise ValueError('Duplicate query scope: reuse one prepared query and cumulative result')
            scopes.add(scope)
            for old in queries:
                if all(old[k]==q[k] for k in ['source_fingerprint','object_id','metric_id','data_source_id']) and max(start,parse_time(old['start_time']))<min(end,parse_time(old['end_time'])):
                    overlaps.append({'left':old['query_ref'],'right':ref,'meaning':'independent query budgets; reuse shared evidence when appropriate'})
            points=int((end-start).total_seconds()/60);hours=math.ceil((end-start.replace(minute=0,second=0,microsecond=0)).total_seconds()/3600)
            pages=math.ceil(hours/limits['page_size']);expected+=points;slots+=hours*60;requests+=pages
            route=self.production.routes[q['route_id']];metric=self.production._metric(route,q['metric_id'])
            queries.append({**deepcopy(q),'query_ref':ref,'expected_grid_points':points,'estimated_source_hours':hours,'estimated_source_requests':pages,'unit':metric.get('unit')})
        if requests>limits['max_source_attempts'] or slots>limits['max_estimated_points']:
            raise SourceError('exploration_plan_over_budget','Known production query scopes exceed the supplied budget; inspect the numeric request and point estimates before changing scope',stage='exploration_prepare',source_accessed=False,expected_grid_points=expected,estimated_source_requests=requests,max_source_attempts=limits['max_source_attempts'],estimated_source_slot_reads=slots,max_estimated_points=limits['max_estimated_points'],page_size=limits['page_size'],budget_scope='linked_production_fetch_attempts_only')
        data={'queries':queries,'budget':limits,'expected_grid_points':expected,'estimated_source_slot_reads':slots,'estimated_source_requests':requests,
              'budget_scope':'linked_production_fetch_attempts_only','coverage_scope':'query tasks, not deduplicated overall grid or research coverage',
              'overlaps':overlaps[:128],'overlap_count':len(overlaps),'source_scan_work':None,'source_latency_estimate':None,
              'source_accessed':False,'automatic_retry':False,'pagination_units':{'source':'hour_record','output':'minute_sample','sampling_seconds':60},
              'snapshot_consistency':'separate requests; no source transaction snapshot guarantee'}
        ref=self.store.put('production_exploration_plan',data,parents=query_refs)
        self._save(ref,{'plan_ref':ref,'namespace':self.store.namespace,'attempts':[]})
        return {'plan_ref':ref,**data}

    def _load_plan(self,ref):
        plan=self.store.get(ref,'production_exploration_plan')['data']
        return plan

    def _ledger(self,ref):
        data=json.loads(self.store._read(self.store._file(ref,'.exploration')))
        if data.get('namespace')!=self.store.namespace or data.get('plan_ref')!=ref or not isinstance(data.get('attempts'),list) or len(data['attempts'])>128:
            raise ValueError('Invalid production exploration ledger')
        return data

    def _save(self,ref,value):self.store._write(self.store._file(ref,'.exploration'),json.dumps(value,allow_nan=False,separators=(',',':')).encode())

    def _dataset(self,ref,q,*,head_only=False):
        data=self.store.get_dataset_head(ref) if head_only else self.store.get(ref,'dataset')['data'];meta=data.get('metadata',{})
        if meta.get('source_environment')!='production' or meta.get('production_query_ref')!=q['query_ref'] or meta.get('source_fingerprint')!=q['source_fingerprint']:
            raise ValueError('Dataset must belong to this exact production query and source')
        for key,expected in [('measurement_id',q['metric_id']),('source_id',q['data_source_id']),('start_time',q['start_time']),('end_time',q['end_time'])]:
            if meta.get(key)!=expected:raise ValueError('Dataset scope differs from prepared production query')
        return data

    def fetch(self,plan_ref,query_ref,dataset_ref=None,page_size=24):
        plan=self._load_plan(plan_ref);query=next((q for q in plan['queries'] if q['query_ref']==query_ref),None)
        if query is None:raise ValueError('Query is not in this production exploration plan')
        self._query(query_ref)
        integer(page_size,'page_size',1,120)
        if page_size!=plan['budget']['page_size']:raise ValueError('Use the page_size declared by this exploration plan')
        old=self._dataset(dataset_ref,query,head_only=True) if dataset_ref else None
        if old and old['metadata'].get('page_size')!=page_size:raise ValueError('Resume requires the same dataset page_size')
        if old and old['metadata'].get('complete') is True:
            reused=self.production.fetch(query_ref,dataset_ref,page_size)
            with self.store._lock('exploration-'+plan_ref):
                ledger=self._ledger(plan_ref);ledger.setdefault('reused_datasets',{})[query_ref]=dataset_ref;self._save(plan_ref,ledger)
            return {**reused,'exploration_ref':plan_ref,**self._remaining(plan_ref,plan)}
        page=old['metadata']['next_page'] if old else 1;integer(page,'source_page',1,1000000)
        from data_gateway.diagnostics import current_trace
        with self.store._lock('exploration-'+plan_ref):
            ledger=self._ledger(plan_ref);attempts=ledger['attempts'];same=[a for a in attempts if a['query_ref']==query_ref]
            previous=next((a for a in reversed(same) if a.get('dataset_ref')),None)
            if previous and previous['dataset_ref']!=dataset_ref:
                raise SourceError('exploration_branch_mismatch','Resume the latest successful cumulative branch',stage='exploration_validation',source_accessed=False,exploration_ref=plan_ref,available_result_refs=[previous['dataset_ref']])
            if any(a['page']==page for a in same):
                raise SourceError('exploration_page_already_attempted','This source page was already attempted; inspect the ledger and reuse a saved result, do not blindly retry',stage='exploration_validation',source_accessed=False,exploration_ref=plan_ref,available_result_refs=[a['dataset_ref'] for a in same if a.get('dataset_ref')])
            if len(attempts)>=plan['budget']['max_source_attempts']:
                raise SourceError('exploration_budget_exhausted','The linked production fetch attempt budget is exhausted',stage='exploration_validation',source_accessed=False,exploration_ref=plan_ref,attempts_used=len(attempts),attempt_limit=plan['budget']['max_source_attempts'])
            attempt={'attempt_id':uuid.uuid4().hex,'query_ref':query_ref,'page':page,'page_size':page_size,'state':'started','started_at':time.time(),'owner_pid':os.getpid(),
                     'request_id':current_trace().get('request_id'),'source_outcome':'unknown','prior_dataset_ref':dataset_ref,'source_endpoint':self._endpoint(query)}
            attempts.append(attempt);self._save(plan_ref,ledger)
        began=time.monotonic()
        try:
            data=self.production.fetch(query_ref,dataset_ref,page_size)
        except BaseException as error:
            # A committed started record survives process loss; never replay it automatically.
            route=self.production.routes[query['route_id']]
            config=self.production.models._source(route['source_id'])
            context={'exploration_ref':plan_ref,'attempt_id':attempt['attempt_id'],'attempts_charged':1,'available_result_refs':[dataset_ref] if dataset_ref else [],'elapsed_ms':round((time.monotonic()-began)*1000,1),'timeout_seconds':config.get('timeout_seconds',20)}
            diagnostic_error=error if isinstance(error,SourceError) else SourceError('exploration_fetch_failed',str(error),stage='exploration_execute',source_accessed=None,source_outcome='unknown')
            diagnostic_error.scope.update(context)
            diagnostic_error.scope.setdefault('stage','source_transport' if diagnostic_error.reason in {'source_timeout','source_connection_error'} else 'source_response')
            diagnostic_error.scope.setdefault('source_accessed',None)
            diagnostic_error.scope.setdefault('source_outcome','unknown')
            from .failure_guidance import failure
            diagnostic=failure('production_fetch',diagnostic_error,{'query_ref':query_ref})['provenance']['execution_diagnostics']
            try:self._finish(plan_ref,attempt['attempt_id'],state='failed',reason=diagnostic_error.reason,message=str(error)[:1500],source_outcome=diagnostic['source_outcome'],elapsed_ms=context['elapsed_ms'],timeout_seconds=context['timeout_seconds'],diagnostics=diagnostic)
            except Exception:diagnostic_error.scope['ledger_update']='failed; original pending attempt retained'
            if isinstance(error,SourceError):raise
            if isinstance(error,Exception):raise diagnostic_error from error
            raise
        try:self._finish(plan_ref,attempt['attempt_id'],state='succeeded',dataset_ref=data['dataset_ref'],source_accessed=data.get('source_accessed'),source_outcome='returned')
        except Exception as error:
            raise SourceError('exploration_checkpoint_failed','Source result is saved but the exploration ledger update failed; reuse the returned result reference and do not repeat the source request',stage='exploration_commit',source_accessed=data.get('source_accessed'),source_outcome='returned',result_state='saved',result_ref=data['dataset_ref'],available_result_refs=[data['dataset_ref']],exploration_ref=plan_ref,attempt_id=attempt['attempt_id']) from error
        return {**data,'exploration_ref':plan_ref,'attempt_id':attempt['attempt_id'],**self._remaining(plan_ref,plan)}

    def _remaining(self,ref,plan):
        with self.store._lock('exploration-'+ref):used=len(self._ledger(ref)['attempts'])
        return {'attempts_used':used,'attempts_remaining':plan['budget']['max_source_attempts']-used}

    def _finish(self,ref,attempt_id,**fields):
        with self.store._lock('exploration-'+ref):
            ledger=self._ledger(ref);attempt=next(a for a in ledger['attempts'] if a['attempt_id']==attempt_id)
            attempt.update(fields,finished_at=time.time());self._save(ref,ledger)

    def coverage(self,plan_ref,dataset_refs=None):
        plan=self._load_plan(plan_ref)
        with self.store._lock('exploration-'+plan_ref):ledger=self._ledger(plan_ref)
        refs=dataset_refs or []
        if not isinstance(refs,list) or len(refs)>128:raise ValueError('At most 128 selected cumulative dataset references')
        selected={};queries={q['query_ref']:q for q in plan['queries']}
        for ref in refs:
            doc=self.store.get_dataset_head(ref);query_ref=doc.get('metadata',{}).get('production_query_ref')
            if query_ref not in queries or query_ref in selected:raise ValueError('Select at most one cumulative dataset branch for each planned query')
            self._dataset(ref,queries[query_ref],head_only=True);selected[query_ref]=ref
        # This is recorded evidence, not a live health probe or a circuit breaker.
        blocked_endpoints={}
        for attempt in ledger['attempts']:
            diagnostic=attempt.get('diagnostics',{})
            endpoint=attempt.get('source_endpoint') or diagnostic.get('source_endpoint')
            if endpoint and attempt['state']=='failed' and diagnostic.get('transport_phase')=='connect':
                blocked_endpoints[endpoint]=max(blocked_endpoints.get(endpoint,0),attempt.get('finished_at',attempt['started_at']))
        for attempt in ledger['attempts']:
            endpoint=attempt.get('source_endpoint')
            if endpoint in blocked_endpoints and attempt['state']=='succeeded' and attempt.get('source_accessed') is True and attempt['started_at']>blocked_endpoints[endpoint]:
                del blocked_endpoints[endpoint]
        rows=[];read_points=0
        for q in plan['queries']:
            attempts=[deepcopy(a) for a in ledger['attempts'] if a['query_ref']==q['query_ref']]
            successes=[a for a in attempts if a.get('dataset_ref')]
            ref=selected.get(q['query_ref']) or ledger.get('reused_datasets',{}).get(q['query_ref']) or (successes[-1]['dataset_ref'] if successes else None)
            try:self._query(q['query_ref']);mapping_current=True
            except (ValueError,KeyError,TypeError):mapping_current=False
            item={'blocked_by_recorded_connection_failure':mapping_current and self._endpoint(q) in blocked_endpoints,'mapping_current':mapping_current,'query_ref':q['query_ref'],'status':'not_requested_in_plan','dataset_ref':ref,'expected_grid_points':q['expected_grid_points'],
                  'observed_points':0,'valid_points':0,'on_grid_valid_points':0,'grid_coverage':None,'page_complete':False,'next_page':None,'attempts':attempts,
                  'evidence_origin':'explicit_selected_ref' if q['query_ref'] in selected else 'reused_dataset' if q['query_ref'] in ledger.get('reused_datasets',{}) else 'linked_attempts',
                  'source_fingerprint':q['source_fingerprint'],'metric_id':q['metric_id'],'unit':q['unit'],'freshness':'unknown'}
            if ref:
                data=self._dataset(ref,q);read_points+=len(data.get('rows',[]))
                if read_points>1000000:raise ValueError('Coverage input row budget exceeded')
                meta=data['metadata'];clean=_clean(data);valid=[r for r in clean if r.get('valid') is True and r.get('value') is not None]
                start,end=_time(q['start_time']),_time(q['end_time'])
                on_grid=sum(r['object_id']==q['object_id'] and start<=_time(r['time'])<end and (_time(r['time'])-start).total_seconds()%60==0 for r in valid)
                complete=meta.get('complete') is True
                item.update(observed_points=len(data.get('rows',[])),valid_points=len(valid),on_grid_valid_points=on_grid,grid_coverage=on_grid/q['expected_grid_points'],
                            page_complete=complete,next_page=meta.get('next_page'),source_quality_status=meta.get('source_quality_status','unknown'),metadata_gaps=deepcopy(meta.get('gaps',[]))[:20],status='completed_empty' if complete and not clean else 'completed' if complete and on_grid==q['expected_grid_points'] else 'completed_with_gaps' if complete else 'partial')
            if attempts:
                last=attempts[-1]
                if last['state']=='started':item['status']='pending_or_interrupted'
                elif last['state']=='failed':item['status']='failed'
            rows.append(item)
        return {'plan_ref':plan_ref,'queries':rows,'budget':plan['budget'],'budget_scope':plan['budget_scope'],'attempts_used':len(ledger['attempts']),
                'attempts_remaining':plan['budget']['max_source_attempts']-len(ledger['attempts']),'automatic_retry':False,'source_accessed':False,
                'coverage_scope':plan['coverage_scope'],'source_scan_work':None,'snapshot_consistency':plan['snapshot_consistency']}
