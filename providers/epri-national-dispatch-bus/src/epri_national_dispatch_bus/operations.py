"""Provider operations and durable, bounded record jobs. No host business assumptions."""
from contextlib import contextmanager
import contextvars
from datetime import datetime, timedelta, timezone
import base64
import fcntl
import hashlib
import json
from pathlib import Path
import re
import sqlite3
import time
import threading
import uuid

from . import PROVIDER_ID, DISPLAY_NAME
from .source import HTTPBridge, ModelReader, query_sql, IDENTIFIER, BridgeError
from .planning import positive
from .measurements import OBJ_ID_EXPECTED_TABLE, ROUTES
from data_gateway.task_contract import task_status
from data_gateway.evidence_scope import reconciliation_scope
from .paging_policy import validate_time_filters, page_profile, replan_required, cost_gaps
from .record_execution import execution_policy, recover_interrupted, read_page, row_identity_strategy, QueryPlanError, identity_gaps

SOURCE_CALLS = contextvars.ContextVar('national_source_calls', default=None)

DOMAINS = {'container':'dcloud.model.common.ConModel', 'generation':'dcloud.model.dev.GenerateDevModel',
           'transformation':'dcloud.model.dev.TransformDevModel','transmission':'dcloud.model.dev.TransmitDevModel',
           'dc':'dcloud.model.dev.DcDevModel','distribution':'dcloud.model.dev.DistributeDevModel'}
DIRECTORIES = {
 'tables':('SG_META_TABLE',['TABLE_NAME_ENG','TABLE_NAME_CHN','OBJECT_CODE'],'TABLE_NAME_CHN','TABLE_NAME_ENG'),
 'types':('SG_META_OBJECT',['CODE','NAME_ENG','NAME_CHN','CATEGORY'],'NAME_CHN','CODE'),
 'fields':('SG_META_PROPERTY',['TABLE_NAME_ENG','PROPERTY_NAME_ENG','PROPERTY_NAME_CHN','DATA_TYPE'],'PROPERTY_NAME_CHN','PROPERTY_NAME_ENG'),
 'metrics':('SG_SYS_MEAS_B',['MEAS_ID','TABLE_NAME_ENG','OBJ_ID','GEN_TYPE','OWNER','NAME_CHN','DESCR','MEAS_TYPE'],'NAME_CHN','MEAS_ID')}

def ident(value):
    if not isinstance(value,str) or not IDENTIFIER.fullmatch(value):raise ValueError('Invalid source identifier')
    return value

def literal(value):
    if isinstance(value,bool) or not isinstance(value,(str,int,float)) or len(str(value))>256 or any(ord(c)<32 for c in str(value)):
        raise ValueError('Invalid bounded condition value')
    if isinstance(value,(int,float)):
        import math
        if not math.isfinite(value):raise ValueError('Condition number must be finite')
        return str(value)
    return "'"+value.replace("'","''")+"'"

class NationalBus:
    def __init__(self,config,call=None):
        self.config=dict(config)
        self.source_access_allowed=lambda:True
        self._measurement_lock=threading.Lock();self._measurement_service=None
        self._delivery_lock=threading.Lock();self._delivery_service=None
        self._record_workers_lock=threading.Lock();self._record_workers={}
        self.fingerprint=config.get('source_fingerprint') or hashlib.sha256(config.get('url','not-configured').encode()).hexdigest()
        raw_call=call or HTTPBridge(config).call
        def counted_call(request,timeout):
            if not self.source_access_allowed():
                raise BridgeError('provider_source_access_disabled')
            from data_gateway.execution_budget import remaining_timeout
            timeout = remaining_timeout(timeout)
            from .bus_observation import begin,finish,update_job
            from data_gateway.diagnostics import span,current_trace
            counter=SOURCE_CALLS.get()
            if counter is not None:counter[0]+=1
            with span('source.read') as trace:
                trace.update(provider_id=PROVIDER_ID,source_access_attempted=True,source_outcome='unknown')
                correlation=current_trace();info=begin(request,timeout,correlation)
                if counter is not None and len(counter)>1:counter[1].append(info)
                kind='measurement' if request.get('service','').startswith('dcloud.bigdata.measure.') else 'records'
                update_job(self,kind,correlation.get('job_id'),info)
                started=time.monotonic()
                try:
                    response=raw_call(request,timeout)
                except BaseException as error:
                    finish(info,time.monotonic()-started,error=error)
                    raise
                else:
                    finish(info,time.monotonic()-started,response=response)
                    trace.update(source_response_received=True,source_outcome='response_received')
                    return response
                finally:
                    update_job(self,kind,correlation.get('job_id'),info,finished=True)
                    trace.update(source_call_id=info['call_id'],source_service=info['service'],source_method=info['method'],
                                 source_table=info['table'],query_class=info['query_class'],source_bus_code=info['bus_response_code'],
                                 source_business_result=info['bus_result'],returned_record_count=info['returned_records'])
        from .access_guard import protect
        self.call=protect(counted_call) if call is None else counted_call
        self.root=Path(config['state_path']);self.root.mkdir(parents=True,exist_ok=True,mode=0o700)
        self.path=self.root/'records.sqlite3'
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS jobs(id TEXT PRIMARY KEY,plan TEXT,state TEXT,page INTEGER,attempts INTEGER,expected INTEGER,error TEXT);
             CREATE TABLE IF NOT EXISTS records(seq INTEGER PRIMARY KEY AUTOINCREMENT,job TEXT,identity TEXT,payload TEXT,UNIQUE(job,identity));
             CREATE INDEX IF NOT EXISTS record_pages ON records(job,seq);
             CREATE TABLE IF NOT EXISTS bus_call_jobs(kind TEXT,job TEXT,payload TEXT,PRIMARY KEY(kind,job));''')
            db.execute('BEGIN IMMEDIATE')
            if 'elapsed_source_seconds' not in {r[1] for r in db.execute('PRAGMA table_info(jobs)')}:
                db.execute('ALTER TABLE jobs ADD COLUMN elapsed_source_seconds REAL NOT NULL DEFAULT 0')
        self.path.chmod(0o600)
        recover_interrupted(self)

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=10);db.row_factory=sqlite3.Row
        try:
            with db:yield db
        finally:db.close()

    def deliveries(self):
        with self._delivery_lock:
            if self._delivery_service is None:
                from .delivery_runs import DeliveryRuns
                self._delivery_service=DeliveryRuns(self.root,self.fingerprint,self.measurements())
            return self._delivery_service

    def measurements(self):
        with self._measurement_lock:
            if self._measurement_service is None:
                from .measurements import NationalMeasurements
                self._measurement_service=NationalMeasurements(self.call,self.root/'measurements',self.fingerprint,call_history=lambda job,total:self.bus_call_history('measurement',job,total),metric_defaults=self.config.get('metric_defaults'),directory_catalog=self.directory_catalog)
            return self._measurement_service

    def bus_call_history(self,kind,job,total):
        from .bus_observation import job_summary
        return job_summary(self,kind,job,total)

    def discover(self,business_goal=None,object_type='电网',object_name=None,start_time=None,end_time=None,business_scope=None,sample_minutes=1,business_goals=None,preferred_data_source_id=None,business_scopes=None,choice_page=1,choice_page_size=8,object_names=None,plant_name=None,relative_window=None):
        if not 1 <= choice_page <= 1000000 or not 1 <= choice_page_size <= 50:
            raise ValueError('Invalid choice page')
        from .guidance import SELF_DESCRIPTION
        from .business_map import business_map
        data={'provider_id':PROVIDER_ID,'name':DISPLAY_NAME,'source_fingerprint':self.fingerprint,
                'environment':'live_production','live_data_verified':False,
                'agent_guidance':SELF_DESCRIPTION,'business_map':business_map(),
                'organization_model':'not_authorized','measurement_quality_semantics':'numeric_presence_verified;business_quality_unknown',
                'directories':list(DIRECTORIES),'query_modes':['records','source_aggregate','raw_measurements'],
                'budgets':{'max_page_rows':200,'max_advance_pages':8,'advance_seconds':30},
                'rules':['使用源返回的编码和字段，不回退内网总线。',
                         '源报告数量和分页完成不证明事务快照或时序覆盖完整。',
                         '聚合遵循源字段口径；样本求和不等于电量。']}
        if relative_window is not None:
            if relative_window != '近一周' or not (business_goal or business_goals):
                raise ValueError('近一周需要指定量测业务目标')
            if start_time is not None or end_time is not None:
                raise ValueError('relative_window 与显式起止时刻互斥，请保留用户原始时间要求')
            today = datetime.fromtimestamp(time.time(), timezone(timedelta(hours=8))).replace(
                hour=0, minute=0, second=0, microsecond=0)
            start_time, end_time = (today - timedelta(days=7)).isoformat(), today.isoformat()
            data['resolved_window'] = dict(relative_window=relative_window, start_time=start_time,
                end_time=end_time, timezone='Asia/Shanghai', basis='北京时间最近七个完整自然日，含起点不含终点')
        if business_scopes is not None and (
            not business_goals or business_scope is not None or len(business_scopes)!=len(business_goals)
            or any(scope not in (None,'调度口径','全社会口径','含低压分布式口径','全口径优先','直调口径','并网口径') for scope in business_scopes)
        ):
            raise ValueError('Provide one business_scopes entry per business goal without business_scope')
        if business_goal is not None and business_goals is not None:
            raise ValueError('Provide business_goal or business_goals, not both')
        from . import daily_features
        if business_goal in daily_features.GOALS - daily_features.PUBLISHED_GOALS:
            data.update(business_resolution=dict(business_goal=business_goal, state='coverage_unverified',
                        next_actions=[], automatic_minute_fallback=False), next_actions=[], choice_points=[],
                        gaps=[dict(reason='daily_feature_coverage_unverified',message='该对象日特征覆盖尚未核实，未发起查询，不自动补查。')])
            return data
        if business_goal in daily_features.GOALS:
            if object_names is not None or plant_name or sample_minutes != 1:
                raise ValueError('日特征仅支持单个对象，不指定采样间隔')
            resolution=daily_features.discover(self,business_goal,object_type,object_name,start_time,end_time,business_scope,preferred_data_source_id)
            data.update(business_resolution=resolution,next_actions=resolution['next_actions'],choice_points=resolution.get('choice_points',[]))
            if resolution['missing_inputs']:
                data['gaps']=[dict(reason='business_query_needs_evidence',message='日特征需唯一对象、完整自然日、明确来源和口径。',scope=dict(missing_inputs=resolution['missing_inputs']))]
            return data
        if business_goals and any(g in daily_features.GOALS for g in business_goals):
            raise ValueError('日特征请逐个使用 business_goal，避免与原始量测混查')
        if business_goal in ('省间通道','省间断面','省间交直流通道'):
            if any(v is not None for v in (object_names,plant_name,object_name,business_scope,
                                            preferred_data_source_id,start_time,end_time)) or (object_type != '电网' and not (business_goal == '省间断面' and object_type == '断面')):
                raise ValueError('National topology discovery takes no object, metric scope or time window')
            if business_goal == '省间断面':
                from .section_atlas import discover
                result = discover(self.directory_catalog(), choice_page, choice_page_size)
                if result.get('section_summary'):
                    data.pop('business_map', None)
                    data.pop('agent_guidance', None)
                return {**result, **data}
            from .business_navigation import topology_overview
            return {**topology_overview(self, choice_page, choice_page_size), **data}
        if (object_type == '发电机' and object_name and object_name.endswith(('电厂','电站','电厂左岸','电厂右岸','电站左岸','电站右岸'))
                and not plant_name and object_names is None and business_goal and business_goals is None):
            plant_name, object_name = object_name, None
        if object_names is not None or plant_name is not None:
            if object_name is not None or business_goals is not None:
                raise ValueError('Object groups require business_goal and no object_name or business_goals')
            from .business_navigation import resolve_object_group
            group=resolve_object_group(self,business_goal,object_type,object_names,plant_name,
                start_time=start_time,end_time=end_time,sample_minutes=sample_minutes,business_scope=business_scope,
                preferred_data_source_id=preferred_data_source_id,choice_page=choice_page,choice_page_size=choice_page_size)
            if group.get('group_summary'):
                summary = group['group_summary']
                group['batch_summary'] = dict(state=group['object_group']['state'],
                    member_count=summary['total_members'], action_batches=summary['action_batches'],
                    requested_window=dict(start_time=start_time, end_time=end_time),
                    requested_window_verified=False, next_actions=group['next_actions'],
                    instruction='历史命中和来源选项数均不能证明本窗覆盖。执行全部就绪动作，按返回值逐台核验。')
                data.pop('business_map', None)
                data.pop('agent_guidance', None)
            return {**group,**data}
        if business_goal is not None:
            from .business_navigation import resolve_business_query
            resolution=resolve_business_query(self,business_goal,object_type,object_name,start_time,end_time,business_scope,sample_minutes,choice_page=choice_page,choice_page_size=choice_page_size,preferred_data_source_id=preferred_data_source_id)
            data['choice_points']=resolution.get('choice_points', [])
            if (object_type == '电厂' and object_name and resolution.get('object')
                    and not hasattr(self.directory_catalog(), 'atlas_records')):
                args = dict(object_type='发电机', plant_name=resolution['object']['name'],
                            business_goal='有功功率', sample_minutes=sample_minutes)
                if start_time and end_time:
                    args.update(start_time=start_time, end_time=end_time)
                data = {'generator_lookup': dict(tool='discover_national_bus', arguments=args,
                    applicable_when='仅逐台机组出力使用。保留原时间窗和左右岸，勿用厂级总量代替。'), **data}
            data['business_resolution']=resolution
            data['next_actions']=resolution['next_actions']
            if resolution['missing_inputs']:
                data['gaps']=[{'reason':'business_query_needs_evidence','message':'业务查询尚需明确目录、身份或口径证据，不能据此推断源无数据。','scope':{'state':resolution['state'],'missing_inputs':resolution['missing_inputs']}}]
        elif business_goals is not None:
            from .business_navigation import resolve_business_queries
            bundle=resolve_business_queries(self,business_goals,object_type,object_name,start_time,end_time,business_scope,sample_minutes,choice_page=choice_page,choice_page_size=choice_page_size,preferred_data_source_id=preferred_data_source_id,business_scopes=business_scopes)
            data['choice_points']=bundle.get('choice_points', [])
            data['business_resolutions']=bundle['resolutions']
            data['business_resolution_summary']=bundle['summary']
            data['next_actions']=bundle['next_actions']
            if bundle['missing_inputs']:
                data['gaps']=[{'reason':'business_query_needs_evidence','message':'部分或全部业务查询尚需明确目录、身份或口径证据，不能据此推断源无数据。','scope':{'states':bundle['states'],'missing_inputs':bundle['missing_inputs']}}]
        return data

    def directory_catalog(self):
        with self._measurement_lock:
            if not hasattr(self,'_directory_catalog'):
                from .directory_catalog import DirectoryCatalog
                self._directory_catalog=DirectoryCatalog(self)
            return self._directory_catalog

    def manage_data(self,operation,arguments,source_access_allowed=lambda:True):
        if not isinstance(arguments,dict):raise ValueError('Catalog arguments must be an object')
        return self.directory_catalog().manage(operation,arguments,source_access_allowed)

    def background_tick(self,can_access=lambda:True):
        return self.directory_catalog().advance(can_access)

    def query_model_records(self,domain,table,columns,filters=None,page_index=1,page_size=20,access_mode='auto'):
        if access_mode not in {'auto','source','cache'}:raise ValueError('Unknown catalog access mode')
        if domain is None:
            from .directory_projection import MODEL_DOMAINS
            domain = MODEL_DOMAINS.get(table)
            if domain is None:
                raise QueryPlanError('model_domain_required', allowed_domains=[])
        if isinstance(filters, list):
            conditions = {}
            for item in filters:
                if (set(item) != {'field','op','value'} or item['op'] != 'eq'
                        or not isinstance(item['field'], str) or not isinstance(item['value'], str)
                        or item['field'] in conditions):
                    raise QueryPlanError('unsupported_model_filter', expected_filter_format='unique string equality conditions')
                conditions[item['field']] = item['value']
            filters = conditions
        from .business_map import model_relations, verify_model_targets
        page=self.directory_catalog().model(domain,table,columns,filters,page_index,page_size,refresh=access_mode=='source',allow_source=access_mode!='cache')
        linked = model_relations(table, page)
        if table in ('SG_CON_SECTION_B','SG_CON_CONNECTIONLINE_B','SG_DEV_ACLINE_B','SG_CON_HVDCSYS_B'):
            linked = {'section_lookup': dict(tool='discover_national_bus',
                arguments=dict(business_goal='省间断面',choice_page_size=50),
                applicable_when='断面按成员关系核验。联络线不是断面，不可直接报作断面清单。'),
                'province_lookup': dict(tool='discover_national_bus',
                arguments=dict(business_goal='省间通道',choice_page_size=50),
                applicable_when='跨省汇总先读 topology.province_summary，勿逐页遍历明细。断面成员、经营区边界仍需核实。'), **linked}
        if access_mode == 'source':
            linked = verify_model_targets(self.call, linked)
            if linked.get('relation_gaps'):
                linked['gaps'] = [*linked.get('gaps', []), dict(reason='model_relation_unconfirmed',
                    message='部分对象引用无法核实，见 relation_gaps。保留原记录，不据此推断关系或聚合。')]
        if table == 'SG_CON_CONVERTER_B':
            from .topology import converter_stations
            linked = converter_stations(self.directory_catalog(), linked)
        return linked

    def _live_model(self,domain,table,columns,filters=None,page_index=1,page_size=20,metadata_batch=False):
        return ModelReader(self.call).query(DOMAINS[domain],table,columns,filters=filters,page_index=page_index,page_size=page_size,max_page_rows=1000 if metadata_batch else 200)

    def search_directory(self,kind,query='',table=None,page_index=1,limit=20,object_code=None,access_mode='auto',queries=None):
        if access_mode not in {'auto','source','cache'}:
            raise ValueError('Unknown catalog access mode')
        catalog = self.directory_catalog()

        def search(word):
            return catalog.directory(kind,word,table,page_index,limit,object_code,
                                     refresh=access_mode=='source',allow_source=access_mode!='cache')

        if queries is None:
            data = search(query)
        else:
            if not 1 <= len(queries) <= 8 or any(not word.strip() or len(word) > 128 for word in queries):
                raise ValueError('Expected 1–8 nonempty directory keywords')
            matches, hits = {}, []
            for word in dict.fromkeys(queries):
                page = search(word)
                if len(page['rows']) != len(page['codes']):
                    raise ValueError('Directory rows and codes have inconsistent lengths')
                hits.append({'query': word, 'returned': len(page['rows']),
                             'reported_count': page.get('reported_count'), 'next_page': page.get('next_page'),
                             'rows': page['rows'], 'codes': page['codes']})
                for row, codes in zip(page['rows'], page['codes']):
                    matches.setdefault(json.dumps([row,codes],sort_keys=True), (row, codes))
            selected = list(matches.values())
            data = {'rows': [row for row, _ in selected], 'codes': [codes for _, codes in selected],
                    'query_hits': hits, 'truncated': any(hit['next_page'] is not None for hit in hits), 'next_page': None}
        if kind == 'metrics':
            from .data_atlas import extract_metric_facets, object_tables
            from .directory_projection import CODE_TO_SLUG
            from .unit_conventions import resolve_metric_unit, unit_convention_note
            owners = object_tables(catalog)
            methods = {table_name: method for method, (_, table_name) in ROUTES.items()}
            def enrich(row, codes):
                raw_table = str(codes.get('TABLE_NAME_ENG') or row.get('TABLE_NAME_ENG') or '')
                raw_obj = str(codes.get('OBJ_ID') or row.get('OBJ_ID') or '')
                expected_table = owners.get(raw_obj)
                method = methods.get(expected_table if raw_obj else raw_table)
                unit_info = resolve_metric_unit(
                    row,
                    metric_id=codes.get('MEAS_ID') or row.get('MEAS_ID'),
                    meas_type=codes.get('MEAS_TYPE') or row.get('MEAS_TYPE'),
                )
                item = {
                    **row,
                    **extract_metric_facets(row, codes),
                    'measurement_method': method,
                    'unit': unit_info['unit'],
                    'unit_basis': unit_info['basis'],
                    'unit_convention': unit_convention_note(unit_info),
                }
                if table and table in (raw_table, expected_table):
                    if raw_obj and table != expected_table:
                        item.update(match_basis='registration_only', applicable_to_requested_table=False)
                    else:
                        item['match_basis'] = 'table_exact' if table == raw_table else 'object_type_match'
                if expected_table and raw_table != expected_table:
                    route = f"使用 {method}，实际覆盖须按窗口验证" if method else "无原生量测方法，不可借用关联对象的方法"
                    compat = [v for v in dict.fromkeys((raw_obj, CODE_TO_SLUG.get(raw_obj))) if v]
                    note = f"目录登记表 {raw_table} 与对象类型不一致，按 OBJ_ID={raw_obj} 归属 {expected_table}，{route}。"
                    item.update(catalog_table_mismatch=True, expected_object_table=expected_table,
                                recommended_measurement_method=method,
                                compatible_object_types=compat,
                                binding_note=note,
                                conflict_note=f"目录登记表与对象类型不一致。按 OBJ_ID={raw_obj} 归属 {expected_table}，{route}。")
                item['metric_owner'] = {
                    'object_code': raw_obj or None, 'object_table': expected_table or (raw_table if not raw_obj else None),
                    'measurement_method': method,
                    'basis': 'unique_catalog_base_table' if expected_table and raw_obj not in OBJ_ID_EXPECTED_TABLE else 'OBJ_ID' if raw_obj else 'TABLE_NAME_ENG' if raw_table else 'unresolved',
                    'route_status': 'supported' if method else 'no_native_route',
                    'window_verified': False,
                }
                if raw_obj and not method:
                    if (not hasattr(catalog, 'atlas_records') and expected_table
                            and (raw_obj == '0021' or expected_table.startswith(('SG_DEV_', 'SG_CON_')))):
                        from .history_records import day_ahead_check
                        market = day_ahead_check(raw_obj, expected_table)
                        if raw_obj in ('0402','0403','0457'):
                            market = dict(scope='schedule_or_forecast_full_day_keep_creation_date')

                        item['metric_owner']['history_check'] = {
                            'tool': 'discover_national_measurements',
                            'arguments': {'history_object_code': raw_obj, 'lookup_source': True,
                                          'metric_id': str(codes.get('MEAS_ID') or row.get('MEAS_ID')),
                                          **({'sample_minutes': 15} if market else {})},
                            'requires': ['object_ids', 'start_time', 'end_time'],
                            **(market or {'scope': 'daily_statistics_only_full_day' if raw_obj == '0021' else 'candidate_only_hour_aligned_single_object_one_day_max'}),
                        }
                    item['metric_owner']['directory_lookup'] = {
                        'tool': 'search_national_directory',
                        'arguments': {'kind': 'tables', 'object_code': raw_obj},
                        'scope': 'metadata_only_check_fields_and_window',
                    }
                return item
            for page in [data, *data.get('query_hits', [])]:
                page['rows'] = [enrich(row, codes) for row, codes in zip(page['rows'], page['codes'], strict=True)]
        elif kind == 'tables' and queries is None and data.get('read_from') in ('local_index','offline_snapshot'):
            from .data_atlas import summarize_table_families
            data['table_families'] = summarize_table_families(catalog, query, object_code)
        if not hasattr(catalog, 'atlas_records') and any(
                token in word for word in [table or '', *(queries or [query or ''])]
                for token in ('断面', 'CON_SECTION', 'CON_CONNECTIONLINE')):
            data = dict(section_lookup=dict(tool='discover_national_bus',
                arguments=dict(business_goal='省间断面', choice_page_size=50),
                applicable_when='按成员核对省间断面候选，不能用联络线替代。'), **data)
        return data

    def _live_directory(self,kind,query='',table=None,page_index=1,limit=20,object_code=None,service_tables=None):
        if kind not in DIRECTORIES:raise ValueError('Unknown directory kind')
        positive(page_index,'page_index');positive(limit,'limit')
        if limit>200 or len(query)>128:raise ValueError('Directory request exceeds budget')
        source,columns,label,key=DIRECTORIES[kind];conditions=[]
        if query:conditions.append('('+label+' LIKE '+literal('%'+query+'%')+' OR '+key+' LIKE '+literal('%'+query+'%')+')')
        if table:
            ident(table)
            if 'TABLE_NAME_ENG' not in columns:raise ValueError('This directory has no table binding')
            condition = 'TABLE_NAME_ENG='+literal(table)
            from .data_atlas import object_tables
            code = next((k for k,v in object_tables(self.directory_catalog()).items() if v == table), None) if kind == 'metrics' else None
            if kind == 'metrics' and code:
                condition = "((" + condition + " AND (OBJ_ID IS NULL OR OBJ_ID='')) OR OBJ_ID=" + literal(code) + ")"
            conditions.append(condition)
        if object_code is not None:
            field={'tables':'OBJECT_CODE','types':'CODE','metrics':'OBJ_ID'}.get(kind)
            if field is None:raise ValueError('This dictionary has no object type filter')
            conditions.append(field+'='+literal(object_code))
        if service_tables:
            if kind=='types':conditions.append('NAME_ENG IN ('+','.join(literal(t.split('_',2)[2][:-2]) for t in service_tables)+')')
            else:conditions.append('('+' OR '.join('TABLE_NAME_ENG LIKE '+literal(t[:-1]+'%') for t in service_tables)+')')
        sql='SELECT '+','.join(columns)+' FROM SG_DB:'+source+(' WHERE '+' AND '.join(conditions) if conditions else '')+' ORDER BY '+','.join(columns[:1])
        return query_sql(self.call,source,columns,sql,page_index=page_index,page_size=limit)

    def lookup_dictionary(self, dictionary, value):
        dictionary = ident(dictionary)
        if not dictionary.startswith("SG_DIC_"):
            raise ValueError("Select a source-declared SG_DIC_ table")
        binding_table = "SG_META_PROPERTY_DIC"
        fields = ["TABLE_NAME", "PROPERTY_NAME", "DIC_CODE", "DIC_NAME"]
        bindings = query_sql(self.call, binding_table, fields,
            "SELECT " + ",".join(fields) + " FROM SG_DB:" + binding_table
            + " WHERE DIC_TABLE_NAME=" + literal(dictionary) + " ORDER BY TABLE_NAME,PROPERTY_NAME",
            page_size=50)
        candidates, values = [], {}
        complete = bindings["next_page"] is None
        for row in bindings["rows"]:
            table, field = ident(row["TABLE_NAME"]), ident(row["PROPERTY_NAME"])
            code, label = ident(row["DIC_CODE"]), ident(row["DIC_NAME"])
            if code == label:
                raise ValueError("Dictionary code and label must be distinct")
            if (code, label) not in values:
                if len(values) >= 4:
                    complete = False
                    break
                page = query_sql(self.call, dictionary, [code, label],
                    f"SELECT {code},{label} FROM SG_DB:{dictionary} WHERE {label}=" + literal(value)
                    + " ORDER BY " + code, page_size=20)
                values[code, label] = [
                    (original.get(code) if original.get(code) is not None else entry.get(code), entry.get(label))
                    for entry, original in zip(page["rows"], page["codes"], strict=True)
                ]
                complete = complete and page["next_page"] is None
            for raw_code, label_value in values[code, label]:
                if raw_code is None or label_value != value:
                    continue
                if len(candidates) >= 100:
                    return {"candidates": candidates, "lookup_complete": False,
                            "scope": "selected_source_dictionary_and_declared_field_links"}
                candidates.append({"table": table, "field": field, "code": raw_code,
                                   "label": label_value, "dictionary": dictionary,
                                   "binding_table": binding_table})
        return {"candidates": candidates, "lookup_complete": complete,
                "scope": "selected_source_dictionary_and_declared_field_links"}

    def prepare_records(self,table,columns,filters=None,domain=None,group_by=None,aggregates=None,page_size=200,max_source_calls=1000):
        ident(table);positive(page_size,'page_size');positive(max_source_calls,'max_source_calls')
        if page_size>200 or max_source_calls>10000:raise ValueError('Query exceeds page or source-call budget')
        if not isinstance(columns,list) or len(columns)>128 or len(columns)!=len(set(columns)):raise ValueError('Select at most 128 unique columns')
        columns=[ident(c) for c in columns];filters=filters or [];group_by=group_by or [];aggregates=aggregates or []
        if len(filters)>16 or len(group_by)>8 or len(aggregates)>16:raise ValueError('Query shape exceeds budget')
        fields=set(columns)|{ident(c) for c in group_by}
        where=[]
        partitions = None
        ops={'eq':'=','ne':'<>','gt':'>','gte':'>=','lt':'<','lte':'<=','like':'LIKE'}
        for f in filters:
            if set(f)!={'field','op','value'}:raise ValueError('Conditions require field/op/value')
            name=ident(f['field']);fields.add(name);op=f['op']
            if op=='in':
                values=f['value']
                if not isinstance(values,list) or not 1<=len(values)<=1000:
                    raise ValueError('IN requires 1–1000 values')
                encoded = list(dict.fromkeys(literal(value) for value in values))
                if len(encoded) <= 100:
                    where.append(name+' IN ('+','.join(encoded)+')')
                else:
                    if partitions is not None or aggregates:
                        raise QueryPlanError('partitioned_in_requires_single_detail_filter')
                    partitions = [name+' IN ('+','.join(encoded[start:start+100])+')'
                                  for start in range(0,len(encoded),100)]
            elif op in ops:where.append(name+' '+ops[op]+' '+literal(f['value']))
            else:raise ValueError('Unsupported condition operator')
        selections=list(columns);output=list(columns)
        if aggregates:
            if columns!=group_by:raise QueryPlanError('aggregate_columns_must_match_group_by',columns=columns,group_by=group_by)
            for a in aggregates:
                if set(a)!={'function','column','alias'} or a['function'] not in {'count','sum','avg','min','max'}:raise ValueError('Unsupported aggregate')
                name=a['column']
                if not isinstance(a['alias'],str) or not IDENTIFIER.fullmatch(a['alias']):raise QueryPlanError('invalid_aggregate_alias',expected='uppercase SQL identifier, for example ROW_COUNT')
                alias=ident(a['alias'])
                if name=='*' and a['function']!='count':raise ValueError('Only count accepts *')
                if name!='*':fields.add(ident(name))
                if alias in output:raise ValueError('Duplicate output alias')
                selections.append(a['function'].upper()+'('+name+') AS '+alias);output.append(alias)
        if not selections:raise ValueError('Explicit columns or aggregates required')
        # Fetch only definitions relevant to this query, not every field of a wide table.
        if fields:
            sql='SELECT PROPERTY_NAME_ENG,DATA_TYPE FROM SG_DB:SG_META_PROPERTY WHERE TABLE_NAME_ENG='+literal(table)+' AND PROPERTY_NAME_ENG IN ('+','.join(literal(c) for c in sorted(fields))+')'
            definitions=query_sql(self.call,'SG_META_PROPERTY',['PROPERTY_NAME_ENG','DATA_TYPE'],sql,page_size=200)
            known={r['PROPERTY_NAME_ENG'] for r in definitions['rows']}
            if fields-known:raise QueryPlanError('source_fields_not_declared',invalid_fields=sorted(fields-known))
            validate_time_filters(filters,definitions['rows'])
        sql='SELECT '+','.join(selections)+' FROM SG_DB:'+table
        partition_sql = None
        if partitions is not None:
            partition_sql = [sql+' WHERE '+' AND '.join([*where, part]) for part in partitions]
        if where:sql+=' WHERE '+' AND '.join(where)
        if group_by:sql+=' GROUP BY '+','.join(ident(c) for c in group_by)
        if not aggregates:
            order=[c for c in ('ID','CREATE_TIME','DATE_TIME','MEAS_TYPE','DATASOURCE_ID','STAT_TYPE') if c in columns]
            if '_H_STA_POW_' in table:
                order.extend(c for c in ('CREATE_DATE','ST_ID') if c in columns)
            ordering = ' ORDER BY '+','.join(order or columns[:1])
            sql += ordering
            if partition_sql is not None:
                partition_sql = [statement+ordering for statement in partition_sql]
                sql = partition_sql[0]
        elif group_by:sql+=' ORDER BY '+','.join(group_by)
        if domain is not None and domain not in DOMAINS:raise ValueError('Unknown model domain')
        mode='native' if domain is not None and table.endswith('_B') and not aggregates and all(f['op']=='eq' and f['field'] in columns and isinstance(f['value'],str) for f in filters) else 'sql'
        plan={'source_fingerprint':self.fingerprint,'table':table,'columns':output,'filters':filters,
              'domain':domain,'mode':mode,'sql':sql,'page_size':page_size,'max_source_calls':max_source_calls,
              'aggregate':bool(aggregates),'group_by':list(group_by),'row_identity_verified':bool(aggregates) or 'ID' in output,'scan_cost':'unknown','transaction_snapshot_verified':False}
        if partition_sql is not None:
            plan.update(partition_sql=partition_sql, partition_index=0, partition_start_page=1, partition_completed_count=0)
        from .daily_features import describe
        if (feature := describe(plan)):
            plan['daily_features']=feature
        plan['execution_policy']=execution_policy(self.config,table,bool(aggregates))
        plan['row_identity_verified']=row_identity_strategy(plan)!='page_position'
        plan['request']={'table':table,'columns':columns,'filters':filters,'domain':domain,'group_by':group_by,'aggregates':aggregates,'page_size':page_size,'max_source_calls':max_source_calls}
        job=uuid.uuid4().hex
        with self.db() as db:db.execute('INSERT INTO jobs(id,plan,state,page,attempts,expected,error) VALUES(?,?,?,?,?,?,?)',(job,json.dumps(plan),'queued',1,0,None,None))
        return {'task':task_status(job,'record_query','queued',completed=0,total=None,unit='pages'),
                'job_id':job,'plan':plan,'state':'queued','next_action':'advance_national_query'}

    def _job(self,db,job):
        row=db.execute('SELECT * FROM jobs WHERE id=?',(job,)).fetchone()
        if row is None:raise ValueError('Unknown query job')
        plan=json.loads(row['plan'])
        plan['row_identity_verified']=row_identity_strategy(plan)!='page_position'
        if plan['source_fingerprint']!=self.fingerprint:raise ValueError('Query belongs to another source configuration')
        return row,plan

    def monitor_state(self):
        """Read only local progress and policy fields. Do not open a source."""
        from contextlib import closing
        with closing(sqlite3.connect(self.path.resolve().as_uri()+'?mode=ro',uri=True,timeout=.1)) as db:
            db.row_factory=sqlite3.Row
            rows=db.execute("""SELECT id AS job_id,state,attempts AS source_calls,elapsed_source_seconds,
                json_extract(plan,'$.paging_profile.requires_replan') AS replan_required,
                json_extract(plan,'$.page_size') AS page_size,json_extract(plan,'$.max_source_calls') AS max_source_calls,
                json_extract(plan,'$.execution_policy.max_total_source_seconds') AS max_total_source_seconds,
                CASE WHEN json_extract(plan,'$.partition_sql') IS NULL THEN expected END AS reported_count,
                (SELECT count(*) FROM records WHERE job=jobs.id) AS stored_rows
                FROM jobs WHERE json_extract(plan,'$.source_fingerprint')=?
                ORDER BY state='running' DESC,rowid DESC LIMIT 51""",(self.fingerprint,))
            jobs = [dict(row, type='record_query') for row in rows]
        workers = self._record_workers.copy()
        for job in jobs:
            worker = workers.get(job['job_id'])
            job['background_running'] = bool(worker and worker.is_alive())
        # Do not call the lazy factories. Opening a store may recover interrupted jobs.
        if self._measurement_service is not None:
            jobs.extend(self._measurement_service.monitor_state())
        if self._delivery_service is not None:
            jobs.extend(self._delivery_service.monitor_state())
        return jobs

    def status(self,job_id):
        with self.db() as db:
            r,p=self._job(db,job_id);n=db.execute('SELECT count(*) FROM records WHERE job=?',(job_id,)).fetchone()[0]
            worker=self._record_workers.get(job_id)
            task=task_status(job_id,'record_query',r['state'],completed=max(0,r['page']-1),total=None,unit='pages',
                             recovery='new_task' if replan_required(p,r['state']) else 'explicit_retry' if r['state']=='failed' else None)
            reported_count = r['expected']
            if p.get('partition_sql'):
                reported_count = (p.get('partition_completed_count',0) + reported_count
                                  if r['state']=='succeeded' and reported_count is not None else None)
            return {'task':task,'job_id':job_id,'service_bus_calls':self.bus_call_history('records',job_id,r['attempts']),'state':r['state'],'source_calls':r['attempts'],'next_source_page':r['page'],
                    'reported_count':reported_count,'stored_rows':n,'error':json.loads(r['error']) if r['error'] else None,'plan':p,
                    'data_coverage':'unknown','transaction_snapshot_verified':False,
                    'exact_reconciliation':reconciliation_scope(row_identity=row_identity_strategy(p)!='page_position'),
                    'execution_policy':p.get('execution_policy') or execution_policy(self.config,p['table'],p['aggregate']),
                    'elapsed_source_seconds':r['elapsed_source_seconds'],
                    'gaps':identity_gaps(p)+cost_gaps(p,r['state']),
                    'paging_profile':p.get('paging_profile'), 'replan_required':replan_required(p,r['state']),
                    'background_running':bool(worker and worker.is_alive()),
                    'next_action':'prepare_national_query' if replan_required(p,r['state']) else ('read_national_result' if n else None) if r['state'] in {'succeeded','cancelled','budget_exhausted'} else 'advance_national_query'}

    def advance(self,job_id,max_pages=1,retry_failed=False,background=False):
        positive(max_pages,'max_pages')
        if max_pages>8:raise ValueError('Invalid advance budget')
        if background:
            from .record_execution import start_background
            return start_background(self,job_id,retry_failed)
        return self._advance_records(job_id,max_pages,retry_failed)

    def _advance_records(self,job_id,max_pages=1,retry_failed=False,slot_seconds=30):
        positive(max_pages,'max_pages')
        if max_pages>8 or not re.fullmatch('[0-9a-f]{32}',job_id):raise ValueError('Invalid advance budget or job')
        with (self.root/(job_id+'.lock')).open('a') as lock:
            try:fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError:raise ValueError('Job already running')
            deadline=time.monotonic()+slot_seconds
            previous_page_seconds=None
            for _ in range(max_pages):
                remaining=deadline-time.monotonic()
                if remaining<=0 or (previous_page_seconds is not None and remaining<max(1,previous_page_seconds*1.2)):
                    break
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    r,p=self._job(db,job_id)
                    if r['state'] in {'succeeded','cancelled','budget_exhausted'} or (r['state']=='failed' and not retry_failed) or replan_required(p,r['state']):break
                    policy=p.get('execution_policy') or execution_policy(self.config,p['table'],p['aggregate'])
                    total_remaining=policy['max_total_source_seconds']-r['elapsed_source_seconds']
                    if r['attempts']>=p['max_source_calls'] or total_remaining<=0:
                        db.execute("UPDATE jobs SET state='budget_exhausted' WHERE id=?",(job_id,));break
                    db.execute("UPDATE jobs SET state='running',attempts=attempts+1 WHERE id=?",(job_id,))
                page_started=None;result_received=False
                try:
                    remaining=min(deadline-time.monotonic(),policy['source_timeout_seconds'],total_remaining)
                    if remaining<=0:break
                    page_started=time.monotonic()
                    result=read_page(self,p,r,remaining,policy,job_id)
                    result_received=True
                    previous_page_seconds=time.monotonic()-page_started
                    if time.monotonic()>deadline:raise TimeoutError()
                    if r['expected'] is not None and r['expected']!=result['reported_count']:raise BridgeError('source_count_changed')
                    with self.db() as db:
                        db.execute('BEGIN IMMEDIATE')
                        current,_=self._job(db,job_id)
                        if current['state']=='cancelled':break
                        payload_bytes=0
                        for index,(row,codes) in enumerate(zip(result['rows'],result['codes'])):
                            payload=json.dumps({'row':row,'codes':codes},sort_keys=True,ensure_ascii=False)
                            payload_bytes+=len(payload.encode())
                            if p['aggregate']:
                                group=[codes[k] if codes.get(k) is not None else row.get(k) for k in p.get('group_by',[])]
                                identity='group:'+json.dumps(group,sort_keys=True,ensure_ascii=False)
                            else:
                                identity=str(codes.get('ID') or row.get('ID')) if row_identity_strategy(p)=='object_id' else ('page:'+str(r['page'])+':row:'+str(index))
                            old=db.execute('SELECT payload FROM records WHERE job=? AND identity=?',(job_id,identity)).fetchone()
                            if old is not None:raise BridgeError('source_duplicate_or_unstable_pagination')
                            db.execute('INSERT INTO records(job,identity,payload) VALUES(?,?,?)',(job_id,identity,payload))
                        if r['page']==1 and result['rows']:
                            p['paging_profile']=page_profile(p,result['reported_count'],payload_bytes,len(result['rows']))
                        done=result['next_page'] is None
                        expected = result['reported_count']
                        if done and p.get('partition_sql') and p['partition_index'] + 1 < len(p['partition_sql']):
                            p['partition_index'] += 1
                            p['partition_completed_count'] = p.get('partition_completed_count',0) + expected
                            p['partition_start_page'] = r['page'] + 1
                            expected = None
                            done = False
                        state='succeeded' if done else ('budget_exhausted' if current['attempts']>=p['max_source_calls'] else 'paused')
                        db.execute('UPDATE jobs SET state=?,page=?,expected=?,error=NULL,plan=? WHERE id=?',(state,r['page']+1,expected,json.dumps(p),job_id))
                    if done or replan_required(p,state):break
                except Exception as error:
                    reason=getattr(error,'reason',type(error).__name__)
                    code=getattr(error,'source_code',None)
                    with self.db() as db:db.execute("UPDATE jobs SET state='failed',error=? WHERE id=? AND state!='cancelled'",(json.dumps({'reason':reason,'source_code':code,'failure_stage':'result_persistence' if result_received else 'source_fetch_or_validation','source_response_normalized':result_received,'remote_cancellation_confirmed':False,'explicit_retry_required':True}),job_id))
                    break
                finally:
                    if page_started is not None:
                        elapsed=max(0,time.monotonic()-page_started)
                        with self.db() as db:db.execute('UPDATE jobs SET elapsed_source_seconds=elapsed_source_seconds+? WHERE id=?',(elapsed,job_id))
            with self.db() as db:
                db.execute("UPDATE jobs SET state='paused' WHERE id=? AND state='running'",(job_id,))
            return self.status(job_id)

    def cancel(self,job_id):
        with self.db() as db:
            self._job(db,job_id);db.execute("UPDATE jobs SET state='cancelled' WHERE id=? AND state!='succeeded'",(job_id,))
        return self.status(job_id)

    def read(self,job_id,cursor=None,limit=20,omit_identical_codes=False):
        positive(limit,'limit')
        if limit>2000:raise ValueError('Read at most 2000 records')
        seq=0
        if cursor:
            try:
                if len(cursor)>512:raise ValueError()
                owner,seq=json.loads(base64.b64decode(cursor,altchars=b'-_',validate=True))
                if owner!=job_id or type(seq)is not int or seq<0:raise ValueError()
            except Exception:raise ValueError('Invalid result cursor')
        with self.db() as db:
            job,plan=self._job(db,job_id)
            selected=[];total_bytes=0;has_more=False
            for record in db.execute('SELECT seq,payload FROM records WHERE job=? AND seq>? ORDER BY seq LIMIT ?',(job_id,seq,limit+1)):
                size=len(record['payload'].encode())
                if len(selected)>=limit or total_bytes+size>2_097_152:
                    has_more=True
                    if not selected:raise ValueError('A record exceeds result byte budget; select fewer columns')
                    break
                selected.append(record);total_bytes+=size
            last=selected[-1]['seq'] if selected else seq
            token=base64.urlsafe_b64encode(json.dumps([job_id,last]).encode()).decode() if has_more or job['state'] not in {'succeeded','cancelled'} else None
            values=[json.loads(r['payload']) for r in selected]
            if omit_identical_codes:
                for value in values:
                    value['codes'] = {key: code for key, code in value['codes'].items()
                                      if key not in value['row'] or code != value['row'][key]}
            task=task_status(job_id,'record_query',job['state'],completed=max(0,job['page']-1),total=None,unit='pages',
                             recovery='new_task' if replan_required(plan,job['state']) else 'explicit_retry' if job['state']=='failed' else None)
            from .daily_features import audit, describe
            feature=describe(plan)
            extra={'daily_features':audit(feature,values,seq==0 and not has_more and job['state']=='succeeded')} if feature else {}
            return {**extra,'task':task,'job_id':job_id,'service_bus_calls':self.bus_call_history('records',job_id,job['attempts']),'state':job['state'],'rows':[v['row'] for v in values],
                    'source_codes':[v['codes'] for v in values],'next_cursor':token,'row_identity_verified':row_identity_strategy(plan)!='page_position','gaps':identity_gaps(plan),'partial':job['state']!='succeeded',
                    'data_coverage':'unknown','transaction_snapshot_verified':False,
                    'exact_reconciliation':reconciliation_scope(row_identity=row_identity_strategy(plan)!='page_position'),
                    'result_consistency':'separate_source_requests_without_verified_snapshot'}
