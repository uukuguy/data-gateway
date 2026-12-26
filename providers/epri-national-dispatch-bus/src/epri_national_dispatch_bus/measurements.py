"""Raw national measurements: logical record time, numeric presence and source evidence."""
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation, localcontext
import contextvars
import fcntl
import hashlib
import math
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
import uuid
from zoneinfo import ZoneInfo
from .directory_projection import CORE_TABLES, CODE_TO_CORE, object_code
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
METHOD_OBJECT_CODE = {method: CORE_TABLES[table]['object_type'] for method, (_, table) in ROUTES.items()}
OBJ_ID_EXPECTED_TABLE = {code: item[0] for code, item in CODE_TO_CORE.items()}


def metric_match_basis(method, table, object_code):
    # Some grid metrics are registered on the generator table. A known object
    # type wins in both directions, including the inverse table lookup.
    if object_code and object_code != METHOD_OBJECT_CODE[method]:
        return None
    if table == ROUTES[method][1]:
        return 'table_exact'
    if object_code == METHOD_OBJECT_CODE[method]:
        return 'object_type_match'
    if not table and not object_code:
        return 'unscoped_generic'
    return None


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


def normalize_measurements(packet,object_ids,start_time,end_time,sample_minutes,metric_id='unknown',data_source_id='unknown',unit=None):
    from .unit_conventions import resolve_metric_unit, unit_convention_note
    resolved_unit = resolve_metric_unit(metric_id=metric_id, declared_unit=unit)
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
            points.append(asdict(Point(series,stamp.isoformat(),number,resolved_unit['unit'],quality,
                {'object_id':obj,'metric_id':metric_id,'data_source_id':data_source_id,
                 'source_flag':flag,'source_time_ms':raw_time,'collect_time':collected,
                 'collection_time_outside_query':collect_outside,'collection_time_interpretation':collect_basis,'business_quality':'unknown',
                 'logical_time_basis':'source_create_time','raw_value':str(raw) if isinstance(raw,float) and not math.isfinite(raw) else raw})))
    return {'points':points,'excluded_endpoints':excluded,'collection_time_outside_query':outside,
            'unit':resolved_unit['unit'],'unit_basis':resolved_unit['basis'],
            'unit_convention':unit_convention_note(resolved_unit),'business_quality':'unknown',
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
        from .binding_atlas import BindingAtlas
        self.binding_atlas=BindingAtlas(self.engine.path)
        self.binding_atlas.configure_lazy_backfill(self)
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
                # Older instance configurations mixed full, society and distributed scopes.
                if method == 'PwrgridConMeasure' and any(
                    marker in alias and marker not in definition['name']
                    for marker in ('全社会', '全口径', '含低压分布式', '直调口径')
                ):
                    continue
                self.metric_defaults.setdefault((method, alias.strip().casefold()), []).append(definition)

    def _reserve_evidence(self, job_id, folder, size):
        """Called under the global evidence lock and the current job lock."""
        total=job_total=0
        now=time.time()
        with self.engine._db() as db:
            cached_stats={row['job']:dict(row) for row in db.execute('SELECT job,dir_mtime_ns,total_bytes,has_uncommitted FROM evidence_dir_stats')}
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
                # Each immutable page counts towards the quota, even before
                # commit. Only an expired page (or another job's cache entry)
                # needs a commit lookup. Never scan every job's history here.
                committed = None
                dir_bytes = 0
                has_uncommitted = locked
                deleted_any = False
                with os.scandir(directory) as entries:
                    for entry in entries:
                        if not entry.name.endswith('.json'):
                            continue
                        info = entry.stat(follow_symlinks=False)
                        if stat.S_ISLNK(info.st_mode):
                            continue
                        expired = now - info.st_mtime > EVIDENCE_ORPHAN_RETENTION_SECONDS
                        if not locked and (expired or name != job_id):
                            if committed is None:
                                with self.engine._db() as db:
                                    committed = {
                                        (row['evidence_id'] or str(row['idx'])) + '.json'
                                        for row in db.execute(
                                            "SELECT idx,evidence_id FROM shards WHERE job=? AND state='done'", (name,))
                                    }
                                    committed.update(
                                        row['evidence_id'] + '.json' for row in db.execute(
                                            "SELECT evidence_id FROM attempts WHERE job=? AND state='committed' "
                                            "AND evidence_id IS NOT NULL", (name,)))
                            if entry.name not in committed:
                                if expired:
                                    Path(entry.path).unlink(missing_ok=True)
                                    deleted_any = True
                                    continue
                                has_uncommitted = True
                        dir_bytes += info.st_size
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
        catalog = self.directory_catalog() if callable(self.directory_catalog) else None
        # A configured alias cannot override published object/metric declarations.
        if configured is not None and not getattr(catalog, 'has_metric_generation', lambda: False)():
            return {
                'reported_count': 1, 'next_page': None,
                'rows': [{'MEAS_ID': metric_id, 'NAME_CHN': configured['name'], 'DESCR': configured['description']}],
                'configured': True,
            }
        # The catalog owns generation freshness. A second TTL must not outlive it.
        cached = self._metric_def_cache.get((method, metric_id))
        if cached is not None and time.monotonic() - cached[0] < 300:
            return cached[1]
        columns = ['MEAS_ID', 'NAME_CHN', 'DESCR', 'TABLE_NAME_ENG', 'OBJ_ID']
        groups = {'table_exact': [], 'object_type_match': [], 'unscoped_generic': []}
        page = 1
        while page is not None:
            if catalog is not None:
                result = catalog.directory('metrics', query=metric_id, page_index=page, limit=200)
            else:
                sql = f"SELECT {','.join(columns)} FROM SG_DB:SG_SYS_MEAS_B WHERE MEAS_ID='{source_id(metric_id)}'"
                result = query_sql(self.call, 'SG_SYS_MEAS_B', columns, sql, page_index=page, page_size=200)
            codes = result.get('codes') or []
            for index, row in enumerate(result['rows']):
                raw = codes[index] if index < len(codes) else {}
                values = {k: str(raw.get(k) or row.get(k) or '').strip()
                          for k in ('MEAS_ID', 'TABLE_NAME_ENG', 'OBJ_ID')}
                if values['MEAS_ID'] != metric_id:
                    continue
                basis = metric_match_basis(method, values['TABLE_NAME_ENG'], values['OBJ_ID'])
                if basis:
                    groups[basis].append({**values, 'NAME_CHN': row.get('NAME_CHN'),
                                          'DESCR': row.get('DESCR'), 'match_basis': basis})
            page = result.get('next_page')
        for basis, rows in groups.items():
            if rows:
                out = {'reported_count': len(rows), 'next_page': None, 'rows': rows,
                       'configured': configured is not None, 'match_basis': basis}
                if basis == 'object_type_match':
                    out['catalog_table_mismatch'] = True
                if catalog is None:
                    self._metric_def_cache[(method, metric_id)] = (time.monotonic(), out)
                return out
        return {'reported_count': 0, 'next_page': None, 'rows': [], 'configured': False}

    def resolve_default_metric(self,method,business_metric):
        if method not in ROUTES or not isinstance(business_metric,str) or not business_metric.strip():
            return []
        candidates = self.metric_defaults.get((method, business_metric.strip().casefold()), [])
        if not candidates:
            return []
        catalog = self.directory_catalog() if callable(self.directory_catalog) else None
        if getattr(catalog, 'has_metric_generation', lambda: False)():
            return [dict(c) for c in candidates
                    if self._lookup_metric_definition(method, c['metric_id'])['reported_count']]
        return [dict(c) for c in candidates]

    @staticmethod
    def _strip_metric_modifiers(text):
        core = text or ''
        for mod in ('含低压分布式口径', '接入电网口径', '全社会口径', '直调口径', '调度口径', '全口径', '有功功率', '无功功率', '有功', '无功', '功率'):
            core = core.replace(mod, '')
        return core

    @staticmethod
    def _assert_object_ids_match_method(method, object_ids):
        for oid in object_ids:
            code = object_code(oid)
            if not code or code == METHOD_OBJECT_CODE.get(method):
                continue
            expected = next((m for m, c in METHOD_OBJECT_CODE.items() if c == code), None)
            err = BridgeError('object_id_method_mismatch')
            err.public_details = {
                'object_ids': [v for v in object_ids if object_code(v) == code],
                'method': method, 'expected_method': expected,
                'expected_object_table': OBJ_ID_EXPECTED_TABLE.get(code, 'SG_ORG_DCC_B'),
                'route_status': 'supported' if expected else 'no_native_route',
            }
            raise err

    def _same_table_alternatives(self, method, metric_id, limit=5):
        if not callable(self.directory_catalog):
            return []
        expected_table = ROUTES[method][1]
        try:
            catalog = self.directory_catalog()
            target_res = catalog.directory('metrics', query=metric_id, limit=5, allow_source=False)
        except BridgeError:
            return []
        target_name = ''
        target_mtype = ''
        for idx, row in enumerate(target_res.get('rows', [])):
            codes = (target_res.get('codes') or [])[idx] if idx < len(target_res.get('codes') or []) else {}
            if str(codes.get('MEAS_ID') or row.get('MEAS_ID') or '') == metric_id:
                target_name = str(row.get('NAME_CHN') or '')
                target_mtype = str(codes.get('MEAS_TYPE') or row.get('MEAS_TYPE') or '')
                break
        if not target_name and not target_mtype:
            return []
        pool_rows = []
        pool_codes = []
        try:
            page_index = 1
            while page_index is not None:
                pool_res = catalog.directory('metrics', table=expected_table, page_index=page_index, limit=200, allow_source=False)
                rows = pool_res.get('rows', [])
                if not rows:
                    break
                pool_rows.extend(rows)
                codes = pool_res.get('codes') or []
                pool_codes.extend(codes[idx] if idx < len(codes) else {} for idx in range(len(rows)))
                page_index = pool_res.get('next_page')
        except BridgeError:
            if not pool_rows:
                return []
        core_target = self._strip_metric_modifiers(target_name)
        core_bi = {core_target[i:i+2] for i in range(max(0, len(core_target) - 1))}
        core_ch = set(core_target)
        raw_bi = {target_name[i:i+2] for i in range(max(0, len(target_name) - 1))}
        scored = []
        seen = set()
        for idx, row in enumerate(pool_rows):
            codes = pool_codes[idx] if idx < len(pool_codes) else {}
            mid = str(codes.get('MEAS_ID') or row.get('MEAS_ID') or '')
            tbl = str(codes.get('TABLE_NAME_ENG') or row.get('TABLE_NAME_ENG') or '')
            obj_id = str(codes.get('OBJ_ID') or row.get('OBJ_ID') or '')
            if not mid or mid == metric_id or mid in seen or not metric_match_basis(method, tbl, obj_id):
                continue
            declared_expected = OBJ_ID_EXPECTED_TABLE.get(obj_id)
            if declared_expected and declared_expected != expected_table:
                continue
            seen.add(mid)
            name = str(row.get('NAME_CHN') or '')
            mtype = str(codes.get('MEAS_TYPE') or row.get('MEAS_TYPE') or '')
            type_match = 1 if (target_mtype and mtype == target_mtype) else 0
            cand_core = self._strip_metric_modifiers(name)
            cand_core_bi = {cand_core[i:i+2] for i in range(max(0, len(cand_core) - 1))}
            cand_raw_bi = {name[i:i+2] for i in range(max(0, len(name) - 1))}
            score = (
                len(core_bi & cand_core_bi) * 6
                + len(core_ch & set(cand_core)) * 2
                + len(raw_bi & cand_raw_bi)
            )
            alt = {'MEAS_ID': mid, 'TABLE_NAME_ENG': tbl, 'OBJ_ID': obj_id}
            if name:
                alt['NAME_CHN'] = name
            if mtype:
                alt['MEAS_TYPE'] = mtype
            scored.append((type_match, score, len(name), mid, alt))
        scored.sort(key=lambda item: (-item[0], -item[1], item[2], item[3]))
        return [item[4] for item in scored[:limit]]

    def _build_metric_discovery(self,method,object_ids,metric_id,start_time,end_time,sample_minutes,lookup_source,source_candidates=None,source_error=None):
        from .bindings import observed_bindings,source_record_candidates
        declaration = None
        entry=(observed_bindings(self,method,object_ids,metric_id,max_pages=16,max_evidence_per_source=3)
               if lookup_source else observed_bindings(self,method,object_ids,metric_id))
        if lookup_source:
            if start_time is None:raise ValueError('Source key lookup requires the original time window')
            if source_candidates is None and source_error is None:
                try:
                    source_candidates=source_record_candidates(self,method,object_ids,metric_id,start_time,end_time)
                except BridgeError as error:
                    source_error=error
            if source_error is not None:
                entry['source_lookup_state']='failed';entry['binding_status']='source_key_lookup_failed'
                entry['source_lookup_error']={'reason':source_error.reason,'source_code':source_error.source_code}
            elif source_candidates is not None:
                for candidate in source_candidates.get('candidate_bindings', []):
                    for object_id in object_ids:
                        self.binding_atlas.record_observation(self.fingerprint, method, object_id,
                            metric_id, candidate['data_source_id'], status='history_key_candidate',
                            window_start=start_time, window_end=end_time, evidence_origin='source_history_key')
                entry.update(source_candidates)
                candidates=entry['candidate_bindings']
                entry['binding_status']='source_scan_incomplete' if not entry['source_key_scan_complete'] else 'unique_source_candidate' if len(candidates)==1 else 'ambiguous' if candidates else 'not_observed'
            if entry.get('candidate_bindings'):
                verified_by_source={b['data_source_id']:b for b in entry.get('verified_bindings',[])}
                for candidate in entry['candidate_bindings']:
                    verified=verified_by_source.get(candidate['data_source_id'])
                    candidate['observed_in_local_rpc']=verified is not None
                    candidate['observed_evidence_count']=len(verified['evidence']) if verified else 0
            try:
                declaration=self._lookup_metric_definition(method,metric_id)
                entry.update({k: declaration[k] for k in ('match_basis', 'catalog_table_mismatch') if k in declaration})
                entry['metric_declaration_status']='not_declared_for_object_type' if declaration['reported_count']==0 else 'declared'
            except BridgeError:
                pass
        from .unit_conventions import resolve_metric_unit, unit_convention_note
        unit_info = resolve_metric_unit(declaration['rows'] if declaration else None, metric_id=metric_id)
        entry['unit'] = unit_info['unit']
        entry['unit_basis'] = unit_info['basis']
        entry['unit_convention'] = unit_convention_note(unit_info)
        reason={'not_observed':'data_source_binding_not_observed','ambiguous':'data_source_binding_ambiguous','scan_incomplete':'binding_evidence_scan_incomplete','source_scan_incomplete':'binding_evidence_scan_incomplete','source_key_lookup_failed':'source_key_lookup_failed'}.get(entry['binding_status'])
        entry['gaps']=[] if reason is None else [{'reason':reason,'message':'未取得唯一完整的源内数据源绑定证据；保留原对象、指标、日期和采样，停止猜码，报告缺口或澄清候选。','scope':{'object_ids':object_ids,'metric_id':metric_id}}]
        entry['next_actions']=[]
        if entry.get('metric_declaration_status')=='not_declared_for_object_type':
            alternatives=self._same_table_alternatives(method,metric_id,limit=5)
            scope={'object_ids':object_ids,'metric_id':metric_id,'expected_object_table':ROUTES[method][1]}
            if alternatives:
                entry['same_table_alternatives']=alternatives
                scope['same_table_alternatives']=alternatives
            entry['gaps'].insert(0,{'reason':'metric_not_declared_for_object_type','message':f"量测指标 {metric_id} 未在 {ROUTES[method][1]} 声明，直接调用 prepare_national_measurement_query 会被拒绝；请改选 {ROUTES[method][1]} 已声明的同类指标（通过 search_national_directory(kind='metrics', table='{ROUTES[method][1]}') 核对），也不要把电网对象编码改传 GeneratorDevMeasure 等设备方法跨类型硬查（必然返空），不要改用未验收的历史宽表做结构化替代查询。",'scope':scope})
        elif entry['binding_status'] in {'unique_observed','unique_source_candidate'} and start_time is not None:
            binding=(entry['candidate_bindings'] if entry['binding_status']=='unique_source_candidate' else entry['verified_bindings'])[0]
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
                purpose='单步完成短窗准备、有界取数、完整任务统计及首屏样本返回；需按小时分时汇总可附带 include_hourly_summary=true；超时自动转后台（来源为历史键候选时，正式RPC及该窗数值覆盖仍须本次取数验证）'
            else:
                prepare_args.update({
                    'wait_seconds':10,
                    'max_initial_calls':4,
                    'background_if_incomplete':True,
                })
                purpose='准备长窗计划并在预算内预取首批分片，未完成自动转后台（来源为历史键候选时，正式RPC及该窗数值覆盖仍须取数验证）'
            entry['next_actions']=[{'tool':'prepare_national_measurement_query','arguments':prepare_args,'purpose':purpose}]
        elif entry['binding_status']=='ambiguous' and lookup_source and start_time is not None and len(object_ids)==1 and 2<=len(entry.get('candidate_bindings',[]))<=3:
            sample_start=aware(start_time)
            sample_end=min(aware(end_time),sample_start+timedelta(hours=1))
            window_arg=[{'start_time':sample_start.isoformat(),'end_time':sample_end.isoformat()}]
            entry['next_actions']=[{
                'tool':'sample_national_measurement_windows',
                'arguments':{
                    'method':method,'object_id':object_ids[0],'metric_id':metric_id,
                    'data_source_ids':[candidate['data_source_id'] for candidate in entry['candidate_bindings']],
                    'windows':window_arg,'sample_minutes':sample_minutes,
                },
                'applicable_when':'存在多个历史记录候选数据源，需在原窗首小时按回源限制核实各候选是否具备非空正式RPC读数',
                'purpose':'单次调用并列试查全部候选数据源的原窗首小时覆盖，禁止猜码或混算',
            }]
        if (not lookup_source and start_time and entry['binding_status']=='not_observed'
                and entry.get('excluded_unfresh_shards')):
            args=dict(method=method,object_ids=object_ids,metric_id=metric_id,start_time=start_time,
                      end_time=end_time,sample_minutes=sample_minutes,lookup_source=True)
            entry['next_actions']=[dict(tool='discover_national_measurements',arguments=args,
                purpose='目录已变化、历史核验已过期或时间不明，按原对象、指标和窗口重新查证来源，不沿用旧绑定。')]
        return entry

    def discover(self,method=None,object_ids=None,metric_id=None,start_time=None,end_time=None,sample_minutes=1,lookup_source=False,business_metric=None,metric_ids=None,business_metrics=None):
        from .guidance import SELF_DESCRIPTION,WORKFLOW,OBJECT_MODELS
        result={'methods':{name:{'service':'dcloud.bigdata.measure.'+v[0],'model_table':v[1],
            'verification':'SDK_declared; read responses establish actual object/window availability'} for name,v in ROUTES.items()},
            'source_fingerprint':self.fingerprint,'data_type':'raw_only_0','sample_minutes':[n for n in range(1,61) if 60%n==0],
            'numeric_flag':'isNull=1 is numeric presence in the bundled SDK, not a null marker',
            'business_quality':'unknown','unit_basis':'grid_industry_default',
            'time_axis':'time from source create_time; collectTime preserved separately',
            'query_interval':'[start,end)','maximum_objects':10,'maximum_points_per_source_shard':1000,
            'background_workers':2,'organization_model':'not_authorized',
            'workflow':WORKFLOW,'object_models':OBJECT_MODELS,
            'data_source_rule':SELF_DESCRIPTION['runtime_rules']['identity'],'next_actions':[]}
        result['metric_defaults_version'] = self.metric_defaults_version
        if isinstance(metric_id, str) and not metric_id.strip():
            metric_id = None
        if isinstance(business_metric, str) and not business_metric.strip():
            business_metric = None
        if (metric_id is not None or business_metric is not None) and (metric_ids is not None or business_metrics is not None):
            raise ValueError('Choose single metric or batch metrics, not both')
        if metric_ids is not None and business_metrics is not None:
            raise ValueError('Provide metric_ids or business_metrics, not both')
        if metric_ids is not None or business_metrics is not None:
            if method not in ROUTES:
                raise ValueError('Batch binding lookup requires a supported method')
            if not isinstance(object_ids,list) or not 1<=len(object_ids)<=10 or len(set(object_ids))!=len(object_ids):
                raise ValueError('Select 1–10 unique source objects')
            object_ids=[source_id(v) for v in object_ids]
            self._assert_object_ids_match_method(method,object_ids)
            if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:
                raise ValueError('Sampling must divide 60 minutes')
            if (start_time is None)!=(end_time is None):raise ValueError('Provide both original endpoints')
            if start_time is not None:
                start,end=aware(start_time),aware(end_time)
                if start>=end or any(t.second or t.microsecond for t in (start,end)):
                    raise ValueError('Minute-aligned increasing window required')
            if lookup_source and start_time is None:
                raise ValueError('Source key lookup requires the original time window')
            requested_items=[]
            if business_metrics is not None:
                if not isinstance(business_metrics,list) or not 1<=len(business_metrics)<=8 or len(set(business_metrics))!=len(business_metrics):
                    raise ValueError('Select 1–8 unique business metrics')
                for bm in business_metrics:
                    candidates=self.resolve_default_metric(method,bm)
                    requested_items.append({'business_metric':bm,'candidates':candidates,'metric_id':candidates[0]['metric_id'] if candidates else None})
            else:
                if not isinstance(metric_ids,list) or not 1<=len(metric_ids)<=8 or len(set(metric_ids))!=len(metric_ids):
                    raise ValueError('Select 1–8 unique source metrics')
                for mid in metric_ids:
                    requested_items.append({'business_metric':None,'candidates':None,'metric_id':source_id(mid)})
            resolved_ids=list(dict.fromkeys(item['metric_id'] for item in requested_items if item['metric_id'] is not None))
            batch_source={};batch_source_error=None
            if lookup_source and resolved_ids:
                from .bindings import source_record_candidates_batch
                try:
                    batch_source=source_record_candidates_batch(self,method,object_ids,resolved_ids,start_time,end_time)
                except BridgeError as error:
                    batch_source_error=error
            built_by_metric={}
            for mid in resolved_ids:
                built_by_metric[mid]=self._build_metric_discovery(
                    method,object_ids,mid,start_time,end_time,sample_minutes,lookup_source,
                    source_candidates=batch_source.get(mid),source_error=batch_source_error,
                )
            batch_results=[];top_actions=[];top_gaps=[]
            summary={'total':len(requested_items),'ready_for_prepare':0,'ambiguous':0,'not_declared':0,'not_observed':0,'unconfigured':0}
            for item in requested_items:
                mid=item['metric_id']
                if mid is None:
                    unconf_gap={'reason':'metric_default_unconfigured','message':f"业务指标 {item['business_metric']} 未在当前 metric_defaults 中配置默认国调编码；请改用 search_national_directory 查询。", 'scope':{'business_metric':item['business_metric'],'object_ids':object_ids}}
                    entry={'business_metric':item['business_metric'],'metric_default_status':'unconfigured','metric_default_candidates':[],'binding_status':'unconfigured','gaps':[unconf_gap],'next_actions':[]}
                    batch_results.append(entry);top_gaps.append(unconf_gap);summary['unconfigured']+=1
                    continue
                built=built_by_metric[mid]
                entry={'metric_id':mid,**built}
                if item['business_metric'] is not None:
                    entry['business_metric']=item['business_metric']
                    entry['metric_default_status']='configured'
                    entry['metric_default']=dict(item['candidates'][0])
                    entry['metric_default_candidates']=[dict(c) for c in item['candidates']]
                batch_results.append(entry)
                top_actions.extend(entry['next_actions'])
                top_gaps.extend(entry['gaps'])
                if entry.get('metric_declaration_status')=='not_declared_for_object_type':
                    summary['not_declared']+=1
                elif entry['binding_status'] in {'unique_observed','unique_source_candidate'}:
                    summary['ready_for_prepare']+=1
                elif entry['binding_status']=='ambiguous':
                    summary['ambiguous']+=1
                elif entry['binding_status']=='not_observed':
                    summary['not_observed']+=1
            result['batch_results']=batch_results
            result['batch_summary']=summary
            result['next_actions']=top_actions
            result['gaps']=top_gaps
            return result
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
        self._assert_object_ids_match_method(method,object_ids)
        if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:raise ValueError('Sampling must divide 60 minutes')
        if (start_time is None)!=(end_time is None):raise ValueError('Provide both original endpoints')
        if start_time is not None:
            start,end=aware(start_time),aware(end_time)
            if start>=end or any(t.second or t.microsecond for t in (start,end)):raise ValueError('Minute-aligned increasing window required')
        result.update(self._build_metric_discovery(method,object_ids,metric_id,start_time,end_time,sample_minutes,lookup_source))
        return result

    def prepare(self,method,object_ids,metric_id,data_source_id,start_time,end_time,sample_minutes=1,max_source_calls=10000):
        if method not in ROUTES:raise ValueError('Unsupported raw measurement route')
        if type(sample_minutes)is not int or sample_minutes<1 or sample_minutes>60 or 60%sample_minutes:raise ValueError('Sampling must divide 60 minutes')
        positive(max_source_calls,'max_source_calls')
        if max_source_calls>10000:raise ValueError('At most 10000 source calls per task')
        if not isinstance(object_ids,list) or not 1<=len(object_ids)<=10 or len(set(object_ids))!=len(object_ids):raise ValueError('Select 1–10 unique source objects')
        object_ids=[source_id(v) for v in object_ids];source_id(metric_id);source_id(data_source_id)
        self._assert_object_ids_match_method(method,object_ids)
        if data_source_id in {'national-sg','epri-national-dispatch-bus',self.fingerprint}:raise BridgeError('data_source_is_provider_label')
        start,end=aware(start_time),aware(end_time)
        if any(t.second or t.microsecond for t in (start,end)):raise ValueError('Raw minute queries require minute-aligned endpoints')
        if start>=end:raise ValueError('Start must precede end')
        revision = self.binding_atlas.catalog_revision(method, object_ids, metric_id)
        # Keep the original declaration even when OBJ_ID resolves a table mismatch.
        definition=self._lookup_metric_definition(method,metric_id)
        if definition['reported_count']==0:raise BridgeError('metric_not_declared_for_object_type')
        from .unit_conventions import resolve_metric_unit, unit_convention_note
        unit_info = resolve_metric_unit(definition['rows'], metric_id=metric_id)
        unit_conv = unit_convention_note(unit_info)
        query={'method':method,'object_ids':object_ids,'metric_id':metric_id,'data_source_id':data_source_id,
               'sample_minutes':sample_minutes,'temporal_semantics':temporal_semantics(sample_minutes),
               'unit':unit_info['unit'],'declared_unit':unit_info['declared'],'unit_convention':unit_conv,
               'metric_definitions':definition['rows'],
               'metric_definition_count':definition['reported_count'],'metric_definitions_complete':definition['next_page'] is None,
               'unit_basis':unit_info['basis'],'business_quality':'unknown'}
        if revision:
            query['binding_revision'] = revision
        query.update({k: definition[k] for k in ('match_basis', 'catalog_table_mismatch') if k in definition})
        if definition.get('configured'):
            query['metric_defaults_version'] = self.metric_defaults_version
        window=min(6*3600,(1000//len(object_ids))*sample_minutes*60)
        plan=plan_query(self.fingerprint,start_time,end_time,window,'Asia/Shanghai',query)
        job=self.engine.create(plan,max_source_calls=max_source_calls)
        return {'task':task_status(job,'measurement_query','queued',completed=0,total=len(plan.shards),unit='shards'),
                'job_id':job,'state':'queued','source_shards':len(plan.shards),'source_fingerprint':self.fingerprint,
                'object_ids':object_ids,'metric_id':metric_id,'data_source_id':data_source_id,'temporal_semantics':temporal_semantics(sample_minutes),
                **{k: definition[k] for k in ('match_basis', 'catalog_table_mismatch') if k in definition},
                'unit':unit_info['unit'],'unit_basis':unit_info['basis'],'unit_convention':unit_conv,'metric_definitions':definition['rows'],
                'business_quality':'unknown','start_time':start_time,'end_time_exclusive':end_time,
                'metric_defaults_version':query.get('metric_defaults_version'),
                'next_action':'fetch_national_measurements'}

    def _bound_plan(self, row):
        plan = self.engine.restored_plan(row)
        if plan.source_fingerprint != self.fingerprint:
            raise ValueError('Measurement task belongs to another source')
        return plan

    def _plan(self,job_id):
        with self.engine._db() as db:
            plan = self._bound_plan(self.engine._job(db, job_id))
        return plan,json.loads(plan.query_json)

    def delivery_progress(self, job_id):
        """Read only the committed state and final row count for the delivery loop."""
        with self.engine._db() as db:
            row = self.engine._job(db, job_id)
            self._bound_plan(row)
            progress = {'state': row['state']}
            if row['state'] == 'succeeded':
                progress['point_count'] = db.execute(
                    'SELECT count(*) FROM points WHERE job=?', (job_id,)
                ).fetchone()[0]
            return progress

    @staticmethod
    def source_request(query,shard):
        start,end=aware(shard.start),aware(shard.end)
        params={'ids':[{'sgDevId':obj} for obj in query['object_ids']], 'measType':query['metric_id'],
                'dataSourceId':query['data_source_id'],'startTime':int(start.timestamp()*1000),
                'endTime':int(end.timestamp()*1000),'dataType':0,'interval':1,'timeSpace':query['sample_minutes']}
        return {'service':'dcloud.bigdata.measure.'+ROUTES[query['method']][0], 'method':query['method'],'params':params}

    def _binding_changed(self, query):
        revision = self.binding_atlas.catalog_revision(query['method'], query['object_ids'], query['metric_id'])
        return revision > query.get('binding_revision', 0)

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
        normalized=normalize_measurements(packet,query['object_ids'],shard.start,shard.end,query['sample_minutes'],query['metric_id'],query['data_source_id'],unit=query.get('declared_unit'))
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

    def _hourly_summary(self, job_id, sample_minutes, *, unit='MW', unit_basis='grid_industry_default'):
        expected = 60 // sample_minutes
        buckets = {}
        with self.engine._db() as db:
            rows = db.execute('SELECT series,time,value,quality FROM points WHERE job=? ORDER BY seq', (job_id,)).fetchall()
        for row in rows:
            stamp = aware(row['time']).astimezone(CHINA)
            hour_start = stamp.replace(minute=0, second=0, microsecond=0).isoformat()
            key = (row['series'], hour_start)
            bucket = buckets.get(key)
            if bucket is None:
                bucket = {
                    'hour_start': hour_start,
                    'hour_end_exclusive': (aware(hour_start) + timedelta(hours=1)).isoformat(),
                    'observed_count': 0,
                    'valid_count': 0,
                    'valid_sum': Decimal(0),
                    'min_val': None,
                    'min_time': None,
                    'max_val': None,
                    'max_time': None,
                }
                buckets[key] = bucket
            bucket['observed_count'] += 1
            if row['quality'] == 'valid' and row['value'] is not None:
                try:
                    val = Decimal(str(row['value']))
                except (InvalidOperation, ValueError):
                    val = Decimal('NaN')
                if val.is_finite():
                    bucket['valid_count'] += 1
                    bucket['valid_sum'] += val
                    raw_str = str(row['value'])
                    if bucket['min_val'] is None or val < bucket['min_val'][0]:
                        bucket['min_val'] = (val, raw_str)
                        bucket['min_time'] = row['time']
                    if bucket['max_val'] is None or val > bucket['max_val'][0]:
                        bucket['max_val'] = (val, raw_str)
                        bucket['max_time'] = row['time']
        by_series = {}
        with localcontext() as ctx:
            ctx.prec = 50
            for (series, _), bucket in buckets.items():
                valid_cnt = bucket['valid_count']
                mean = str(bucket['valid_sum'] / valid_cnt) if valid_cnt else None
                by_series.setdefault(series, []).append({
                    'hour_start': bucket['hour_start'],
                    'hour_end_exclusive': bucket['hour_end_exclusive'],
                    'observed_count': bucket['observed_count'],
                    'valid_count': valid_cnt,
                    'expected_count': expected,
                    'sample_coverage_complete': valid_cnt == expected and bucket['observed_count'] == expected,
                    'mean': mean,
                    'min': bucket['min_val'][1] if bucket['min_val'] is not None else None,
                    'min_time': bucket['min_time'],
                    'max': bucket['max_val'][1] if bucket['max_val'] is not None else None,
                    'max_time': bucket['max_time'],
                })
        out = [{'series': series, 'hours': sorted(hours, key=lambda h: h['hour_start'])} for series, hours in sorted(by_series.items())]
        return out, f'arithmetic_stats_of_valid_samples_per_china_hour; empty_hours_omitted; unit={unit} ({unit_basis})'

    def status(self,job_id,*,include_hourly_summary=False):
        from .unit_conventions import resolve_metric_unit, unit_convention_note
        plan,query=self._plan(job_id);r=self.engine.summary(job_id)
        resolved = resolve_metric_unit(query.get('metric_definitions'), metric_id=query.get('metric_id'), declared_unit=query.get('declared_unit'))
        unit = query.get('unit') or resolved['unit']
        unit_conv = query.get('unit_convention') or unit_convention_note(resolved)
        unit_basis = unit_conv.get('basis') or query.get('unit_basis') or resolved['basis']
        r['task']=task_status(job_id,'measurement_query',r['state'],completed=r['completed_shards'],
                              total=r['total_shards'],unit='shards',recovery='explicit_retry' if r['state']=='failed' else None)
        thread=self.workers.get(job_id)
        r.update({'query':query,'temporal_semantics':temporal_semantics(query['sample_minutes']),'start_time':plan.shards[0].start,'end_time_exclusive':plan.shards[-1].end,
                  'business_quality':'unknown','unit':unit,'unit_basis':unit_basis,'unit_convention':unit_conv,
                  'aggregate_scope':'numeric_present_raw_samples; not energy or engineering-quality certification',
                  'time_axis':'source_time_not_collectTime','background_running':bool(thread and thread.is_alive())})
        step=query['sample_minutes']*60
        start,end=aware(plan.shards[0].start),aware(plan.shards[-1].end)
        first=((int(start.timestamp())+step-1)//step)*step
        r['expected_point_count']=len(range(first,int(end.timestamp()),step))*len(query['object_ids'])
        r['execution_complete']=r['state']=='succeeded'
        if (include_hourly_summary and r['state']=='succeeded' and 0<r.get('point_count',0)<=20000
                and 1<=query['sample_minutes']<60 and (end-start)<=timedelta(hours=72)):
            r['hourly_summary'],r['hourly_summary_scope']=self._hourly_summary(job_id,query['sample_minutes'],unit=unit,unit_basis=unit_basis)
        from .bus_observation import empty,present
        r['service_bus_calls']=self.call_history(job_id,r['source_calls']) if self.call_history else present(empty(),r['source_calls'],'job_business_fetch')
        r['data_status']='empty_unverified' if r['execution_complete'] and r['point_count']==0 else 'verified_numeric_grid' if r['data_coverage']=='verified' else 'partial_or_unverified' if r['point_count'] else 'not_available_yet'
        r['gaps']=[]
        if r['data_status']=='empty_unverified':
            r['gaps']=[{'reason':'empty_measurement_result','message':'该准确参数下源返回0点，采样覆盖未知；不证明该时段所有数据源无数。核对有证据的数据源绑定，不改日期/采样，不自动回退历史宽表。','scope':{'job_id':job_id,'expected_point_count':r['expected_point_count'],'data_source_id':query['data_source_id']}}]
        elif r['point_count'] and r['data_coverage']!='verified':
            r['gaps']=[{'reason':'measurement_coverage_unverified','message':'已有记录不证明完整采样覆盖；只报告实际已取得范围。','scope':{'job_id':job_id}}]
        return r

    def _record_atlas_job(self, job_id, query, result, *, evidence_origin='measurement_job'):
        if result['state'] != 'succeeded' or self._binding_changed(query):
            return 0
        # Points carry source object identity in the series, including multi-object jobs.
        with self.engine._db() as db:
            stamp = db.execute("SELECT max(updated) FROM attempts WHERE job=? AND state='committed'", (job_id,)).fetchone()[0]
            counts = {row['object_id']: (row['total'], row['valid']) for row in db.execute(
                "SELECT json_extract(series,'$.object_id') AS object_id, count(*) AS total, "
                "sum(CASE WHEN quality='valid' THEN 1 ELSE 0 END) AS valid FROM points WHERE job=? GROUP BY object_id", (job_id,))}
        # Rebuilding the index must not give undated or future evidence a new timestamp.
        from .binding_atlas import verification_age
        if verification_age(stamp, time.time()) is None:
            return 0
        recorded = 0
        expected = result['expected_point_count'] // len(query['object_ids'])
        for object_id in query['object_ids']:
            total, valid = counts.get(object_id, (0, 0))
            if total and not valid:
                continue  # Invalid-only samples establish neither non-empty numeric data nor emptiness.
            recorded += self.binding_atlas.record_job_once(job_id, self.fingerprint, query['method'],
                object_id, query['metric_id'], query['data_source_id'],
                status='verified_non_empty' if valid else 'verified_empty',
                point_count=valid, expected_count=expected,
                window_start=result['start_time'], window_end=result['end_time_exclusive'],
                verified_at=datetime.fromtimestamp(stamp, timezone.utc).isoformat(),
                evidence_origin=evidence_origin)
        return recorded

    def fetch(self,job_id,max_calls=10,retry_failed=False,background=False,*,slot_seconds=30,include_hourly_summary=False):
        return self._fetch(job_id, max_calls, retry_failed, background, slot_seconds,
                           include_hourly_summary, delivery=False)

    def fetch_delivery_page(self, job_id):
        """One budgeted page. Avoid rebuilding the external status for each partial step."""
        return self._fetch(job_id, max_calls=1, retry_failed=False, background=False, slot_seconds=30,
                           include_hourly_summary=False, delivery=True)

    def _fetch(self, job_id, max_calls, retry_failed, background, slot_seconds, include_hourly_summary, *, delivery):
        plan,query=self._plan(job_id);positive(max_calls,'max_calls')
        if max_calls>50:raise ValueError('At most 50 calls per advance step')
        if self._binding_changed(query) and self.engine.summary(job_id)['state'] not in {
                'succeeded', 'cancelled', 'budget_exhausted'}:
            raise BridgeError('measurement_catalog_changed')
        def advance(retry):
            return self.engine.advance(job_id,lambda shard,cursor,timeout:self._fetch_page(query,job_id,shard,timeout),
                source_fingerprint=self.fingerprint,max_calls=max_calls,max_elapsed_seconds=slot_seconds,retry_failed=retry,
                state_only=True)
        if not background:
            committed = advance(retry_failed)
            if delivery and committed['state'] != 'succeeded':
                return {'state': committed['state']}
            result=self.status(job_id,include_hourly_summary=include_hourly_summary)
            self._record_atlas_job(job_id, query, result)
            return result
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
                        if r['state']!='paused':
                            self._record_atlas_job(job_id, query, self.status(job_id))
                            break
                finally:
                    SOURCE_CALLS.reset(counter_token)
                    with self.lock:self.workers.pop(job_id,None)
            thread=threading.Thread(target=lambda:context.run(worker),name='national-measurements-'+job_id[:8],daemon=True)
            self.workers[job_id]=thread;thread.start()
        return self.status(job_id)

    def _probe_source_windows(self, method, object_id, metric_id, ds, bounds, sample_minutes, *, points_limit=0):
        observations = []
        for window in bounds:
            try:
                job = self.prepare(method, [object_id], metric_id, ds,
                    **window, sample_minutes=sample_minutes, max_source_calls=2)
                fetched = self.fetch(job["job_id"], max_calls=2)
                if points_limit > 0:
                    page = self.read(job["job_id"], limit=points_limit)
                else:
                    page = {
                        'job_id': job["job_id"],
                        'points': [],
                        'points_omitted': True,
                        'next_cursor': None,
                        **{k: fetched[k] for k in ('task', 'unit', 'unit_basis', 'unit_convention', 'business_quality', 'time_axis',
                            'temporal_semantics', 'data_status', 'data_coverage', 'expected_point_count',
                            'point_count', 'execution_complete', 'gaps', 'service_bus_calls') if k in fetched},
                    }
                observations.append({**window, "result": page, "state": fetched["state"],
                                     "aggregates": fetched.get("aggregates", []),
                                     "aggregate_scope": fetched["aggregate_scope"]})
            except BridgeError as error:
                observations.append({**window, "state": "failed", "reason": error.reason})
        return observations

    def sample_windows(self, method, object_id, metric_id, data_source_id=None, windows=None, sample_minutes=1, data_source_ids=None, points_limit=0):
        if windows is None:
            raise ValueError("Windows are required")
        if type(points_limit) is not int or not 0 <= points_limit <= 60:
            raise ValueError("points_limit must be an integer between 0 and 60")
        if (data_source_id is None) == (data_source_ids is None):
            raise ValueError("Provide either data_source_id or data_source_ids")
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
        if data_source_ids is not None:
            if not isinstance(data_source_ids, list) or not 1 <= len(data_source_ids) <= 3 or len(set(data_source_ids)) != len(data_source_ids):
                raise ValueError("Select 1–3 unique data sources")
            if len(data_source_ids) * len(bounds) > 6:
                raise ValueError("At most 6 source-window probes per call")
            by_source = []
            any_incomplete = False
            for ds in data_source_ids:
                observations = self._probe_source_windows(method, object_id, metric_id, ds, bounds, sample_minutes, points_limit=points_limit)
                total_points = sum(int(item.get("result", {}).get("point_count") or 0) for item in observations)
                incomplete = any(item["state"] != "succeeded" for item in observations)
                if incomplete:
                    any_incomplete = True
                by_source.append({
                    "data_source_id": ds,
                    "state": "partial" if incomplete else "succeeded",
                    "total_points": total_points,
                    "non_empty": total_points > 0,
                    "windows": observations,
                    "aggregates": [item.get("aggregates", []) for item in observations],
                })
            return {
                "by_data_source": by_source,
                "scope": "explicit_windows_only",
                "gaps": [{"reason": "sample_window_incomplete", "message": "部分候选数据源或短窗未完成"}] if any_incomplete else [],
            }
        observations = self._probe_source_windows(method, object_id, metric_id, data_source_id, bounds, sample_minutes, points_limit=points_limit)
        return {"windows": observations, "scope": "explicit_windows_only",
                "gaps": [{"reason": "sample_window_incomplete", "message": "部分短窗未完成"}]
                        if any(item["state"] != "succeeded" for item in observations) else []}

    def read(self,job_id,cursor=None,limit=100):
        status=self.status(job_id);r=self.engine.read(job_id,cursor=cursor,limit=limit)
        for pt in r.get('points', []):
            if pt.get('unit') in (None, '', 'unknown'):
                pt['unit'] = status['unit']
        r.update({k:status[k] for k in ('task','unit','unit_basis','unit_convention','business_quality','time_axis','temporal_semantics','data_status','data_coverage','expected_point_count','point_count','execution_complete','gaps','service_bus_calls')})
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
        from .unit_conventions import resolve_metric_unit, unit_convention_note
        resolved = resolve_metric_unit(query.get('metric_definitions'), metric_id=query.get('metric_id'), declared_unit=query.get('declared_unit'))
        result=summarize_hour([dict(row) for row in rows],start.isoformat(),query['sample_minutes'])
        unit = query.get('unit') or resolved['unit']
        unit_conv = query.get('unit_convention') or unit_convention_note(resolved)
        result.update(series=series,unit=unit,unit_basis=unit_conv['basis'],unit_convention=unit_conv,
                      window_complete=lower<=start and end<=upper)
        result['sample_coverage_complete']=result['sample_coverage_complete'] and result['window_complete']
        return result

    def analyze_series(self, inputs, expressions, alignment='inner', start_time=None, end_time=None, include_hourly_summary=False, top_n_extremes=1):
        from .series_alignment import MAX_POINTS_PER_SERIES, analyze_aligned_series, validate_alignment_request
        spec = validate_alignment_request(
            inputs, expressions,
            alignment=alignment, start_time=start_time, end_time=end_time,
            include_hourly_summary=include_hourly_summary, top_n_extremes=top_n_extremes,
        )
        start_bound = aware(spec['start_utc']) if spec['start_utc'] is not None else None
        end_bound = aware(spec['end_utc']) if spec['end_utc'] is not None else None
        loaded = []
        with self.engine._db() as db:
            for item in spec['inputs']:
                job_id = item['job_id']
                plan, query = self._plan(job_id)
                job_row = self.engine._job(db, job_id)
                if job_row['state'] != 'succeeded':
                    raise ValueError('Complete the source task before aggregation')
                object_id = item['object_id']
                if object_id is None:
                    if len(query['object_ids']) != 1:
                        raise ValueError('object_id is required for multi-object measurement jobs')
                    object_id = query['object_ids'][0]
                elif object_id not in query['object_ids']:
                    raise ValueError('Object does not belong to source task')
                series = json.dumps({
                    'object_id': object_id,
                    'metric_id': query['metric_id'],
                    'data_source_id': query['data_source_id'],
                }, sort_keys=True, separators=(',', ':'))
                raw_rows = db.execute(
                    'SELECT time,value,quality FROM points WHERE job=? AND series=? ORDER BY seq LIMIT 600000',
                    (job_id, series),
                ).fetchall()
                filtered = []
                for row in raw_rows:
                    stamp = aware(row['time']).astimezone(timezone.utc)
                    if start_bound is not None and stamp < start_bound:
                        continue
                    if end_bound is not None and stamp >= end_bound:
                        continue
                    filtered.append({'time': row['time'], 'value': row['value'], 'quality': row['quality']})
                    if len(filtered) > MAX_POINTS_PER_SERIES:
                        raise ValueError('Input series exceeds aligned analysis bound (100000 points); narrow start_time/end_time')
                summary = self.engine.summary(job_id)
                from .unit_conventions import resolve_metric_unit, unit_convention_note
                resolved = resolve_metric_unit(query.get('metric_definitions'), metric_id=query.get('metric_id'), declared_unit=query.get('declared_unit'))
                loaded.append({
                    'alias': item['alias'],
                    'job_id': job_id,
                    'method': query['method'],
                    'object_id': object_id,
                    'metric_id': query['metric_id'],
                    'data_source_id': query['data_source_id'],
                    'sample_minutes': query['sample_minutes'],
                    'unit': query.get('unit') or resolved['unit'],
                    'unit_basis': query.get('unit_basis') or resolved['basis'],
                    'unit_convention': query.get('unit_convention') or unit_convention_note(resolved),
                    'data_coverage': summary.get('data_coverage'),
                    'rows': filtered,
                })
        return analyze_aligned_series(
            loaded,
            spec['expressions'],
            alignment=spec['alignment'],
            start_utc=spec['start_utc'],
            end_utc=spec['end_utc'],
            include_hourly_summary=spec['include_hourly_summary'],
            top_n_extremes=spec['top_n_extremes'],
        )

    def cancel(self,job_id):
        self._plan(job_id);self.engine.cancel(job_id);return self.status(job_id)
