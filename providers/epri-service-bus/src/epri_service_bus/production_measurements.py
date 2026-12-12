"""Independent, bounded production model-service measurements and artifacts.

No test measurement transport, arbitrary SQL, full table scans, or automatic retry.
Slot/time interpretation is operator configuration and is reported as such.
"""
from copy import deepcopy
from datetime import datetime,timedelta
import hashlib
import json
import math
import re
from zoneinfo import ZoneInfo

from data_gateway.contracts import parse_time
from .model_sources import IDENTIFIER,SERVICE,integer
from .measurement import SourceError

KEYS=['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']

def digest(data):return hashlib.sha256(json.dumps(data,sort_keys=True,separators=(',',':')).encode()).hexdigest()
def literal(value):return "'"+value.replace("'","''")+"'"
def cell_value(cell):return (cell.get('code') if cell.get('code') is not None else cell.get('value')) if isinstance(cell,dict) else cell

class ProductionMeasurements:
    def __init__(self,models,routes,store):
        if not isinstance(routes,dict):raise ValueError('Production routes must be a configuration object')
        self.models=models;self.routes=deepcopy(routes);self.store=store
        for name,route in self.routes.items():
            if not isinstance(name,str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}',name) or not isinstance(route,dict):raise ValueError('Invalid production route')
            if set(route)-{'source_id','service','table','timezone','step_seconds','slots','semantics_evidence','semantics_confirmed','unit','unit_evidence','unit_basis','semantics_basis','metric_units'}:raise ValueError('Unknown production route setting')
            if models._source(route.get('source_id')).get('origin')!='production':raise ValueError('Production route requires a production source')
            if not isinstance(route.get('service'),str) or not SERVICE.fullmatch(route['service']):raise ValueError('Invalid production model service')
            if not isinstance(route.get('table'),str) or not IDENTIFIER.fullmatch(route['table']) or not re.search(r'_20\d\d$',route['table']):raise ValueError('Explicit year-partition table required')
            if type(route.get('step_seconds')) is not int or route['step_seconds']!=60 or route.get('slots')!=[f'V{i:02d}' for i in range(60)]:raise ValueError('Only explicit hourly 60-slot minute layouts supported')
            ZoneInfo(route['timezone'])
            if not isinstance(route.get('semantics_evidence'),str) or not route['semantics_evidence'].strip() or type(route.get('semantics_confirmed')) is not bool:raise ValueError('Explicit mapping evidence and confirmation required')
            if (route.get('unit') is None)!=(route.get('unit_evidence') is None):raise ValueError('Unit requires evidence')
            for key in ['unit','unit_evidence']:
                if route.get(key) is not None and (not isinstance(route[key],str) or not route[key].strip()):raise ValueError('Unit and evidence must be nonempty')

            if route.get('semantics_basis','operator_configuration') not in {'operator_configuration','engineering_convention','source_definition'}:raise ValueError('Invalid time semantics basis')
            metric_units=route.get('metric_units',{})
            if not isinstance(metric_units,dict):raise ValueError('metric_units must be an object')
            for metric,entry in metric_units.items():
                if not isinstance(metric,str) or not metric or len(metric)>256 or not isinstance(entry,dict) or set(entry)-{'unit','unit_evidence','unit_basis','metric_name'}:raise ValueError('Invalid metric unit override')
                if any(not isinstance(entry.get(k),str) or not entry[k].strip() for k in ['unit','unit_evidence']):raise ValueError('Metric unit and evidence required')
                if entry.get('unit_basis') not in {'engineering_inference','source_definition','operator_configuration'}:raise ValueError('Explicit metric unit basis required')

    @staticmethod
    def _metric(route,metric_id):
        return route.get('metric_units',{}).get(metric_id,{'unit':route.get('unit'),'unit_evidence':route.get('unit_evidence'),'unit_basis':route.get('unit_basis','operator_configuration')})

    def fingerprint(self,name):
        route=self.routes[name]
        return digest({'route':route,'source':self.models.fingerprint(route['source_id']),'adapter':'production-minute/1'})

    def discover(self):
        return {'routes':{name:{**deepcopy(route),'source_fingerprint':self.fingerprint(name),'source_environment':'production',**self.environment(route),'live_data_verified':False,
                               'year':int(route['table'][-4:]),'enabled':self.models._source(route['source_id']).get('enabled',True)} for name,route in self.routes.items()},
                'discovery_scope':'configured_timeseries_adapters','verification_scope':'not_checked_by_this_discovery',
                'source_accessed':False,'interpretation':'仅列已配置专用时序适配映射，不是全部生产数据或指标清单；metric_units是单位解释登记，不是指标白名单。未覆盖年份、对象或指标先检索目录并核对字段、语义与源策略，可用prepare_bus_query或prepare_bus_readonly_sql准备有界查询；目录存在不保证数据存在或可访问。通用查询返回records；用convert_bus_records_to_measurements明确字段/槽位/单位/时间映射后可转dataset再分析。live_data_verified=false仅表示本次发现未验证在线取数，不表示从未成功。报告按章节核验实际覆盖，不因路由缺失直接判定整章不可分析。',
                'test_fallback':False,'fetch':'one explicit bounded page per call','max_points':50000,'max_window_days':7,'max_analysis_range_days':366,
                'long_range':'prepare_production_measurement_query(split_long_range=true) prepares disjoint query_refs within the explicit year; then plan budgets or checkpoint aggregation; each metric separately',
                'environment_semantics':'origin/source_environment=production describes business lineage, not a live environment; data_environment describes this connected source',
                'time_semantics':'configured row timestamp plus slot offset; unconfirmed mappings remain gaps',
                'quality_semantics':'numeric validity only; source quality flags unavailable'}

    def environment(self,route):
        source=self.models._source(route['source_id'])
        return {'origin':source['origin'],'data_environment':source.get('data_environment','unknown')}

    def discover_samples(self,route_id,limit=3):
        from .production_samples import discover
        return discover(self,route_id,limit)

    def discover_keys(self,route_id,object_id,start_time,end_time,metric_id=None,limit=5):
        integer(limit,'limit',1,20)
        if route_id not in self.routes:raise ValueError('Unknown production route; discover routes first')
        for value in [object_id]+([metric_id] if metric_id is not None else []):
            if not isinstance(value,str) or not value or len(value)>256 or any(ord(c)<32 for c in value):raise ValueError('Exact source object and optional metric identifiers required')
        route=self.routes[route_id];zone=ZoneInfo(route['timezone'])
        start,end=parse_time(start_time).astimezone(zone),parse_time(end_time).astimezone(zone)
        year=int(route['table'][-4:])
        if not start<end or end-start>timedelta(hours=1) or any(t.second or t.microsecond for t in (start,end)):
            raise ValueError('Key discovery requires minute-aligned explicit window of at most one hour')
        if start.year!=year or end>datetime(year+1,1,1,tzinfo=zone):raise ValueError('Window outside explicit route year')
        base=start.replace(minute=0,second=0,microsecond=0)
        filters=['ID='+literal(object_id),'CREATE_TIME>='+literal(base.strftime('%Y-%m-%d %H:%M:%S')),'CREATE_TIME<'+literal(end.strftime('%Y-%m-%d %H:%M:%S'))]
        if metric_id is not None:filters.append('MEAS_TYPE='+literal(metric_id))
        request={'sql':"SELECT ID,MEAS_TYPE,DATASOURCE_ID,TO_CHAR(CREATE_TIME,'YYYY-MM-DD HH24:MI:SS') AS CREATE_TIME FROM SG_DB:"+route['table']+' WHERE '+' AND '.join(filters)+' ORDER BY MEAS_TYPE,DATASOURCE_ID,CREATE_TIME',
                 'tablenameeng':route['table'],'pageSize':limit,'pageIndex':1}
        config=self.models._source(route['source_id'],online=True);tc=self.models._transport_config(config)
        tc=tc.model_copy(update={'max_response_bytes':min(tc.max_response_bytes,65536)})
        budget=min(5,tc.timeout_seconds)
        from data_gateway.diagnostics import span
        with span('source.read') as phase:
            phase.update(source_access_attempted=True)
            raw=self.models.transport_factory(tc)._exchange(('invoke '+route['service']+'.getDataListBySQL('+json.dumps(request,separators=(',',':'))+')\r\n').encode(),timeout=budget)
            phase.update(source_response_received=True)
        packet=self._packet_keys(raw)
        total,records=packet['count'],packet['values']
        if len(records)!=min(total,limit):raise SourceError('source_protocol_error','Key discovery count/page mismatch')
        keys={}
        for row in records:
            if not isinstance(row,dict) or set(row)!=set(KEYS):raise SourceError('source_protocol_error','Unexpected key discovery projection')
            values={k:cell_value(v) for k,v in row.items()}
            if any(not isinstance(values[k],str) or not values[k] or len(values[k])>256 or any(ord(c)<32 for c in values[k]) for k in KEYS[:3]):raise SourceError('source_protocol_error','Invalid key identity')
            if values['ID']!=object_id or metric_id is not None and values['MEAS_TYPE']!=metric_id:raise SourceError('source_protocol_error','Key discovery returned a different identity')
            try:
                at=datetime.fromisoformat(values['CREATE_TIME'].replace('Z','+00:00'))
                if at.tzinfo is None:at=at.replace(tzinfo=zone)
            except (ValueError,TypeError,AttributeError):raise SourceError('source_protocol_error','Invalid key timestamp') from None
            if not base<=at<end:raise SourceError('source_protocol_error','Key outside requested enclosing hourly scope')
            key=(values['MEAS_TYPE'],values['DATASOURCE_ID']);unit=self._metric(route,key[0])
            keys.setdefault(key,{'object_id':object_id,'metric_id':key[0],'data_source_id':key[1],'sample_time':at.isoformat(),
                'unit':unit.get('unit'),'unit_basis':unit.get('unit_basis'),'unit_evidence':unit.get('unit_evidence'),
                'prepare_arguments':{'route_id':route_id,'object_id':object_id,'metric_id':key[0],'data_source_id':key[1],
                                     'start_time':start.isoformat(),'end_time':end.isoformat()}})
        data={'route_id':route_id,'model_source_id':route['source_id'],**self.environment(route),'source_fingerprint':self.fingerprint(route_id),
                'keys':list(keys.values()),'reported_rows':total,'returned_rows':len(records),'search_complete':total<=limit,
                'source_accessed':True,'value_coverage_verified':False,'source_requests':1,'timeout_seconds':budget,'response_bytes_limit':tc.max_response_bytes,
                'scope':'one exact object and at most one-hour requested window; source hourly rows may enclose partial hours; keys do not prove numeric data or whole-period coverage',
                'gaps':[] if total<=limit else [{'reason':'key_discovery_page_limited','evidence':'Only the first bounded metadata page was read; narrow window or metric; do not infer all keys'}]}

        data['source_read_at']=datetime.now(zone).isoformat()
        ref=self.store.put('production_keys',data)
        return {'result_ref':ref,**data}

    def _validate_key(self,key_ref,route_id,object_id,metric_id,data_source_id):
        evidence=self.store.get(key_ref,'production_keys')['data']
        if evidence['route_id']!=route_id or evidence['source_fingerprint']!=self.fingerprint(route_id):raise ValueError('Key discovery source changed; discover again')
        if not any((key['object_id'],key['metric_id'],key['data_source_id'])==(object_id,metric_id,data_source_id) for key in evidence['keys']):raise ValueError('Query identity was not observed in the supplied key evidence')

    def _packet_keys(self,raw):
        packet=self.models._packet(raw)
        if str(packet['code'])=='302':return {'count':0,'values':[]}
        if str(packet['code'])!='200':raise SourceError('source_business_error','Source rejected bounded key discovery')
        data=packet.get('data')
        if isinstance(data,str):
            try:data=json.loads(data)
            except ValueError:raise SourceError('source_protocol_error','Invalid key discovery JSON') from None
        if not isinstance(data,dict) or type(data.get('count')) is not int or data['count']<0 or not isinstance(data.get('values'),list):raise SourceError('source_protocol_error','Invalid key discovery wrapper')
        return data

    def prepare_range(self,route_id,object_id,metric_id,data_source_id,start_time,end_time,key_ref=None):
        if route_id not in self.routes:raise ValueError('Unknown production route; discover routes first')
        route=self.routes[route_id];tz=ZoneInfo(route['timezone'])
        start,end=parse_time(start_time).astimezone(tz),parse_time(end_time).astimezone(tz)
        year=int(route['table'][-4:])
        if start.year!=year or end>datetime(year+1,1,1,tzinfo=tz):
            raise ValueError('Range outside configured year; prepare each explicit matching year route separately')
        if not start<end or end-start>timedelta(days=366) or any(t.second or t.microsecond for t in (start,end)):
            raise ValueError('Range must be minute-aligned, positive and at most 366 days')
        for value in (object_id,metric_id,data_source_id):
            if not isinstance(value,str) or not value or len(value)>256 or any(ord(c)<32 for c in value):raise ValueError('Exact bounded source identifiers required')
        refs=[];cursor=start
        while cursor<end:
            edge=min(end,cursor+timedelta(days=7))
            refs.append(self.prepare(route_id,object_id,metric_id,data_source_id,cursor.isoformat(),edge.isoformat(),key_ref=key_ref)['query_ref'])
            cursor=edge
        return {'query_refs':refs,'query_count':len(refs),'source_accessed':False,
                'estimated_points':int((end-start).total_seconds()/60),
                'start_time':start.isoformat(),'end_time':end.isoformat(),**self.environment(route),
                'execution':'prepare only; no source calls; disjoint half-open windows',
                'next_steps':['plan_production_measurement_exploration(query_refs): estimate fetch page requests and coverage budget',
                              'prepare_measurement_aggregation(query_refs, options, max_source_requests): bounded source checkpoint aggregation; one compatible metric per task',
                              'fetch each query to saved datasets, then prepare_measurement_features(dataset_refs): cross-chunk duration, integral, ramp or rolling state'],
                'budget_note':'query_count is not source request count; source aggregation splits further into daily chunks; budget each metric separately'}

    def prepare(self,route_id,object_id,metric_id,data_source_id,start_time,end_time,split_long_range=False,key_ref=None):
        if key_ref is not None:self._validate_key(key_ref,route_id,object_id,metric_id,data_source_id)
        if split_long_range:return self.prepare_range(route_id,object_id,metric_id,data_source_id,start_time,end_time,key_ref)
        if route_id not in self.routes:raise ValueError('Unknown production route; discover routes first')
        for value in [object_id,metric_id,data_source_id]:
            if not isinstance(value,str) or not value or len(value)>256 or any(ord(c)<32 for c in value):raise ValueError('Exact bounded source identifiers required')
        route=self.routes[route_id];tz=ZoneInfo(route['timezone']);start=parse_time(start_time).astimezone(tz);end=parse_time(end_time).astimezone(tz)
        if not start<end or end-start>timedelta(days=7):raise ValueError('Production window must be positive and at most 7 days')
        if start.second or start.microsecond or end.second or end.microsecond:raise ValueError('Minute-aligned production window required')
        year=int(route['table'][-4:]);year_start=datetime(year,1,1,tzinfo=tz);year_end=datetime(year+1,1,1,tzinfo=tz)
        if start<year_start or end>year_end:raise ValueError('Window outside configured year partition; select an explicit matching route')
        base=start.replace(minute=0,second=0,microsecond=0);estimated=int(math.ceil((end-base).total_seconds()/3600))*60
        if estimated>50000:raise ValueError('Production sample budget exceeded')
        data={'route_id':route_id,'source_fingerprint':self.fingerprint(route_id),'object_id':object_id,'metric_id':metric_id,'data_source_id':data_source_id,
              'start_time':start.isoformat(),'end_time':end.isoformat(),'estimated_max_points':estimated,'source_environment':'production',**self.environment(route)}
        if key_ref is not None:data['key_ref']=key_ref
        ref=self.store.put('production_query',data,parents=[key_ref] if key_ref else [])
        return {'query_ref':ref,**data,'effective_unit':self._metric(route,metric_id).get('unit'),'unit_basis':self._metric(route,metric_id).get('unit_basis'),'source_accessed':False,'mapping':deepcopy(route),'next_tool':'fetch_production_measurements'}

    def fetch(self,query_ref,dataset_ref=None,page_size=24,*,timeout=None):
        # Keep the input branch pinned until the new immutable page is published.
        with self.store.pin_dataset(dataset_ref):
            return self._fetch(query_ref,dataset_ref,page_size,timeout=timeout)

    def _fetch(self,query_ref,dataset_ref=None,page_size=24,*,timeout=None):
        integer(page_size,'page_size',1,120)
        query=self.store.get(query_ref,'production_query')['data'];name=query['route_id']
        if name not in self.routes or self.fingerprint(name)!=query['source_fingerprint']:raise ValueError('Production configuration changed; prepare a new query')
        route=self.routes[name];config=self.models._source(route['source_id'],online=True)
        old=self.store.get_dataset_head(dataset_ref) if dataset_ref else None
        if old and (old['metadata'].get('production_query_ref')!=query_ref or old['metadata'].get('page_size')!=page_size):raise ValueError('Resume must use matching query and page_size')
        if old and old['metadata']['complete']:return self._summary(dataset_ref,old,False)
        page=old['metadata']['next_page'] if old else 1
        tz=ZoneInfo(route['timezone']);start=parse_time(query['start_time']);end=parse_time(query['end_time']);base=start.replace(minute=0,second=0,microsecond=0)
        predicates=['ID='+literal(query['object_id']),'MEAS_TYPE='+literal(query['metric_id']),'DATASOURCE_ID='+literal(query['data_source_id']),
                    'CREATE_TIME>='+literal(base.strftime('%Y-%m-%d %H:%M:%S')),'CREATE_TIME<'+literal(end.strftime('%Y-%m-%d %H:%M:%S'))]
        projection="ID,MEAS_TYPE,DATASOURCE_ID,TO_CHAR(CREATE_TIME,'YYYY-MM-DD HH24:MI:SS') AS CREATE_TIME,"+','.join(route['slots'])
        request={'sql':'SELECT '+projection+' FROM SG_DB:'+route['table']+' WHERE '+' AND '.join(predicates)+' ORDER BY CREATE_TIME',
                 'tablenameeng':route['table'],'pageSize':page_size,'pageIndex':page}
        tc=self.models._transport_config(config)
        from data_gateway.diagnostics import span
        with span('source.read') as phase:
            phase.update(source_access_attempted=True)
            raw=self.models.transport_factory(tc)._exchange(('invoke '+route['service']+'.getDataListBySQL('+json.dumps(request,separators=(',',':'))+')\r\n').encode(),timeout=min(20,tc.timeout_seconds,timeout) if timeout is not None else min(20,tc.timeout_seconds))
            phase.update(source_response_received=True)
        packet=self.models._packet(raw)
        if str(packet['code'])!='200':raise SourceError('source_business_error',f"Production source rejected request: code={packet['code']}")
        data=packet.get('data')
        if isinstance(data,str):
            try:data=json.loads(data)
            except ValueError as error:raise SourceError('source_protocol_error','Invalid production data JSON') from error
        if not isinstance(data,dict) or type(data.get('count')) is not int or data['count']<0 or not isinstance(data.get('values'),list):raise SourceError('source_protocol_error','Invalid production page')
        total=data['count'];records=data['values'];offset=(page-1)*page_size
        if total*60>query['estimated_max_points'] or len(records)!=min(page_size,max(0,total-offset)):raise SourceError('source_protocol_error','Production count/page contradicts window budget')
        if old and old['metadata']['reported_rows']!=total:raise SourceError('source_changed_during_fetch','Production count changed; prepare a new query')
        rows=[]
        previous=parse_time(old['metadata']['last_row_time']) if old and old['metadata'].get('last_row_time') else None
        for record in records:
            if not isinstance(record,dict) or set(record)!=set(KEYS+route['slots']):raise SourceError('source_protocol_error','Missing or unexpected production fields')
            if any(str(cell_value(record[k]))!=query[q] for k,q in [('ID','object_id'),('MEAS_TYPE','metric_id'),('DATASOURCE_ID','data_source_id')]):raise SourceError('source_protocol_error','Production source returned an unexpected identity')
            try:
                text=cell_value(record['CREATE_TIME']);at=datetime.strptime(text,'%Y-%m-%d %H:%M:%S').replace(tzinfo=tz)
            except (ValueError,TypeError) as error:raise SourceError('source_protocol_error','Full production timestamp required') from error
            if at.minute or at.second or not base<=at<end or (previous is not None and at<=previous):raise SourceError('source_protocol_error','Unaligned, duplicate or unordered production row')
            previous=at
            for index,slot in enumerate(route['slots']):
                time=at+timedelta(seconds=index*route['step_seconds'])
                if not start<=time<end:continue
                value=cell_value(record[slot]);valid=type(value) in (int,float) and math.isfinite(value)
                rows.append({'object_id':query['object_id'],'time':time.isoformat(),'value':value if valid else None,'valid':valid,
                             'raw':{'slot':slot,'cell':record[slot],'source_row_time':text}})
        if len(rows)+(old['row_count'] if old else 0)>50000:raise ValueError('Production artifact budget exceeded')
        next_page=page+1 if offset+len(records)<total else None
        metric=self._metric(route,query['metric_id'])
        gaps=[]
        if not route['semantics_confirmed']:gaps.append({'reason':'time_mapping_configured_not_source_confirmed','evidence':route['semantics_evidence']})
        if metric.get('unit') is None:gaps.append({'reason':'source_unit_not_provided'})
        metadata={'source_fingerprint':query['source_fingerprint'],'source_environment':'production',**self.environment(route),'source_id':query['data_source_id'],
                  'model_source_id':route['source_id'],'route_id':name,'service':route['service'],'table':route['table'],'measurement_id':query['metric_id'],
                  'data_type':'source_model_slots','series_kind':'series','step_seconds':route['step_seconds'],'unit':metric.get('unit'),'unit_evidence':metric.get('unit_evidence'),'unit_basis':metric.get('unit_basis'),'metric_name':metric.get('metric_name'),
                  'source_quality_status':'not_provided','semantics_basis':route.get('semantics_basis','operator_configuration'),'timezone':route['timezone'],'time_semantics_evidence':route['semantics_evidence'],'semantics_confirmed':route['semantics_confirmed'],
                  'quality_semantics':'valid means finite numeric value, not certified source quality','start_time':query['start_time'],'end_time':query['end_time'],
                  'requested_objects':[query['object_id']],'production_query_ref':query_ref,'page_size':page_size,'next_page':next_page,'reported_rows':total,
                  'last_row_time':previous.isoformat() if previous else None,'complete':next_page is None,'gaps':gaps,'snapshot_consistency':'separate requests; no transaction snapshot guarantee'}
        ref, document=self.store.put_dataset_page(rows,metadata,dataset_ref,query_ref)
        return self._summary(ref,document,True)

    @staticmethod
    def _summary(ref,document,source_accessed):
        from data_gateway.evidence_scope import reconciliation_scope
        count = document.get('row_count', len(document.get('rows', [])))
        valid_count = document.get('valid_count', sum(bool(r.get('valid')) for r in document.get('rows', [])))
        return {'dataset_ref':ref,'result_ref':ref,'row_count':count,'metadata':deepcopy(document['metadata']),
                'source_accessed':source_accessed,'next_page':document['metadata']['next_page'],'read_tool':'read_measurement_result',
                'result_assessment':{'records_found':bool(count),'valid_numeric_points':valid_count,
                                     'pagination_complete':document['metadata']['complete'],'whole_route_coverage_verified':False,
                                     'exact_reconciliation':reconciliation_scope(retained_inputs=True),
                                     'load_state':'unknown','empty_result_interpretation':'No matching rows for this exact query; not evidence that table is empty or historical data is not loaded.'}}
