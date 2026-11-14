"""Composable source queries and deterministic investigations; no database access."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import math
import os
from pathlib import Path
import re
import time

from data_gateway.analysis_store import Store
from data_gateway.contracts import result, gap, parse_time
from .context import NativeBusContext
from .measurement_batch import BatchRequest, plan, query_batch

OPERATIONS = {'align','summarize','compare','detect_events','find_similar','decompose','quality','select','extract_windows','overview','profile_patterns','derive','aggregate','compare_periods','features'}
ARITY = {'align':(1,8),'summarize':(1,1),'compare':(2,2),'detect_events':(1,1),
         'find_similar':(2,2),'decompose':(2,2),'quality':(1,1),'select':(1,1),'extract_windows':(2,2),'overview':(1,1),'profile_patterns':(1,1),'derive':(2,8),'aggregate':(1,128),'compare_periods':(2,2),'features':(1,128)}
MAX_ROWS = 50000


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def timestamp(value):
    if isinstance(value,(int,float)) and not isinstance(value,bool):
        if not math.isfinite(value):raise ValueError('Non-finite source timestamp')
        return datetime.fromtimestamp(value/1000,timezone.utc).isoformat()
    return parse_time(value).astimezone(timezone.utc).isoformat()


class Investigation:
    def __init__(self, host, provider_id='epri-service-bus'):
        self.native = NativeBusContext(host)
        self.provider_id = provider_id
        config=host.catalog.settings
        self.source_fingerprint=digest({'provider':provider_id,'measurement':config.measurement.model_dump(mode='json'),
                                        'environment':config.data_environment})
        state=Path(os.getenv('DATA_GATEWAY_STATE_DIR',str(host.catalog.root/'runtime/gateway')))
        self.store=Store(state/'analysis',self.source_fingerprint)
        self.max_seconds=min(120,self.native.limits.max_query_seconds)
        self._model_config=deepcopy(config.service_bus_models)
        self._production_config=deepcopy(config.service_bus_measurements)
        self._query_config=deepcopy(config.service_bus_queries)
        self._model_root=state/'bus-model-catalog'/digest({'provider':provider_id})

    @property
    def models(self):
        if not hasattr(self, '_models'):
            from .model_sources import ModelSources
            self._models=ModelSources(self._model_config,self._model_root)
        return self._models

    @property
    def catalog_sync(self):
        if not hasattr(self,'_catalog_sync'):
            from .catalog_sync import CatalogSync
            self._catalog_sync=CatalogSync(self.models,self._model_root.parent.parent/'bus-catalog-sync'/digest({'provider':self.provider_id}))
        return self._catalog_sync

    def background_tick(self,can_access=lambda:True):
        return self.catalog_sync.advance(can_access=can_access)

    def manage_data(self,operation,arguments,source_access_allowed=lambda:True):
        if not isinstance(arguments,dict):raise ValueError('Catalog arguments must be an object')
        fields={'status':{'source'},'configure':{'source','policy'},'sync':{'source','target'},'pause':{'source','target'},
                'advance':{'source'},'children':{'source','organization_type','parent_id','limit','offset'},'browse':{'source','kind','table','query','limit','offset','object_code','service'}}
        if operation not in fields or set(arguments)-fields[operation]:raise ValueError('Unsupported catalog operation or arguments')
        source=arguments.get('source')
        if operation=='status':return {'sources':[self.catalog_sync.status(name) for name in ([source] if source else self._model_config)]}
        if source not in self._model_config:raise ValueError('Unknown configured model source')
        if operation in {'sync','advance'} and not source_access_allowed():raise ValueError('Provider is offline; source synchronization is paused')
        if operation=='configure':return self.catalog_sync.configure(source,arguments.get('policy',{}))
        if operation=='sync':return self.catalog_sync.request(source,arguments.get('target'))
        if operation=='pause':return self.catalog_sync.pause(source,arguments.get('target'))
        if operation=='advance':return self.catalog_sync.advance(source,can_access=source_access_allowed)
        if operation=='children':return self.find_bus_organizations(**arguments)
        kwargs={k:v for k,v in arguments.items() if k!='kind'};kind=arguments.get('kind','objects')
        if kind=='services':
            from .service_directory import TABLE
            if set(kwargs)-{'source','query','limit','offset'}:raise ValueError('Service directory accepts source, query, limit and offset')
            data=self.catalog_sync.services.search(table=TABLE,excluded=self.catalog_sync.status(source)['policy'].get('excluded_services',[]),**kwargs)
            return result('ok',data,provenance={'source_kind':'service_bus_interface_directory','source_accessed':False})
        selected=kwargs.pop('service',None)
        bound=None
        if selected is not None:
            if selected in self.catalog_sync.status(source)['policy'].get('excluded_services',[]):raise ValueError('Interface excluded from workbench view')
            bound=[t for t,b in self._model_config[source]['tables'].items() if b['service']==selected]
            observed={o['attributes']['INTERFACE'] for o in self.catalog_sync.services.search(source,limit=100,excluded=self.catalog_sync.status(source)['policy'].get('excluded_services',[]))['objects']}
            if not bound and selected not in observed:raise ValueError('Service not observed or configured in this source')
            if not bound:return result('ok',{'objects':[],'total':0,'next_offset':None,'tables':[],'source_accessed':False,'scope':'Selected interface has no configured gateway object bindings; this is not a source data absence claim'})
        if kind=='objects':
            if 'object_code' in kwargs:raise ValueError('Object search does not accept object_code')
            return self._model_operation('search',**kwargs,access_mode='auto' if source_access_allowed() else 'cache',**({'service':selected} if selected else {}))
        return self.search_bus_directory(kind=kind,**kwargs,bound_tables=bound,access_mode='auto' if source_access_allowed() else 'cache')

    @property
    def production(self):
        if not hasattr(self,'_production'):
            from .production_measurements import ProductionMeasurements
            self._production=ProductionMeasurements(self.models,self._production_config,self.store)
        return self._production

    def convert_bus_records_to_measurements(self, result_refs, mapping):
        from .record_series import convert
        return convert(self,result_refs,mapping)

    def accepts_source(self, fingerprint):
        """Accept only this instance's current legacy or configured production identities."""
        if fingerprint==self.source_fingerprint:return True
        if any(c.get('origin')=='production' and self.models.fingerprint(name)==fingerprint for name,c in self.models.sources.items()):return True
        try:
            return any(fingerprint==self.production.fingerprint(name) for name in getattr(self,'_production_config',{}))
        except (ValueError,TypeError,KeyError):
            return False

    def _artifact_source_allowed(self, source, metadata):
        if metadata.get('source_environment')=='test':return False
        if metadata.get('model_source_id')==source and metadata.get('model_source_fingerprint')==self.models.fingerprint(source):return True
        return any(metadata.get('source_fingerprint')==self.production.fingerprint(name) for name,route in getattr(self,'_production_config',{}).items() if route['source_id']==source)

    @property
    def production_exploration(self):
        if not hasattr(self,'_production_exploration'):
            from .production_exploration import ProductionExploration
            self._production_exploration=ProductionExploration(self.production,self.store)
        return self._production_exploration

    def _exploration_operation(self,operation,**kwargs):
        from .measurement import SourceError
        from .failure_guidance import failure
        try:return result('ok',getattr(self.production_exploration,operation)(**kwargs),provenance={'source_accessed':False,'source_kind':'production_exploration_ledger'})
        except SourceError as error:return failure('production_exploration_'+operation,error,kwargs)

    def plan_production_measurement_exploration(self,query_refs,budget=None):
        return self._exploration_operation('plan',query_refs=query_refs,budget=budget)

    def read_production_measurement_coverage(self,plan_ref,dataset_refs=None):
        return self._exploration_operation('coverage',plan_ref=plan_ref,dataset_refs=dataset_refs)

    @property
    def queries(self):
        if not hasattr(self,'_queries'):
            from .bus_query import BusQuery
            self._queries=BusQuery(self.models,self._query_config,self.store,source_validator=self._artifact_source_allowed)
        return self._queries

    def _query_operation(self, operation, **kwargs):
        from .measurement import SourceError
        from .failure_guidance import failure
        try:
            data=getattr(self.queries,operation)(**kwargs)
            incomplete=data.get('metadata',{}).get('complete') is False
            return result('partial' if incomplete else 'ok',data,provenance={'source_kind':'bus_autonomous_query',
                'source_accessed':data.get('source_accessed',False),'execution_location':data.get('execution_location',data.get('metadata',{}).get('execution_location'))})
        except SourceError as error:
            if operation=='execute' and error.reason=='source_protocol_error':
                plan=self.store.get(kwargs['query_ref'],'bus_query_plan')['data'];location=plan.get('execution_location','source')
                error.scope.update(stage=location+'_decode',source_accessed=location=='source',source_outcome='response_invalid')
            return failure('bus_query_'+operation,error,kwargs)
        except (ValueError,KeyError,TypeError) as error:
            return failure('bus_query_'+operation,error,kwargs,stage='prepare' if operation.startswith('prepare') else 'adapter_validation')

    def prepare_bus_query(self,source,tables,query,max_rows=200,execution='auto'):
        return self._query_operation('prepare_structured',source=source,tables=tables,query=query,max_rows=max_rows,execution=execution)

    def execute_bus_query(self,query_ref,page_index=1,page_size=100):
        return self._query_operation('execute',query_ref=query_ref,page_index=page_index,page_size=page_size,expected_mode='structured')

    def prepare_bus_readonly_sql(self,source,sql,tables,parameters=None,max_rows=200,execution='auto'):
        return self._query_operation('prepare_sql',source=source,sql=sql,tables=tables,parameters=parameters,max_rows=max_rows,execution=execution)

    def execute_bus_readonly_sql(self,query_ref,page_index=1,page_size=100):
        return self._query_operation('execute',query_ref=query_ref,page_index=page_index,page_size=page_size,expected_mode='sql')

    def _production_operation(self, operation, **kwargs):
        from .measurement import SourceError
        try:
            exploration_ref=kwargs.pop('exploration_ref',None)
            data=self.production_exploration.fetch(exploration_ref,**kwargs) if operation=='fetch' and exploration_ref else getattr(self.production,operation)(**kwargs)
            issues=data.get('metadata',{}).get('gaps',[])
            incomplete=data.get('metadata',{}).get('complete') is False
            return result('partial' if issues or incomplete else 'ok',data,
                gaps=[gap(item['reason'],item.get('evidence',item['reason'])) for item in issues],
                provenance={'source_kind':'production_service_bus_measurement','source_fingerprint':data.get('metadata',{}).get('source_fingerprint',data.get('source_fingerprint')),
                            'source_accessed':data.get('source_accessed',False),'automatic_fallback':False})
        except SourceError as error:
            from .failure_guidance import failure
            return failure('production_'+operation,error,kwargs)

    def discover_production_measurement_samples(self,route_id,limit=3):
        return self._production_operation('discover_samples',route_id=route_id,limit=limit)

    def discover_production_measurement_keys(self,route_id,object_id,start_time,end_time,metric_id=None,limit=5):
        return self._production_operation('discover_keys',route_id=route_id,object_id=object_id,start_time=start_time,end_time=end_time,metric_id=metric_id,limit=limit)

    def discover_production_measurements(self):return self._production_operation('discover')

    def prepare_production_measurement_query(self, route_id, object_id, metric_id, data_source_id, start_time, end_time, split_long_range=False, key_ref=None):
        return self._production_operation('prepare',route_id=route_id,object_id=object_id,metric_id=metric_id,data_source_id=data_source_id,start_time=start_time,end_time=end_time,split_long_range=split_long_range,key_ref=key_ref)

    def fetch_production_measurements(self,query_ref,dataset_ref=None,page_size=24,exploration_ref=None):
        return self._production_operation('fetch',query_ref=query_ref,dataset_ref=dataset_ref,page_size=page_size,exploration_ref=exploration_ref)

    def _model_operation(self, operation, **kwargs):
        from .measurement import SourceError
        try:
            if operation in {'search','search_directory','find_organizations'}:
                access_mode=kwargs.pop('access_mode','auto')
                if access_mode not in {'auto','source','cache'}:raise ValueError('Invalid directory access mode')
                kwargs['source_lookup']={'auto':True,'source':'force','cache':False}[access_mode]
            data=getattr(self.models,operation)(**kwargs)
            if operation in {'search','find_organizations','search_directory'}:
                sync=self.catalog_sync.status(kwargs['source']);lookup={item['table']:item for item in sync['targets']}
                for item in data.get('tables',[]):
                    if item['table'] in lookup:item['synchronization']=lookup[item['table']]
                data['catalog_sync']={'policy':sync['policy'],'freshness_semantics':sync['freshness_semantics']}
            elif operation=='discover':
                for name,item in data['sources'].items():item['catalog_sync']=self.catalog_sync.status(name)
            if operation=='search':
                applied=kwargs.get('filters') or []
                for row in data.get('objects',[]):
                    row['match_evidence']={'query':kwargs.get('query',''),'filters':applied,'basis':'source field equality and/or literal name/code substring; no relationship target type inferred','read_from':data['read_from']}
            relationship_gaps=data.pop('_gaps',[])
            if operation=='get_organization' and not data.get('found'):
                status='unavailable'
                relationship_gaps.append(gap('no_records','OrgModel returned no organization for the requested ID'))
            else:
                status='partial' if relationship_gaps else 'ok'
            return result(status,data,gaps=relationship_gaps,provenance={'source_kind':'service_bus_model','source_id':kwargs.get('source'),
                'source_accessed':data.get('source_accessed',False) or operation in {'query','refresh','refresh_directory','get_organization'}})
        except SourceError as error:
            from .failure_guidance import failure
            return failure('bus_model_'+operation,error,kwargs)

    def find_bus_organizations(self, source, query='', organization_type='dispatch', parent_id=None, limit=20, offset=0):
        return self._model_operation('find_organizations',source=source,query=query,organization_type=organization_type,parent_id=parent_id,limit=limit,offset=offset)

    def get_bus_organization(self, source, organization_id, organization_type='dispatch', include_parent=True):
        return self._model_operation('get_organization',source=source,organization_id=organization_id,organization_type=organization_type,include_parent=include_parent)

    def discover_bus_models(self):
        return self._model_operation('discover')

    def query_bus_model_records(self, source, table, columns=None, filters=None, page_index=1, page_size=50):
        return self._model_operation('query',source=source,table=table,columns=columns,filters=filters,page_index=page_index,page_size=page_size)

    def search_bus_catalog(self, source, query='', table=None, limit=20, offset=0, access_mode='auto', filters=None):
        return self._model_operation('search',source=source,query=query,table=table,limit=limit,offset=offset,access_mode=access_mode,filters=filters)

    def refresh_bus_catalog(self, source, table, max_pages=1, page_size=100, reset=False):
        return self._model_operation('refresh',source=source,table=table,max_pages=max_pages,page_size=page_size,reset=reset)

    def refresh_bus_directory(self, source, kind, max_pages=1, page_size=100, reset=False):
        return self._model_operation('refresh_directory',source=source,kind=kind,max_pages=max_pages,page_size=page_size,reset=reset)

    def search_bus_directory(self, source, kind, query='', table=None, limit=20, offset=0, object_code=None, metric_id=None, bound_tables=None, access_mode='auto'):
        response=self._model_operation('search_directory',source=source,kind=kind,query=query,table=table,limit=limit,offset=offset,object_code=object_code,metric_id=metric_id,access_mode=access_mode,**({'bound_tables':bound_tables} if bound_tables is not None else {}))
        data=response.get('data')
        if not isinstance(data,dict):return response
        policy=self._query_config.get(source,{})
        data['query_policy']={'configured':bool(policy),'enabled':policy.get('enabled',True) if policy else False,
            'max_rows':policy.get('max_rows',5000) if policy else None,'source_timeout_seconds':policy.get('timeout_seconds',20) if policy else None,
            'scope':'Source query connection and execution budgets only; no gateway table allowlist or denylist; source response determines actual readability'}
        if kind=='tables':
            configured=self._model_config.get(source,{}).get('tables',{})
            for item in data.get('objects',[]):
                name=item.get('attributes',{}).get('TABLE_NAME_ENG','');year=re.search(r'_(20\d\d)$',name)
                item['access']={'query_configured':bool(policy) and bool(policy.get('enabled',True)),
                    'model_binding_configured':name in configured,'partition_year':int(year[1]) if year else None,
                    'data_coverage_verified':False,'requires_prepare':True}
        return response

    def discover_measurement_services(self):
        response=self.native.discover_measurement_services()
        if isinstance(response.get('data'),dict):
            response['data']['metadata_discovery']={
                'mode':'confirmed_identifiers_or_authorized_catalog',
                'scope':'Use confirmed exact object, metric and source IDs; resolve unknown identifiers with authorized catalog tools when available. This provider does not query the database',
                'unit_confirmation_required':True}
            response['data']['data_scope']={
                'production_coverage':'unknown','latest_time_verified':False,
                'discovery_meaning':'Registered interfaces, not verified object coverage or data freshness',
                'empty_result_meaning':'No records under selected conditions; not proof of zero values or no production data',
                'completion_meaning':'All planned chunks processed without failures; not proof of sample coverage',
                'result_reuse':'Immutable evidence; reuse does not refresh source data'}
            response['data']['next_tools']=['prepare_measurement_query','plan_measurement_exploration',
                'fetch_measurements','assess_measurement_quality','calculate_measurement_features','prepare_measurement_features','read_measurement_result']
            response['data'].update(investigation={'operations':sorted(OPERATIONS),'max_dataset_rows':MAX_ROWS,
                'max_plan_steps':20,'task_execution':'explicit advance; no automatic source retry',
                'source_fingerprint':self.source_fingerprint},
                cache='Immutable bounded analysis artifacts; no full-history prebuild',
                workflow=['Use confirmed object/metric/source keys or resolve them with authorized catalog tools',
                          'Prepare and fetch; continue with dataset_ref until next_offset is null',
                          'Analyze artifact references; inspect quality and evidence before conclusions'])
        return response

    def query_measurement_history(self,service,method,request):
        return self.native.query_measurement_history(service,method,request)

    def query_measurement_batch(self,service,method,request,max_chunks=4,offset=0,plan_id=None):
        return self.native.query_measurement_batch(service,method,request,max_chunks,offset,plan_id)

    def _summary(self, ref):
        document=self.store.get(ref);data=document['data']
        metadata=deepcopy(data.get('metadata',{}))
        for field in ('gaps','pages','source_pages','requested_objects','empty_objects','objects_with_records'):
            if isinstance(metadata.get(field),list):
                metadata[field+'_count']=len(metadata[field])
                metadata[field]=metadata[field][:20]
        return {'result_ref':ref,'kind':document['kind'],'row_count':len(data.get('rows',[])),
                'metadata':metadata,'parents':document['parents'],
                'read_tool':'read_measurement_result'}

    def _saved(self,kind,data,parents=()):
        if len(data.get('rows',[]))>MAX_ROWS:raise ValueError('Artifact row budget exceeded')
        ref=self.store.put(kind,data,parents=list(parents))
        metadata=data.get('metadata',{})
        partial=bool(metadata.get('gaps')) or metadata.get('complete') is False
        return result('partial' if partial else 'ok',self._summary(ref),
                      provenance={'source_fingerprint':metadata.get('source_fingerprint',self.source_fingerprint),'algorithm_version':'bus-investigation/1'})

    def prepare_measurement_query(self,service,method,request,unit=None,unit_evidence=None):
        req=BatchRequest.model_validate(request).model_dump(exclude_none=True)
        if (unit is None)!=(unit_evidence is None) or (unit is not None and (not unit.strip() or not unit_evidence.strip())):
            raise ValueError('Unit requires a nonempty explicit unit_evidence; omission remains unknown')
        if len({o['sgDevId'] for o in req['ids']})!=len(req['ids']):
            raise ValueError('Each device ID must be unique within the query, including station-qualified IDs')
        chunks,plan_id=plan(self.native,service,method,req)
        estimate=None if 'Calculate' in service else sum(scan for _,scan in chunks)
        if estimate is not None and estimate>MAX_ROWS:
            raise ValueError('Query exceeds 50000 source samples; narrow scope or use separate bounded datasets')
        data={'service':service,'method':method,'request':req,'plan_id':plan_id,'total_chunks':len(chunks),
              'unit':unit,'unit_evidence':unit_evidence,'estimated_source_samples':estimate,
              'metadata':{'source_fingerprint':self.source_fingerprint,'source_environment':self.native.catalog.settings.measurement.source_environment,'live_source_verified':False,
                          'validation':'static adapter constraints only; live discovery occurs during fetch'}}
        ref=self.store.put('query',data)
        return result('ok',{'query_ref':ref,**data,'next_tool':'fetch_measurements'},
                      provenance={'source_access':{'status':'not_attempted'}})

    def plan_measurement_exploration(self,query_refs,max_requests=128):
        from .exploration import plan as exploration_plan
        if not isinstance(query_refs,list) or not 1<=len(query_refs)<=128:
            raise ValueError('1..128 query references required')
        queries=[dict(self.store.get(ref,'query')['data'],query_ref=ref) for ref in query_refs]
        data=exploration_plan(queries,{'max_requests':max_requests})
        ref=self.store.put('exploration_plan',data,parents=query_refs)
        return result('ok',{'plan_ref':ref,**data},provenance={'source_access':{'status':'not_attempted'}})

    def read_measurement_exploration_coverage(self,plan_ref,dataset_refs):
        from .exploration import coverage
        if not isinstance(dataset_refs,list) or len(dataset_refs)>128:
            raise ValueError('At most 128 dataset references required')
        data=self.store.get(plan_ref,'exploration_plan')['data']
        datasets=[dict(self.store.get(ref,'dataset')['data'],dataset_ref=ref) for ref in dataset_refs]
        if sum(len(d.get('rows',[])) for d in datasets)>MAX_ROWS:
            raise ValueError('Coverage input row budget exceeded')
        report=coverage(data,datasets)
        return result('ok',report,provenance={'source_access':{'status':'not_attempted'}})

    def fetch_measurements(self,query_ref,max_chunks=4,dataset_ref=None,*,deadline=None):
        query=self.store.get(query_ref,'query')['data']
        old=self.store.get(dataset_ref,'dataset')['data'] if dataset_ref else None
        if old and old['metadata'].get('query_ref')!=query_ref:raise ValueError('Dataset belongs to a different query')
        if old and old['metadata']['next_offset'] is None:
            status='partial' if old['metadata'].get('gaps') or not old['metadata'].get('complete') else 'ok'
            summary=self._summary(dataset_ref)
            summary.update(dataset_ref=dataset_ref,next_offset=None,failed_chunks=old['metadata'].get('failed_chunks',[]))
            return result(status,summary,provenance={'source_access':{'status':'not_attempted'}})
        offset=old['metadata']['next_offset'] if old else 0
        packet=query_batch(self.native,query['service'],query['method'],query['request'],max_chunks,offset,query['plan_id'],**({'deadline':deadline} if deadline is not None else {}))
        page=packet['data'];req=query['request'];feature='Calculate' in query['service']
        rows=deepcopy(old['rows']) if old else []
        metadata=deepcopy(old['metadata']) if old else {
            'source_fingerprint':self.source_fingerprint,'source_environment':self.native.catalog.settings.measurement.source_environment,'provider_id':self.provider_id,
            'query_ref':query_ref,'measurement_id':req['measType'],'source_id':req.get('dataSourceId'),
            'data_type':req['dataType'],'service':query['service'],'method':query['method'],
            'unit':query['unit'],'unit_evidence':query['unit_evidence'],
            'step_seconds':None if feature or req.get('interval')==101 else req['timeSpace']*60,
            'start_time':req['startTime'],'end_time':req['endTime'],'series_kind':'source_features' if feature else 'series',
            'requested_objects':[o['sgDevId'] for o in req['ids']], 'failed_chunks':[], 'empty_objects':[], 'gaps':[],
            'snapshot_consistency':'separate source requests; no transaction snapshot guarantee','pages':[]}
        objects_with_records = set(metadata.get('objects_with_records', []))
        objects_with_records.update(row['object_id'] for row in rows)
        for chunk in page['chunks']:
            response=chunk['result']
            for item in (response.get('data') or {}).get('objects',[]):
                oid=item['object']['sgDevId']
                if not item['records']:metadata['empty_objects'].append(oid)
                else:objects_with_records.add(oid)
                for raw in item['records']:
                    if feature:
                        rows.append({'object_id':oid,'raw':raw})
                        continue
                    try:at=timestamp(raw['time'])
                    except (ValueError,TypeError,KeyError,OverflowError,OSError):
                        metadata['gaps'].append({'reason':'invalid_source_time','object_id':oid,'chunk_index':chunk['index']})
                        continue
                    if not parse_time(req['startTime'])<=parse_time(at)<parse_time(req['endTime']):
                        metadata['gaps'].append({'reason':'outside_requested_window','object_id':oid,'time':at})
                        continue
                    value=raw.get('value')
                    try:
                        if isinstance(value,bool):raise ValueError('boolean')
                        value=float(value) if value is not None else None
                        if value is not None and not math.isfinite(value):value=None
                    except (ValueError,TypeError):value=None
                    valid=type(raw.get('isNull')) is int and raw['isNull']==1 and value is not None
                    rows.append({'object_id':oid,'time':at,'value':value,'valid':valid,'raw':raw})
            for issue in response.get('gaps',[]):
                if issue['reason']=='source_unit_not_provided' and query['unit_evidence']:continue
                metadata['gaps'].append({'reason':issue['reason'],'chunk_index':chunk['index']})
        metadata['failed_chunks'].extend(page['failed_chunks'])
        metadata['objects_with_records']=sorted(objects_with_records)
        metadata['empty_objects']=sorted(set(metadata['empty_objects']) - objects_with_records)
        metadata.update(next_offset=page['next_offset'],complete=page['plan_exhausted'] and not metadata['failed_chunks'])
        metadata['pages'].append({'offset':offset,'next_offset':page['next_offset'],'fetched_at':datetime.now(timezone.utc).isoformat(),
                                  'source_access':packet['provenance']['source_access']})
        # A discovery failure has no chunks but must remain visible in persisted evidence.
        if not page['chunks']:metadata['gaps'].extend({'reason':g['reason']} for g in packet.get('gaps',[]))
        saved=self._saved('dataset',{'rows':rows,'metadata':metadata},[query_ref]+([dataset_ref] if dataset_ref else []))
        saved['data'].update(dataset_ref=saved['data']['result_ref'],next_offset=page['next_offset'],
                             failed_chunks=metadata['failed_chunks'],source_status=packet['status'])
        saved['provenance']['source_access']=packet['provenance']['source_access']
        return saved

    def read_measurement_result(self,result_ref,offset=0,limit=100):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=500:
            raise ValueError('offset >=0 and 1<=limit<=500 required')
        doc=self.store.get(result_ref);data=doc['data'];rows=data.get('rows',[])
        return result('ok',{**self._summary(result_ref),'rows':rows[offset:offset+limit],
             'offset':offset,'next_offset':offset+limit if offset+limit<len(rows) else None,
             'definition':{k:v for k,v in data.items() if k not in {'rows','metadata','source_cells'}},
             **({'source_cells':data['source_cells'][offset:offset+limit]} if 'source_cells' in data else {})})

    def _analyze(self,operation,refs,options=None):
        from .analytics import run
        if operation not in OPERATIONS:raise ValueError('Unknown analysis operation')
        lo,hi=ARITY[operation]
        if not lo<=len(refs)<=hi:raise ValueError('Incorrect input reference count')
        docs=[];input_rows=0
        for ref in refs:
            doc=self.store.get(ref);input_rows+=len(doc['data'].get('rows',[]))
            if input_rows>MAX_ROWS:raise ValueError('Analysis input row budget exceeded; use checkpointed aggregation')
            docs.append(doc)
        row_kinds={'dataset','events','selection','analysis','matches'}
        expected=([row_kinds] if operation=='select' else [{'dataset'},row_kinds] if operation=='extract_windows'
                  else [{'dataset'} for _ in refs])
        if any(doc['kind'] not in kinds for doc,kinds in zip(docs,expected)):
            raise ValueError('Incorrect artifact kind for '+operation)
        options=options or {}
        if operation in {'derive','aggregate','compare_periods','features'}:
            from importlib import import_module
            module={'derive':'derived','aggregate':'aggregation','compare_periods':'periods','features':'features'}[operation]
            output=import_module('epri_service_bus.'+module).run([d['data'] for d in docs],options)
        else:
            output=run(operation,[d['data'] for d in docs],options)
        output.setdefault('metadata',{}).update(operation=operation,parameters=options,algorithm_version='bus-investigation/1')
        output['metadata'].setdefault('source_fingerprint',self.source_fingerprint)
        return self._saved(output.pop('kind'),output,refs)

    def align_measurements(self,dataset_refs,options=None):return self._analyze('align',dataset_refs,options)
    def summarize_measurements(self,dataset_ref,options=None):return self._analyze('summarize',[dataset_ref],options)
    def compare_measurements(self,dataset_ref,baseline_ref,options=None):return self._analyze('compare',[dataset_ref,baseline_ref],options)
    def detect_measurement_events(self,dataset_ref,options=None):return self._analyze('detect_events',[dataset_ref],options)
    def find_similar_windows(self,dataset_ref,candidate_ref,options=None):return self._analyze('find_similar',[dataset_ref,candidate_ref],options)
    def decompose_measurement_change(self,dataset_ref,baseline_ref,options=None):return self._analyze('decompose',[dataset_ref,baseline_ref],options)
    def assess_measurement_quality(self,dataset_ref,options=None):return self._analyze('quality',[dataset_ref],options)
    def select_measurement_results(self,result_ref,options=None):return self._analyze('select',[result_ref],options)
    def extract_measurement_windows(self,dataset_ref,event_ref,before_seconds=0,after_seconds=0):
        return self._analyze('extract_windows',[dataset_ref,event_ref],{'before_seconds':before_seconds,'after_seconds':after_seconds})

    def overview_measurements(self,dataset_ref,bucket_seconds):
        return self._analyze('overview',[dataset_ref],{'bucket_seconds':bucket_seconds})

    def profile_measurement_patterns(self,dataset_ref,window_points,stride=1,mode='shape',radius=0.25,
                                     max_candidates=128,max_work=2000000,max_representatives=12):
        return self._analyze('profile_patterns',[dataset_ref],{'window_points':window_points,'stride':stride,
            'mode':mode,'radius':radius,'max_candidates':max_candidates,'max_work':max_work,
            'max_representatives':max_representatives})

    def derive_measurements(self,dataset_refs,options):return self._analyze('derive',dataset_refs,options)
    def aggregate_measurements(self,dataset_refs,options):return self._analyze('aggregate',dataset_refs,options)
    def compare_measurement_periods(self,dataset_ref,baseline_ref,options):return self._analyze('compare_periods',[dataset_ref,baseline_ref],options)

    def calculate_measurement_features(self,dataset_refs,options):return self._analyze('features',dataset_refs,options)

    def prepare_measurement_features(self,dataset_refs,options,max_total_rows=1000000):
        from .feature_streaming import prepare
        return result('ok',prepare(self,dataset_refs,options,max_total_rows),provenance={'source_access':{'status':'not_attempted'}})

    def prepare_measurement_analysis(self,steps):
        if not isinstance(steps,list) or not 1<=len(steps)<=20:raise ValueError('Plan requires 1..20 steps')
        seen=set();validated=[]
        for step in steps:
            if not isinstance(step,dict) or set(step)-{'id','operation','inputs','options'}:raise ValueError('Unknown plan step fields')
            identifier=step.get('id');operation=step.get('operation');inputs=step.get('inputs')
            if not isinstance(identifier,str) or not re.fullmatch('[a-zA-Z][a-zA-Z0-9_]{0,47}',identifier) or identifier in seen:
                raise ValueError('Unique simple step id required')
            if operation not in OPERATIONS:raise ValueError('Operation is not on the analysis whitelist')
            lo,hi=ARITY[operation]
            if not isinstance(inputs,list) or not lo<=len(inputs)<=hi:raise ValueError('Invalid plan inputs')
            for ref in inputs:
                if not isinstance(ref,str):raise ValueError('Input must be an artifact ref or $earlier_step')
                if ref.startswith('$'):
                    if ref[1:] not in seen:raise ValueError('Forward/cyclic/unknown step reference')
                else:self.store.get(ref)
            if not isinstance(step.get('options',{}),dict):raise ValueError('Options must be an object')
            seen.add(identifier);validated.append(deepcopy(step))
        ref=self.store.put('plan',{'steps':validated,'metadata':{'operation_count':len(steps),
            'execution':'explicit bounded advances; no source calls','validation':'references and operation shape; data-dependent constraints checked at each step'}})
        return result('ok',{'plan_ref':ref,'steps':validated,'max_steps_per_advance':4})

    def prepare_measurement_aggregation(self,dataset_refs=None,options=None,max_total_rows=1000000,query_refs=None,max_source_requests=128):
        if (dataset_refs is None)==(query_refs is None):
            raise ValueError('Supply exactly one of dataset_refs or query_refs')
        if query_refs is not None:
            from .source_streaming import prepare
            data=prepare(self,query_refs,options,max_total_rows,max_source_requests)
        else:
            from .streaming import prepare
            data=prepare(self,dataset_refs,options,max_total_rows)
        return result('ok',data,provenance={'source_access':{'status':'not_attempted'}})

    def start_measurement_analysis(self,plan_ref):
        self.store.get(plan_ref,'plan')
        return result('ok',self.store.create_job(plan_ref))

    def get_measurement_analysis_job(self,job_ref):return result('ok',self.store.get_job(job_ref))
    def cancel_measurement_analysis(self,job_ref):return result('ok',self.store.cancel_job(job_ref))

    def advance_measurement_analysis(self,job_ref,max_steps=1):
        if type(max_steps) is not int or not 1<=max_steps<=4:raise ValueError('max_steps must be 1..4')
        with self.store.exclusive_job(job_ref):
            job=self.store.get_job(job_ref)
            if job['state'] in {'succeeded','failed','cancelled'}:return result('ok',job)
            plan=self.store.get(job['plan_ref'],'plan')['data']
            if plan.get('mode')=='feature_streaming':
                from .feature_streaming import advance
                return result('ok',advance(self,job,plan,max_steps))
            if plan.get('mode')=='source_streaming_aggregate':
                from .source_streaming import advance
                return result('ok',advance(self,job,plan,max_steps))
            if plan.get('mode')=='streaming_aggregate':
                from .streaming import advance
                return result('ok',advance(self,job,plan,max_steps))
            steps=plan['steps']
            self.store.update_job(job_ref,state='running')
            began=time.monotonic();outputs=dict(job['outputs']);index=job['next_step']
            try:
                for _ in range(max_steps):
                    if index>=len(steps) or time.monotonic()-began>=self.max_seconds:break
                    if self.store.get_job(job_ref)['state']=='cancelled':break
                    step=steps[index]
                    refs=[outputs[r[1:]] if r.startswith('$') else r for r in step['inputs']]
                    response=self._analyze(step['operation'],refs,step.get('options'))
                    outputs[step['id']]=response['data']['result_ref'];index+=1
                    self.store.update_job(job_ref,next_step=index,outputs=outputs)
                if self.store.get_job(job_ref)['state']!='cancelled':
                    self.store.update_job(job_ref,state='succeeded' if index==len(steps) else 'queued')
            except (ValueError,KeyError,TypeError) as exc:
                self.store.update_job(job_ref,state='failed',error={'step':steps[index]['id'],'message':str(exc)},next_step=index,outputs=outputs)
            except Exception:
                self.store.update_job(job_ref,state='failed',error={'step':steps[index]['id'],'message':'Internal execution failure; inspect diagnostics'},next_step=index,outputs=outputs)
                raise
            return result('ok',self.store.get_job(job_ref))
