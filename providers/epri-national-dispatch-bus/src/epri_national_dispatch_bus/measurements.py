"""Raw national measurements: logical record time, numeric presence and source evidence."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import contextvars
import fcntl
import hashlib
import math
import json
import os
from pathlib import Path
import re
import threading
import time
import uuid
from zoneinfo import ZoneInfo
from .execution import Point, Page, QueryEngine, current_attempt_id
from data_gateway.task_contract import task_status
from .planning import aware, plan_query, positive
from .source import BridgeError, query_sql

ROUTES={
 'PwrgridConMeasure':('ConMeasureHis','SG_CON_PWRGRID_B'),
 'PlantConMeasure':('ConMeasureHis','SG_CON_PLANT_B'),
 'SubstationConMeasure':('ConMeasureHis','SG_CON_SUBSTATION_B'),
 'SectionConMeasure':('ConMeasureHis','SG_CON_SECTION_B'),
 'HvdcsysConMeasure':('ConMeasureHis','SG_CON_HVDCSYS_B'),
 'ConverterConMeasure':('ConMeasureHis','SG_CON_CONVERTER_B'),
 'GeneratorDevMeasure':('DevMeasureHis','SG_DEV_GENERATOR_B'),
 'AclineDevMeasure':('DevMeasureHis','SG_DEV_ACLINE_B'),
 'BusbarDevMeasure':('DevMeasureHis','SG_DEV_BUSBAR_B'),
 'TransformerWindDevMeasure':('DevMeasureHis','SG_DEV_TRANSFMWD_B')}
CHINA=ZoneInfo('Asia/Shanghai')
EVIDENCE_JOB_MAX_BYTES=1024*1024*1024
EVIDENCE_TOTAL_MAX_BYTES=10*1024*1024*1024
EVIDENCE_ORPHAN_RETENTION_SECONDS=7*86400

def source_id(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.:-]{1,128}',value):raise ValueError('Explicit source-returned identifier required')
    return value

def temporal_semantics(sample_minutes):
    return {'kind':'raw_samples','sample_minutes':sample_minutes,'aggregation':'none',
            'hourly_mean_computed':False,'expected_grid_alignment':'Asia/Shanghai clock multiples',
            'hourly_mean_requirement':'separate aggregation with input cadence, valid count and incomplete buckets disclosed'}


def normalize_measurements(packet,object_ids,start_time,end_time,sample_minutes,metric_id='unknown',data_source_id='unknown'):
    if not isinstance(packet,dict) or str(packet.get('code'))!='200':raise BridgeError('source_measurement_error',str(packet.get('code')) if isinstance(packet,dict) else None)
    result=packet.get('result')
    if not isinstance(result,dict):raise ValueError('Measurement result must preserve object keys')
    start,end=aware(start_time),aware(end_time);allowed=set(object_ids);seen=set();points=[];excluded=outside=0
    for key,values in result.items():
        try:identity=json.loads(key) if isinstance(key,str) and key.startswith('{') else {'sgDevId':key}
        except (ValueError,TypeError):raise ValueError('Invalid source object identity')
        obj=identity.get('sgDevId')
        if obj not in allowed or not isinstance(values,list):raise ValueError('Measurement object differs from requested identity')
        for row in values:
            raw_time=row.get('time')
            if type(raw_time) is not int:raise ValueError('SDK Date timestamps must be integer milliseconds')
            stamp=datetime.fromtimestamp(raw_time/1000,timezone.utc).astimezone(CHINA)
            if stamp==end:excluded+=1;continue # Confirmed source closed-end behavior; API remains [start,end).
            if not start<=stamp<end:raise ValueError('Source logical time is outside requested interval')
            pair=(obj,stamp.isoformat())
            if pair in seen:raise ValueError('Duplicate measurement time for one object')
            seen.add(pair);flag=row.get('isNull');raw=row.get('value');number=None
            try:
                if raw is not None and not isinstance(raw,bool):
                    candidate=Decimal(str(raw))
                    if candidate.is_finite():number=str(candidate)
            except (InvalidOperation,ValueError):pass
            # SDK sets 1 only after a nonempty numeric parse, and 0 on null/parse failure.
            quality='valid' if type(flag)is int and flag==1 and number is not None else 'invalid' if flag==0 or (flag==1 and number is None) else 'unknown'
            collected=row.get('collectTime');collect_outside=None;collect_basis='not_provided'
            if collected:
                try:
                    date=datetime.fromisoformat(collected)
                    collect_basis='explicit_timezone' if date.tzinfo else 'assumed_Asia/Shanghai_for_comparison_only'
                    if date.tzinfo is None:date=date.replace(tzinfo=CHINA)
                    collect_outside=not start<=date<end;outside+=int(collect_outside)
                except (ValueError,TypeError):collect_basis='unparsed'
            series=json.dumps({'object_id':obj,'metric_id':metric_id,'data_source_id':data_source_id},sort_keys=True,separators=(',',':'))
            points.append(asdict(Point(series,stamp.isoformat(),number,'unknown',quality,
                {'object_id':obj,'metric_id':metric_id,'data_source_id':data_source_id,
                 'source_flag':flag,'source_time_ms':raw_time,'collect_time':collected,
                 'collection_time_outside_query':collect_outside,'collection_time_interpretation':collect_basis,'business_quality':'unknown',
                 'logical_time_basis':'source_create_time','raw_value':str(raw) if isinstance(raw,float) and not math.isfinite(raw) else raw})))
    return {'points':points,'excluded_endpoints':excluded,'collection_time_outside_query':outside,
            'unit':None,'unit_basis':'not_provided_by_source','business_quality':'unknown',
            'numeric_validity_basis':'bundled_MeasDataUtil:1=number_present_and_parsed;0=empty_or_parse_failure',
            'time_axis':'source_time_not_collectTime'}

class NationalMeasurements:
    def __init__(self,call,root,source_fingerprint,call_history=None,metric_defaults=None,directory_catalog=None):
        self.call=call;self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.call_history=call_history
        self.directory_catalog=directory_catalog
        self._history_table_cache={}
        self._metric_def_cache={}
        self.fingerprint=source_fingerprint;self.engine=QueryEngine(self.root/'jobs')
        self.workers={};self.lock=threading.Lock()
        self._configure_metric_defaults(metric_defaults or {})

    def _configure_metric_defaults(self, config):
        self.metric_defaults_version = config.get('version')
        self.metric_defaults = {}
        self.metric_definitions = {}
        if config.get('entries') and not self.metric_defaults_version:
            raise ValueError('Metric defaults require a version')
        for entry in config.get('entries', []):
            method = entry['method']
            if method not in ROUTES:
                raise ValueError('Unknown metric default route')
            metric_id = source_id(entry['metric_id'])
            definition = {
                'metric_id': metric_id, 'name': entry['name'], 'key': entry['key'],
                'description': entry.get('description'),
            }
            self.metric_definitions[method, metric_id] = definition
            for alias in {entry['key'], *entry.get('aliases', [])}:
                self.metric_defaults.setdefault((method, alias.strip().casefold()), []).append(definition)

    def _reserve_evidence(self, job_id, folder, size):
        """Called under the global evidence lock and the current job lock."""
        total=job_total=0
        now=time.time()
        with self.engine._db() as db:
            cached_stats={row['job']:dict(row) for row in db.execute('SELECT job,dir_mtime_ns,total_bytes,has_uncommitted FROM evidence_dir_stats')}
        committed_by_job=None
        updates=[]
        disk_jobs=set()
        for directory in folder.parent.iterdir():
            if directory.is_symlink() or not directory.is_dir():
                continue
            name=directory.name
            disk_jobs.add(name)
            try:
                dir_mtime_ns=directory.stat().st_mtime_ns
            except OSError:
                continue
            cached=cached_stats.get(name)
            if name != job_id and cached is not None and cached['dir_mtime_ns']==dir_mtime_ns and cached['has_uncommitted']==0:
                total+=cached['total_bytes']
                continue
            other_lock=None
            if name != job_id:
                # Never wait for another worker while holding the global lock.
                other_lock=(self.engine.root/(name+'.lock')).open('a') if re.fullmatch('[0-9a-f]{32}',name) else None
                if other_lock:
                    if (os.fstat(other_lock.fileno()).st_mode & 0o777) != 0o600:
                        os.fchmod(other_lock.fileno(),0o600)
                    try:fcntl.flock(other_lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
                    except BlockingIOError:
                        other_lock.close();other_lock=None
                        locked=True
                    else:locked=False
                else:locked=True
            else:locked=False
            try:
                committed=set()
                if not locked:
                    if committed_by_job is None:
                        committed_by_job={}
                        with self.engine._db() as db:
                            for row in db.execute("SELECT job,idx,evidence_id FROM shards WHERE state='done'"):
                                committed_by_job.setdefault(row['job'],set()).add((row['evidence_id'] or str(row['idx']))+'.json')
                            for row in db.execute("SELECT job,evidence_id FROM attempts WHERE state='committed' AND evidence_id IS NOT NULL"):
                                committed_by_job.setdefault(row['job'],set()).add(row['evidence_id']+'.json')
                    committed=committed_by_job.get(name,set())
                dir_bytes=0
                has_uncommitted=locked
                deleted_any=False
                for path in directory.glob('*.json'):
                    if path.is_symlink():continue
                    info=path.stat()
                    if not locked and path.name not in committed and now-info.st_mtime>EVIDENCE_ORPHAN_RETENTION_SECONDS:
                        path.unlink(missing_ok=True)
                        deleted_any=True
                    else:
                        if not locked and path.name not in committed:
                            has_uncommitted=True
                        dir_bytes+=info.st_size
                total+=dir_bytes
                if name==job_id:
                    job_total=dir_bytes
                else:
                    final_mtime_ns=directory.stat().st_mtime_ns if deleted_any else dir_mtime_ns
                    updates.append((name,final_mtime_ns,dir_bytes,int(has_uncommitted)))
            finally:
                if other_lock:other_lock.close()
        stale_jobs=[k for k in cached_stats if k not in disk_jobs]
        if updates or stale_jobs:
            with self.engine._db() as db:
                if updates:
                    db.executemany('INSERT OR REPLACE INTO evidence_dir_stats(job,dir_mtime_ns,total_bytes,has_uncommitted) VALUES(?,?,?,?)',updates)
                if stale_jobs:
                    db.executemany('DELETE FROM evidence_dir_stats WHERE job=?',[(k,) for k in stale_jobs])
        if job_total+size>EVIDENCE_JOB_MAX_BYTES:
            raise ValueError('Source evidence storage budget exceeded')
        if total+size>EVIDENCE_TOTAL_MAX_BYTES:
            raise ValueError('Global source evidence storage budget exceeded')

    def _lookup_metric_definition(self, method, metric_id):
        configured = self.metric_definitions.get((method, metric_id))
        if configured is not None:
            return {
                'reported_count': 1, 'next_page': None,
                'rows': [{'MEAS_ID': metric_id, 'NAME_CHN': configured['name'], 'DESCR': configured['description']}],
                'configured': True,
            }
        cached = self._metric_def_cache.get((method, metric_id))
        if cached is not None and time.monotonic() - cached[0] < 300:
            return cached[1]
        table = ROUTES[method][1]
        if callable(self.directory_catalog):
            catalog = self.directory_catalog()
            res = catalog.directory('metrics', query=metric_id, table=table, limit=20)
            matched = []
            for idx, row in enumerate(res.get('rows', [])):
                codes = (res.get('codes') or [])[idx] if idx < len(res.get('codes') or []) else {}
                row_mid = str(codes.get('MEAS_ID') or row.get('MEAS_ID') or '')
                row_tbl = str(codes.get('TABLE_NAME_ENG') or row.get('TABLE_NAME_ENG') or '')
                if row_mid == metric_id and (not row_tbl or row_tbl == table):
                    matched.append({'MEAS_ID': metric_id, 'NAME_CHN': row.get('NAME_CHN'), 'DESCR': row.get('DESCR')})
            if matched:
                out = {'reported_count': len(matched), 'next_page': None, 'rows': matched, 'configured': False}
                self._metric_def_cache[(method, metric_id)] = (time.monotonic(), out)
                return out
            if res.get('next_page') is None:
                return {'reported_count': 0, 'next_page': None, 'rows': [], 'configured': False}
        sql = "SELECT MEAS_ID,NAME_CHN,DESCR FROM SG_DB:SG_SYS_MEAS_B WHERE TABLE_NAME_ENG='" + table + "' AND MEAS_ID='" + metric_id + "'"
        definition = query_sql(self.call, 'SG_SYS_MEAS_B', ['MEAS_ID', 'NAME_CHN', 'DESCR'], sql, page_size=20)
        out = {**definition, 'configured': False}
        if definition.get('reported_count', 0) > 0:
            self._metric_def_cache[(method, metric_id)] = (time.monotonic(), out)
        return out

    def resolve_default_metric(self,method,business_metric):
        if method not in ROUTES or not isinstance(business_metric,str) or not business_metric.strip():
            return []
        return [dict(candidate) for candidate in self.metric_defaults.get((method,business_metric.strip().casefold()),[])]

    def discover(self,method=None,object_ids=None,metric_id=None,start_time=None,end_time=None,sample_minutes=1,lookup_source=False,business_metric=None):
        from .guidance import SELF_DESCRIPTION,WORKFLOW,OBJECT_MODELS
        result={'methods':{name:{'service':'dcloud.bigdata.measure.'+v[0],'model_table':v[1],
            'verification':'SDK_declared; read responses establish actual object/window availability'} for name,v in ROUTES.items()},
            'source_fingerprint':self.fingerprint,'data_type':'raw_only_0','sample_minutes':[n for n in range(1,61) if 60%n==0],
            'numeric_flag':'isNull=1 is numeric presence in the bundled SDK, not a null marker',
            'business_quality':'unknown','unit_basis':'not_provided_by_primary_metric_dictionary',
            'time_axis':'time from source create_time; collectTime preserved separately',
            'query_interval':'[start,end)','maximum_objects':10,'maximum_points_per_source_shard':1000,
            'background_workers':2,'organization_model':'not_authorized',
            'workflow':WORKFLOW,'object_models':OBJECT_MODELS,
            'data_source_rule':SELF_DESCRIPTION['runtime_rules']['identity'],'next_actions':[]}
        result['metric_defaults_version'] = self.metric_defaults_version
        if business_metric is not None and metric_id is None:
            if method not in ROUTES:
                raise ValueError('Business metric resolution requires a supported method')
            candidates = self.resolve_default_metric(method, business_metric)
            result['metric_default_candidates'] = candidates
            result['metric_default_status'] = 'configured' if candidates else 'unconfigured'
            if not candidates:
                return result
            result['metric_default'] = dict(candidates[0])
            if object_ids is None and not lookup_source:
                return result
            metric_id = candidates[0]['metric_id']
        scoped=(method,object_ids,metric_id)
        if lookup_source and not any(v is not None for v in scoped):raise ValueError('Source key lookup requires method, object_ids, metric_id and original time window')
        if not any(v is not None for v in scoped):return result
        if any(v is None for v in scoped):raise ValueError('Binding lookup requires method, object_ids and metric_id together')
        if not isinstance(object_ids,list) or not 1<=len(object_ids)<=10 or len(set(object_ids))!=len(object_ids):raise ValueError('Select 1–10 unique source objects')
        object_ids=[source_id(v) for v in object_ids];source_id(metric_id)
        if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:raise ValueError('Sampling must divide 60 minutes')
        if (start_time is None)!=(end_time is None):raise ValueError('Provide both original endpoints')
        if start_time is not None:
            start,end=aware(start_time),aware(end_time)
            if start>=end or any(t.second or t.microsecond for t in (start,end)):raise ValueError('Minute-aligned increasing window required')
        from .bindings import observed_bindings
        result.update(observed_bindings(self,method,object_ids,metric_id))
        if lookup_source:
            if start_time is None:raise ValueError('Source key lookup requires the original time window')
            from .bindings import source_record_candidates
            try:
                result.update(source_record_candidates(self,method,object_ids,metric_id,start_time,end_time))
                candidates=result['candidate_bindings']
                result['binding_status']='source_scan_incomplete' if not result['source_key_scan_complete'] else 'unique_source_candidate' if len(candidates)==1 else 'ambiguous' if candidates else 'not_observed'
            except BridgeError as error:
                result['source_lookup_state']='failed';result['binding_status']='source_key_lookup_failed'
                result['source_lookup_error']={'reason':error.reason,'source_code':error.source_code}
            if result.get('candidate_bindings'):
                verified_by_source={b['data_source_id']:b for b in result.get('verified_bindings',[])}
                for candidate in result['candidate_bindings']:
                    verified=verified_by_source.get(candidate['data_source_id'])
                    candidate['observed_in_local_rpc']=verified is not None
                    candidate['observed_evidence_count']=len(verified['evidence']) if verified else 0
            try:
                declaration=self._lookup_metric_definition(method,metric_id)
                if declaration['reported_count']==0:
                    result['metric_declaration_status']='not_declared_for_object_type'
                else:
                    result['metric_declaration_status']='declared'
            except BridgeError:
                pass
        reason={'not_observed':'data_source_binding_not_observed','ambiguous':'data_source_binding_ambiguous','scan_incomplete':'binding_evidence_scan_incomplete','source_scan_incomplete':'binding_evidence_scan_incomplete','source_key_lookup_failed':'source_key_lookup_failed'}.get(result['binding_status'])
        result['gaps']=[] if reason is None else [{'reason':reason,'message':'未取得唯一完整的源内数据源绑定证据；保留原对象、指标、日期和采样，停止猜码，报告缺口或澄清候选。','scope':{'object_ids':object_ids,'metric_id':metric_id}}]
        if result.get('metric_declaration_status')=='not_declared_for_object_type':
            history_year=str(aware(start_time).astimezone(CHINA).year) if start_time is not None else '{year}'
            history_table=ROUTES[method][1].removesuffix('_B')+'_H1_MEA_'+history_year
            result['gaps'].insert(0,{'reason':'metric_not_declared_for_object_type','message':f"量测指标 {metric_id} 未在 {ROUTES[method][1]} 声明，直接调用 prepare_national_measurement_query 会被拒绝；若目录将其登记于其他表但 {history_table} 存在记录，请改用 prepare_national_query 结构化查询，或改选 {ROUTES[method][1]} 已声明指标。",'scope':{'object_ids':object_ids,'metric_id':metric_id,'expected_object_table':ROUTES[method][1],'suggested_history_table':history_table}})
        elif result['binding_status'] in {'unique_observed','unique_source_candidate'} and start_time is not None:
            binding=(result['candidate_bindings'] if result['binding_status']=='unique_source_candidate' else result['verified_bindings'])[0]
            window=min(6*3600,(1000//len(object_ids))*sample_minutes*60)
            estimated_shards=len(plan_query(self.fingerprint,start_time,end_time,window,'Asia/Shanghai',{}).shards)
            prepare_args={
                'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':binding['data_source_id'],
                'start_time':start_time,'end_time':end_time,'sample_minutes':sample_minutes,
            }
            if estimated_shards<=10:
                prepare_args.update({
                    'wait_seconds':15,
                    'max_initial_calls':max(1,min(10,estimated_shards)),
                    'background_if_incomplete':True,
                    'inline_limit':20,
                })
                purpose='单步完成短窗准备、有界取数、完整任务统计及首屏样本返回；超时自动转后台（来源为历史键候选时，正式RPC及该窗数值覆盖仍须本次取数验证）'
            else:
                prepare_args.update({
                    'wait_seconds':10,
                    'max_initial_calls':4,
                    'background_if_incomplete':True,
                })
                purpose='准备长窗计划并在预算内预取首批分片，未完成自动转后台（来源为历史键候选时，正式RPC及该窗数值覆盖仍须取数验证）'
            result['next_actions']=[{'tool':'prepare_national_measurement_query','arguments':prepare_args,'purpose':purpose}]
        elif result['binding_status']=='ambiguous' and lookup_source and start_time is not None and len(object_ids)==1 and 2<=len(result.get('candidate_bindings',[]))<=3:
            sample_start=aware(start_time)
            sample_end=min(aware(end_time),sample_start+timedelta(hours=1))
            window_arg=[{'start_time':sample_start.isoformat(),'end_time':sample_end.isoformat()}]
            result['next_actions']=[{
                'tool':'sample_national_measurement_windows',
                'arguments':{
                    'method':method,'object_id':object_ids[0],'metric_id':metric_id,
                    'data_source_id':candidate['data_source_id'],'windows':window_arg,'sample_minutes':sample_minutes,
                },
                'applicable_when':f"需核实候选数据源 {candidate['data_source_id']} 在原窗口首小时是否有非空正式RPC读数",
                'purpose':'按候选数据源分别试查原窗首小时覆盖，禁止猜码或混算',
            } for candidate in result['candidate_bindings']]
        return result

    def prepare(self,method,object_ids,metric_id,data_source_id,start_time,end_time,sample_minutes=1,max_source_calls=10000):
        if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
        if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:raise ValueError('Sampling must divide 60 minutes')
        positive(max_source_calls,'max_source_calls')
        if max_source_calls>10000:raise ValueError('At most 10000 source calls per task')
        if not isinstance(object_ids,list) or not 1<=len(object_ids)<=10 or len(set(object_ids))!=len(object_ids):raise ValueError('Select 1–10 unique source objects')
        object_ids=[source_id(v) for v in object_ids];source_id(metric_id);source_id(data_source_id)
        if data_source_id in {'national-sg','epri-national-dispatch-bus',self.fingerprint}:raise BridgeError('data_source_is_provider_label')
        start,end=aware(start_time),aware(end_time)
        if any(t.second or t.microsecond for t in (start,end)):raise ValueError('Raw minute queries require minute-aligned endpoints')
        if start>=end:raise ValueError('Start must precede end')
        # Definitions are scoped to object table; never reuse metric labels across types.
        definition=self._lookup_metric_definition(method,metric_id)
        if definition['reported_count']==0:raise BridgeError('metric_not_declared_for_object_type')
        query={'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':data_source_id,
               'sample_minutes':sample_minutes,'temporal_semantics':temporal_semantics(sample_minutes),'unit':None,'metric_definitions':definition['rows'],
               'metric_definition_count':definition['reported_count'],'metric_definitions_complete':definition['next_page'] is None,
               'unit_basis':'not_provided_by_source','business_quality':'unknown'}
        if definition.get('configured'):
            query['metric_defaults_version'] = self.metric_defaults_version
        window=min(6*3600,(1000//len(object_ids))*sample_minutes*60)
        plan=plan_query(self.fingerprint,start_time,end_time,window,'Asia/Shanghai',query)
        job=self.engine.create(plan,max_source_calls=max_source_calls)
        return {'task':task_status(job,'measurement_query','queued',completed=0,total=len(plan.shards),unit='shards'),
                'job_id':job,'state':'queued','source_shards':len(plan.shards),'source_fingerprint':self.fingerprint,
                'object_ids':object_ids,'metric_id':metric_id,'data_source_id':data_source_id,'temporal_semantics':temporal_semantics(sample_minutes),
                'unit':None,'unit_basis':'not_provided_by_source','metric_definitions':definition['rows'],
                'business_quality':'unknown','start_time':start_time,'end_time_exclusive':end_time,
                'metric_defaults_version':query.get('metric_defaults_version'),
                'next_action':'fetch_national_measurements'}

    def _plan(self,job_id):
        with self.engine._db() as db:
            plan = self.engine.restored_plan(self.engine._job(db, job_id))
        if plan.source_fingerprint!=self.fingerprint:raise ValueError('Measurement task belongs to another source')
        return plan,json.loads(plan.query_json)

    @staticmethod
    def source_request(query,shard):
        start,end=aware(shard.start),aware(shard.end)
        params={'ids':[{'sgDevId':obj} for obj in query['object_ids']], 'measType':query['metric_id'],
                'dataSourceId':query['data_source_id'],'startTime':int(start.timestamp()*1000),
                'endTime':int(end.timestamp()*1000),'dataType':0,'interval':1,'timeSpace':query['sample_minutes']}
        return {'service':'dcloud.bigdata.measure.'+ROUTES[query['method']][0], 'method':query['method'],'params':params}

    def _fetch_page(self,query,job_id,shard,timeout):
        from data_gateway.diagnostics import capture_caller,use_trace
        trace,sink=capture_caller();trace.update(job_id=job_id,shard_index=shard.index)
        with use_trace(trace,sink):
            return self._fetch_page_with_trace(query,job_id,shard,timeout)

    def _fetch_page_with_trace(self,query,job_id,shard,timeout):
        from data_gateway.diagnostics import current_trace,span
        start,end=aware(shard.start),aware(shard.end)
        request=self.source_request(query,shard)
        with span('national.measurement.shard') as trace:
            trace.update(job_id=job_id,shard_index=shard.index)
            correlation=dict(current_trace() or {})
            correlation.update(job_id=job_id,shard_index=shard.index)
            envelope=self.call(request,timeout)
        if envelope.get('success')is not True:raise BridgeError('source_measurement_proxy_error')
        body=envelope.get('body');packet=json.loads(body) if isinstance(body,str) else body
        normalized=normalize_measurements(packet,query['object_ids'],shard.start,shard.end,query['sample_minutes'],query['metric_id'],query['data_source_id'])
        # Keep each attempt immutable. The engine binds the selected digest in its
        # page transaction, so an uncommitted attempt cannot become binding evidence.
        evidence=self.root/'source-pages'/job_id;evidence.mkdir(parents=True,exist_ok=True,mode=0o700)
        evidence_id=f'{shard.index}-{current_attempt_id.get() or uuid.uuid4().hex}'
        raw=json.dumps({'attempt_id':evidence_id,'request':request,'response':packet,'correlation':correlation,'assessment':{k:v for k,v in normalized.items() if k!='points'}},ensure_ascii=False,allow_nan=False).encode()
        if len(raw)>2_162_688:raise ValueError('Source evidence exceeds byte budget')
        lock_fd=os.open(evidence.parent/'.evidence.lock',os.O_CREAT|os.O_RDWR,0o600)
        try:
            fcntl.flock(lock_fd,fcntl.LOCK_EX)
            self._reserve_evidence(job_id,evidence,len(raw))
            from data_gateway.atomic_files import atomic_write_text
            atomic_write_text(evidence/(evidence_id+'.json'),raw.decode(),sync_parent=True)
        finally:os.close(lock_fd)
        step=query['sample_minutes']*60;first=((int(start.timestamp())+step-1)//step)*step
        expected=len(range(first,int(end.timestamp()),step))*len(query['object_ids'])
        points=[Point(**p) for p in normalized['points']]
        complete=expected>0 and len(points)==expected and all(p.quality=='valid' and aware(p.time).timestamp()%step==0 for p in points)
        return Page(points,coverage_verified=complete,response_bytes=len(json.dumps(packet,ensure_ascii=False,allow_nan=False).encode()),
                    evidence_id=evidence_id,evidence_sha256=hashlib.sha256(raw).hexdigest())

    def monitor_state(self):
        """Read indexed local progress only, without opening source evidence."""
        from contextlib import closing
        import sqlite3
        workers = self.workers.copy()
        with closing(sqlite3.connect(self.engine.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute("""SELECT id AS job_id,state,source_calls,max_calls AS max_source_calls,
                (SELECT count(*) FROM shards WHERE job=jobs.id) AS total_shards,
                (SELECT count(*) FROM shards WHERE job=jobs.id AND state='done') AS completed_shards,
                (SELECT count(*) FROM points WHERE job=jobs.id) AS stored_rows
                FROM jobs WHERE json_extract(plan,'$.source_fingerprint')=?
                ORDER BY state='running' DESC,rowid DESC LIMIT 51""",(self.fingerprint,))
            jobs = [dict(row, type='measurement_query') for row in rows]
        for job in jobs:
            worker = workers.get(job['job_id'])
            job['background_running'] = bool(worker and worker.is_alive())
        return jobs

    def status(self,job_id):
        plan,query=self._plan(job_id);r=self.engine.summary(job_id)
        r['task']=task_status(job_id,'measurement_query',r['state'],completed=r['completed_shards'],
                              total=r['total_shards'],unit='shards',recovery='explicit_retry' if r['state']=='failed' else None)
        thread=self.workers.get(job_id)
        r.update({'query':query,'temporal_semantics':temporal_semantics(query['sample_minutes']),'start_time':plan.shards[0].start,'end_time_exclusive':plan.shards[-1].end,
                  'business_quality':'unknown','unit':None,'unit_basis':'not_provided_by_source',
                  'aggregate_scope':'numeric_present_raw_samples; not energy or engineering-quality certification',
                  'time_axis':'source_time_not_collectTime','background_running':bool(thread and thread.is_alive())})
        step=query['sample_minutes']*60
        start,end=aware(plan.shards[0].start),aware(plan.shards[-1].end)
        first=((int(start.timestamp())+step-1)//step)*step
        r['expected_point_count']=len(range(first,int(end.timestamp()),step))*len(query['object_ids'])
        r['execution_complete']=r['state']=='succeeded'
        from .bus_observation import empty,present
        r['service_bus_calls']=self.call_history(job_id,r['source_calls']) if self.call_history else present(empty(),r['source_calls'],'job_business_fetch')
        r['data_status']='empty_unverified' if r['execution_complete'] and r['point_count']==0 else 'verified_numeric_grid' if r['data_coverage']=='verified' else 'partial_or_unverified' if r['point_count'] else 'not_available_yet'
        r['gaps']=[]
        if r['data_status']=='empty_unverified':
            r['gaps']=[{'reason':'empty_measurement_result','message':'该准确参数下源返回0点，采样覆盖未知；不证明该时段所有数据源无数。核对有证据的数据源绑定，不改日期/采样，不自动回退历史宽表。','scope':{'job_id':job_id,'expected_point_count':r['expected_point_count'],'data_source_id':query['data_source_id']}}]
        elif r['point_count'] and r['data_coverage']!='verified':
            r['gaps']=[{'reason':'measurement_coverage_unverified','message':'已有记录不证明完整采样覆盖；只报告实际已取得范围。','scope':{'job_id':job_id}}]
        return r

    def fetch(self,job_id,max_calls=10,retry_failed=False,background=False,*,slot_seconds=30):
        plan,query=self._plan(job_id);positive(max_calls,'max_calls')
        if max_calls>50:raise ValueError('At most 50 calls per advance step')
        def advance(retry):
            return self.engine.advance(job_id,lambda shard,cursor,timeout:self._fetch_page(query,job_id,shard,timeout),
                source_fingerprint=self.fingerprint,max_calls=max_calls,max_elapsed_seconds=slot_seconds,retry_failed=retry)
        if not background:advance(retry_failed);return self.status(job_id)
        with self.lock:
            if job_id in self.workers and self.workers[job_id].is_alive():return self.status(job_id)
            if sum(t.is_alive() for t in self.workers.values())>=2:raise ValueError('Two background jobs already active')
            context=contextvars.copy_context()
            def worker():
                from .operations import SOURCE_CALLS
                counter_token=SOURCE_CALLS.set(None)
                retry=retry_failed
                try:
                    while True:
                        r=advance(retry);retry=False
                        if r['state']!='paused':break
                finally:
                    SOURCE_CALLS.reset(counter_token)
                    with self.lock:self.workers.pop(job_id,None)
            thread=threading.Thread(target=lambda:context.run(worker),name='national-measurements-'+job_id[:8],daemon=True)
            self.workers[job_id]=thread;thread.start()
        return self.status(job_id)

    def sample_windows(self, method, object_id, metric_id, data_source_id, windows, sample_minutes=1):
        bounds = []
        for window in windows:
            if set(window) != {"start_time", "end_time"}:
                raise ValueError("Each sample window requires start_time and end_time")
            start, end = aware(window["start_time"]), aware(window["end_time"])
            if not timedelta(0) < end - start <= timedelta(hours=1):
                raise ValueError("Each sample window must be at most one hour")
            if any(value.second or value.microsecond for value in (start, end)):
                raise ValueError("Sample windows require minute-aligned endpoints")
            bounds.append(dict(window))
        if not 1 <= len(bounds) <= 3:
            raise ValueError("Select one to three sample windows")
        observations = []
        for window in bounds:
            try:
                job = self.prepare(method, [object_id], metric_id, data_source_id,
                    **window, sample_minutes=sample_minutes, max_source_calls=2)
                fetched = self.fetch(job["job_id"], max_calls=2)
                page = self.read(job["job_id"], limit=60)
                observations.append({**window, "result": page, "state": fetched["state"],
                                     "aggregates": fetched.get("aggregates", []),
                                     "aggregate_scope": fetched["aggregate_scope"]})
            except BridgeError as error:
                observations.append({**window, "state": "failed", "reason": error.reason})
        return {"windows": observations, "scope": "explicit_windows_only",
                "gaps": [{"reason": "sample_window_incomplete", "message": "部分短窗未完成"}]
                        if any(item["state"] != "succeeded" for item in observations) else []}

    def read(self,job_id,cursor=None,limit=100):
        status=self.status(job_id);r=self.engine.read(job_id,cursor=cursor,limit=limit)
        r.update({k:status[k] for k in ('task','unit','unit_basis','business_quality','time_axis','temporal_semantics','data_status','data_coverage','expected_point_count','point_count','execution_complete','gaps','service_bus_calls')})
        return r

    def read_hour(self,job_id,object_id,hour_start):
        """Read at most one local minute-sampled series/hour, never query the source."""
        from datetime import timedelta
        from .hourly_mean import summarize_hour
        plan,query=self._plan(job_id)
        if object_id not in query['object_ids']:
            raise ValueError('Object does not belong to source task')
        start=aware(hour_start).astimezone(CHINA)
        # Validate cadence and clock alignment even for empty buckets.
        summarize_hour([],start.isoformat(),query['sample_minutes'])
        end=start+timedelta(hours=1)
        lower=aware(plan.shards[0].start);upper=aware(plan.shards[-1].end)
        if start>=upper or end<=lower:
            raise ValueError('Hour does not intersect source task')
        series=json.dumps({'object_id':object_id,'metric_id':query['metric_id'],
                           'data_source_id':query['data_source_id']},sort_keys=True,separators=(',',':'))
        with self.engine._db() as db:
            if self.engine._job(db,job_id)['state']!='succeeded':
                raise ValueError('Complete the source task before aggregation')
            rows=list(db.execute('SELECT time,value,quality FROM points WHERE job=? AND series=? AND time>=? AND time<? ORDER BY time LIMIT 61',
                                 (job_id,series,start.astimezone(timezone.utc).isoformat(),end.astimezone(timezone.utc).isoformat())))
        result=summarize_hour([dict(row) for row in rows],start.isoformat(),query['sample_minutes'])
        result.update(series=series,unit=query.get('unit'),
                      window_complete=lower<=start and end<=upper)
        result['sample_coverage_complete']=result['sample_coverage_complete'] and result['window_complete']
        return result

    def cancel(self,job_id):
        self._plan(job_id);self.engine.cancel(job_id);return self.status(job_id)
