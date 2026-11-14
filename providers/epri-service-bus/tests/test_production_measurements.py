import json,tempfile,unittest
from pathlib import Path
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.production_measurements import ProductionMeasurements
from data_gateway.analysis_store import Store
from epri_service_bus.measurement import SourceError

CONFIG={'prod':{'host':'production.invalid','origin':'production','tables':{}}}
ROUTES={'grid2020':{'source_id':'prod','service':'dcloud.model.common.ConModel','table':'SG_CON_PWRGRID_H1_MEA_2020','timezone':'Asia/Shanghai','step_seconds':60,'slots':['V'+str(i).zfill(2) for i in range(60)],'semantics_evidence':'H1 directory and consecutive hourly source rows; slot offset inferred','semantics_confirmed':False}}
class Transport:
 def __init__(self):self.calls=[];self.fail=False;self.missing=False;self.attempts=0
 def _exchange(self,command,timeout=None):
  self.attempts+=1
  if self.fail:raise SourceError('source_timeout','offline')
  self.calls.append(command);req=json.loads(command.decode().split('.getDataListBySQL(')[1].split(')\r\n')[0]);index=req['pageIndex']
  row={'ID':{'value':'obj'},'MEAS_TYPE':{'value':'metric'},'DATASOURCE_ID':{'value':'agency'},'CREATE_TIME':{'value':f'2020-01-01 {index-1:02d}:00:00'}}
  row.update({f'V{i:02d}':{'value':float(i)} for i in range(60)})
  if self.missing:del row['V20']
  rows=[]
  for number in range((index-1)*req['pageSize'],min(index*req['pageSize'],2)):
   item=json.loads(json.dumps(row));item['CREATE_TIME']={'value':f'2020-01-01 {number:02d}:00:00'};rows.append(item)
  return json.dumps({'code':200,'data':{'count':2,'values':rows}}).encode()+b'\ndubbo>'
class ProductionTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name);self.transport=Transport();self.models=ModelSources(CONFIG,root,lambda c:self.transport);self.store=Store(root/'artifacts','shared-test-namespace');self.service=ProductionMeasurements(self.models,ROUTES,self.store)
 def prepare(self,**kwargs):return self.service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00',**kwargs)
 def test_prepare_offline_and_fetch_resumes_as_existing_analysis_dataset(self):
  p=self.prepare();self.assertEqual(self.transport.calls,[])
  first=self.service.fetch(p['query_ref'],page_size=1)
  self.assertEqual(first['row_count'],60);self.assertFalse(first['metadata']['complete'])
  second=self.service.fetch(p['query_ref'],dataset_ref=first['dataset_ref'],page_size=1)
  self.assertEqual(second['row_count'],120);self.assertTrue(second['metadata']['complete'])
  data=self.store.get(second['dataset_ref'],'dataset')['data'];self.assertEqual(data['rows'][60]['time'],'2020-01-01T01:00:00+08:00');self.assertEqual(data['metadata']['source_environment'],'production')
  self.assertTrue(data['metadata']['gaps']);self.assertIn('TO_CHAR',self.transport.calls[0].decode());self.assertNotIn('bigdata.measure',self.transport.calls[0].decode())
 def test_source_id_filter_and_sql_escaping(self):
  p=self.service.prepare('grid2020',"x'y",'metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  with self.assertRaises(SourceError):self.service.fetch(p['query_ref'],page_size=1)
  sql=self.transport.calls[-1].decode();self.assertIn("ID='x''y'",sql);self.assertIn("DATASOURCE_ID='agency'",sql)
 def test_failure_does_not_retry_or_lose_prior_dataset(self):
  p=self.prepare();first=self.service.fetch(p['query_ref'],page_size=1);self.transport.fail=True
  with self.assertRaises(SourceError):self.service.fetch(p['query_ref'],first['dataset_ref'],page_size=1)
  self.assertEqual(len(self.transport.calls),1);self.assertEqual(len(self.store.get(first['dataset_ref'],'dataset')['data']['rows']),60)
 def test_missing_slot_is_protocol_gap_not_silently_zero_filled(self):
  p=self.prepare();self.transport.missing=True
  with self.assertRaises(SourceError):self.service.fetch(p['query_ref'],page_size=1)
 def test_test_source_cannot_be_registered_as_production(self):
  config=json.loads(json.dumps(CONFIG));config['prod']['origin']='test'
  with self.assertRaises(ValueError):ProductionMeasurements(ModelSources(config,Path(self.temp.name)),ROUTES,self.store)
 def test_changed_route_cannot_reuse_prepared_query(self):
  p=self.prepare();routes=json.loads(json.dumps(ROUTES));routes['grid2020']['timezone']='UTC';changed=ProductionMeasurements(self.models,routes,self.store)
  with self.assertRaises(ValueError):changed.fetch(p['query_ref'])
 def test_over_budget_and_unzoned_window_rejected_offline(self):
  for start,end in [('2020-01-01','2020-01-02'),('2020-01-01T00:00:00+08:00','2020-03-01T00:00:00+08:00')]:
   with self.assertRaises(ValueError):self.service.prepare('grid2020','obj','metric','agency',start,end)
  self.assertEqual(self.transport.calls,[])

 def test_existing_analysis_preserves_production_identity(self):
  from epri_service_bus.investigation import Investigation
  p=self.prepare();first=self.service.fetch(p['query_ref'],page_size=1)
  second=self.service.fetch(p['query_ref'],first['dataset_ref'],page_size=1)
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='old-test-source'
  summary=analyst.summarize_measurements(second['dataset_ref'])
  self.assertEqual(summary['data']['metadata']['source_fingerprint'],p['source_fingerprint'])
  self.assertEqual(summary['provenance']['source_fingerprint'],p['source_fingerprint'])
  self.assertEqual(summary['data']['metadata']['source_environment'],'production')

 def test_engineering_conventions_and_metric_units_do_not_force_partial(self):
  routes=json.loads(json.dumps(ROUTES));r=routes['grid2020'];r['semantics_confirmed']=True;r['semantics_basis']='engineering_convention'
  r['metric_units']={'metric':{'unit':'MW','unit_evidence':'source metric name plus engineering power convention','unit_basis':'engineering_inference','metric_name':'active power'}}
  service=ProductionMeasurements(self.models,routes,self.store)
  p=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  first=service.fetch(p['query_ref'],page_size=1);last=service.fetch(p['query_ref'],first['dataset_ref'],page_size=1)
  self.assertEqual(last['metadata']['gaps'],[])
  self.assertEqual(last['metadata']['unit'],'MW')
  self.assertEqual(last['metadata']['unit_basis'],'engineering_inference')
  self.assertEqual(last['metadata']['source_quality_status'],'not_provided')
  other=service.prepare('grid2020','obj','other-metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  self.assertIsNone(other['effective_unit'])

 def test_production_artifacts_support_checkpointed_jobs_without_test_source(self):
  from epri_service_bus.investigation import Investigation
  routes=json.loads(json.dumps(ROUTES));routes['grid2020'].update(unit='MW',unit_evidence='explicit test fixture mapping',semantics_confirmed=True)
  service=ProductionMeasurements(self.models,routes,self.store);p=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  first=service.fetch(p['query_ref'],page_size=1);full=service.fetch(p['query_ref'],first['dataset_ref'],page_size=1)
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='old-test-source';analyst._models=self.models;analyst._production_config=routes;analyst.max_seconds=10
  plans=[analyst.prepare_measurement_aggregation(dataset_refs=[full['dataset_ref']],options={'group_map':{'obj':'group'},'mapping_evidence':'one actual source object','bucket_seconds':300}),analyst.prepare_measurement_features([full['dataset_ref']],{'mode':'rolling','window_seconds':300})]
  for plan in plans:
   job=analyst.start_measurement_analysis(plan['data']['plan_ref'])['data'];done=analyst.advance_measurement_analysis(job['job_ref'],1)['data']
   self.assertEqual(done['state'],'succeeded',done.get('error'))
   for ref in done['outputs'].values():
    self.assertEqual(self.store.get(ref)['data']['metadata']['source_fingerprint'],p['source_fingerprint'])
  routes['grid2020']['timezone']='UTC';changed=Investigation.__new__(Investigation);changed.source_fingerprint='old-test-source';changed._models=self.models;changed._production_config=routes;changed.store=self.store;changed.max_seconds=10
  with self.assertRaises(ValueError):changed.prepare_measurement_features([full['dataset_ref']],{'mode':'rolling','window_seconds':300})

 def test_production_query_references_can_drive_checkpoint_aggregation(self):
  from epri_service_bus.investigation import Investigation
  routes=json.loads(json.dumps(ROUTES));routes['grid2020'].update(unit='MW',unit_evidence='explicit fixture mapping',semantics_confirmed=True)
  service=ProductionMeasurements(self.models,routes,self.store);q=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='old-test-source';analyst._models=self.models;analyst._production_config=routes;analyst.max_seconds=10
  plan=analyst.prepare_measurement_aggregation(query_refs=[q['query_ref']],options={'group_map':{'obj':'group'},'mapping_evidence':'one source-returned object','bucket_seconds':300})['data']
  self.assertEqual(self.transport.calls,[])
  job=analyst.start_measurement_analysis(plan['plan_ref'])['data'];done=analyst.advance_measurement_analysis(job['job_ref'],1)['data']
  self.assertEqual(done['state'],'succeeded',done.get('error'))
  self.assertEqual(len(self.transport.calls),1)
  meta=self.store.get(done['outputs']['aggregate'])['data']['metadata'];self.assertEqual(meta['source_environment'],'production');self.assertEqual(meta['source_fingerprint'],q['source_fingerprint'])

 def test_source_job_failure_is_not_automatically_retried(self):
  from epri_service_bus.investigation import Investigation
  routes=json.loads(json.dumps(ROUTES));routes['grid2020'].update(unit='MW',unit_evidence='explicit fixture mapping',semantics_confirmed=True)
  service=ProductionMeasurements(self.models,routes,self.store);q=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='old-test-source';analyst._models=self.models;analyst._production_config=routes;analyst.max_seconds=10
  plan=analyst.prepare_measurement_aggregation(query_refs=[q['query_ref']],options={'group_map':{'obj':'group'},'mapping_evidence':'one source object','bucket_seconds':300})['data']
  job=analyst.start_measurement_analysis(plan['plan_ref'])['data'];self.transport.fail=True
  failed=analyst.advance_measurement_analysis(job['job_ref'])['data'];self.assertEqual(failed['state'],'failed')
  analyst.advance_measurement_analysis(job['job_ref']);self.assertEqual(self.transport.attempts,1)

 def test_production_source_plan_enforces_request_budget_before_network(self):
  from epri_service_bus.investigation import Investigation
  routes=json.loads(json.dumps(ROUTES));routes['grid2020'].update(unit='MW',unit_evidence='explicit fixture mapping',semantics_confirmed=True)
  service=ProductionMeasurements(self.models,routes,self.store);q=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-08T00:00:00+08:00')
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='old-test-source';analyst._models=self.models;analyst._production_config=routes;analyst.max_seconds=10
  with self.assertRaisesRegex(ValueError,'budget'):analyst.prepare_measurement_aggregation(query_refs=[q['query_ref']],options={'group_map':{'obj':'group'},'mapping_evidence':'one source object','bucket_seconds':300},max_source_requests=1)
  self.assertEqual(self.transport.attempts,0)

 def test_explicit_long_range_is_disjoint_and_prepared_offline(self):
  end='2020-09-01T00:00:00+08:00'
  data=self.service.prepare('grid2020','obj','metric','agency','2020-06-01T00:00:00+08:00',end,split_long_range=True)
  self.assertEqual(len(data['query_refs']),14)
  queries=[self.store.get(ref,'production_query')['data'] for ref in data['query_refs']]
  self.assertEqual(queries[-1]['end_time'],end)
  for left,right in zip(queries,queries[1:]):self.assertEqual(left['end_time'],right['start_time'])
  self.assertEqual(data['estimated_points'],92*1440)
  self.assertEqual(self.transport.attempts,0)
 def test_long_range_preflight_rejects_missing_year_before_saving(self):
  with self.assertRaisesRegex(ValueError,'year'):
   self.service.prepare('grid2020','obj','metric','agency','2020-12-30T00:00:00+08:00','2021-01-03T00:00:00+08:00',split_long_range=True)
  self.assertEqual(self.transport.attempts,0)
 def test_source_environment_is_explicit_not_inferred_from_production_origin(self):
  config=json.loads(json.dumps(CONFIG));config['prod']['data_environment']='historical_copy'
  models=ModelSources(config,Path(self.temp.name)/'historical',lambda c:self.transport)
  service=ProductionMeasurements(models,ROUTES,self.store)
  self.assertEqual(models.discover()['sources']['prod']['data_environment'],'historical_copy')
  route=service.discover()['routes']['grid2020']
  self.assertEqual(route['data_environment'],'historical_copy')
  self.assertEqual(route['origin'],'production')
  data=service.prepare('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')
  result=service.fetch(data['query_ref'])
  self.assertEqual(result['metadata']['data_environment'],'historical_copy')
 def test_season_range_has_separate_daily_source_budget(self):
  from epri_service_bus.investigation import Investigation
  routes=json.loads(json.dumps(ROUTES));routes['grid2020'].update(unit='MW',unit_evidence='fixture',semantics_confirmed=True)
  service=ProductionMeasurements(self.models,routes,self.store)
  data=service.prepare('grid2020','obj','metric','agency','2020-06-01T00:00:00+08:00','2020-09-01T00:00:00+08:00',split_long_range=True)
  analyst=Investigation.__new__(Investigation);analyst.store=self.store;analyst.source_fingerprint='fixture';analyst._models=self.models;analyst._production_config=routes;analyst.max_seconds=10
  options={'group_map':{'obj':'grid'},'mapping_evidence':'fixture','bucket_seconds':86400}
  with self.assertRaisesRegex(ValueError,'budget'):
   analyst.prepare_measurement_aggregation(query_refs=data['query_refs'],options=options,max_source_requests=14)
  plan=analyst.prepare_measurement_aggregation(query_refs=data['query_refs'],options=options,max_source_requests=92)['data']
  self.assertEqual(plan['source_chunks'],92)
  self.assertEqual(plan['estimated_source_samples'],132480)
  self.assertEqual(self.transport.attempts,0)
 def test_discover_keys_is_one_bounded_request_and_yields_exact_prepare_args(self):
  from unittest.mock import patch
  payload={'code':200,'data':{'count':1,'values':[{'ID':{'value':'obj'},'MEAS_TYPE':{'value':'metric'},'DATASOURCE_ID':{'value':'agency'},'CREATE_TIME':{'value':'2020-01-01 00:00:00'}}]}}
  with patch.object(self.transport,'_exchange',return_value=json.dumps(payload).encode()+b'\ndubbo>') as exchange:
   result=self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00',limit=5)
  self.assertEqual(exchange.call_count,1);self.assertLessEqual(exchange.call_args.kwargs['timeout'],5)
  self.assertTrue(result['source_accessed']);self.assertTrue(result['search_complete']);self.assertFalse(result['value_coverage_verified'])
  args=result['keys'][0]['prepare_arguments'];self.assertEqual(args['data_source_id'],'agency');self.assertEqual(args['metric_id'],'metric')
  self.assertIsNone(result['keys'][0]['unit'])
  self.assertIn("ID='obj'",exchange.call_args.args[0].decode())
 def test_discover_keys_refuses_unbounded_scope_before_source(self):
  for end,limit in [('2020-01-02T00:00:00+08:00',5),('2020-01-01T01:00:00+08:00',21)]:
   with self.assertRaises(ValueError):self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00',end,limit=limit)
  self.assertEqual(self.transport.attempts,0)
 def test_discover_keys_truncation_and_wrong_identity_are_not_complete_availability(self):
  from unittest.mock import patch
  payload={'code':200,'data':{'count':2,'values':[{'ID':'obj','MEAS_TYPE':'metric','DATASOURCE_ID':'agency','CREATE_TIME':'2020-01-01 00:00:00'}]}}
  with patch.object(self.transport,'_exchange',return_value=json.dumps(payload).encode()+b'\ndubbo>'):
   result=self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00',limit=1)
   self.assertFalse(result['search_complete']);self.assertTrue(result['gaps'])
  payload['data']['values'][0]['ID']='wrong'
  with patch.object(self.transport,'_exchange',return_value=json.dumps(payload).encode()+b'\ndubbo>'):
   with self.assertRaises(SourceError):self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00',limit=1)
 def test_key_discovery_source_empty_is_not_global_unavailability(self):
  from unittest.mock import patch
  with patch.object(self.transport,'_exchange',return_value=b'{"code":302}\ndubbo>'):
   result=self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00')
  self.assertEqual(result['keys'],[]);self.assertTrue(result['search_complete']);self.assertFalse(result['value_coverage_verified'])
 def test_key_discovery_bound_tool_exposes_exact_next_prepare(self):
  import asyncio
  from types import SimpleNamespace
  from unittest.mock import patch
  from data_gateway.contracts import Settings
  from epri_service_bus.investigation import Investigation
  from epri_service_bus import implementation as impl
  analyst=Investigation.__new__(Investigation);analyst._models=self.models;analyst._production_config=ROUTES;analyst._query_config={};analyst.store=self.store;analyst.source_fingerprint='fixture'
  host=SimpleNamespace(resource=lambda key,factory:analyst,catalog=SimpleNamespace(root=Path(self.temp.name),settings=Settings(service_bus_models=CONFIG,service_bus_measurements=ROUTES)))
  root=Path(__file__).resolve().parents[3];doc=json.loads((root/'src/data_gateway/assets/toolsets/defaults/epri_service_discovery.json').read_text())
  bindings=impl.load(host,doc);tool=bindings['epri_service_bus.implementation:discover_production_measurement_keys']
  payload={'code':200,'data':{'count':1,'values':[{'ID':'obj','MEAS_TYPE':'metric','DATASOURCE_ID':'agency','CREATE_TIME':'2020-01-01 00:00:00'}]}}
  with patch.object(self.transport,'_exchange',return_value=json.dumps(payload).encode()+b'\ndubbo>'):
   response=asyncio.run(tool.run({'route_id':'grid2020','object_id':'obj','start_time':'2020-01-01T00:00:00+08:00','end_time':'2020-01-01T01:00:00+08:00'}))
  self.assertEqual(response['status'],'ok',response)
  action=response['provenance']['next_actions'][0]
  self.assertEqual(action['tool'],'prepare_production_measurement_query');self.assertEqual(action['arguments']['data_source_id'],'agency')
 def test_prepare_checks_key_evidence_and_retains_parent_without_source_read(self):
  from unittest.mock import patch
  payload={'code':200,'data':{'count':1,'values':[{'ID':'obj','MEAS_TYPE':'metric','DATASOURCE_ID':'agency','CREATE_TIME':'2020-01-01 00:00:00'}]}}
  with patch.object(self.transport,'_exchange',return_value=json.dumps(payload).encode()+b'\ndubbo>'):
   keys=self.service.discover_keys('grid2020','obj','2020-01-01T00:00:00+08:00','2020-01-01T01:00:00+08:00')
  keyref=keys['result_ref'];args=keys['keys'][0]['prepare_arguments'];prepared=self.service.prepare(**args,key_ref=keyref)
  self.assertIn(keyref,self.store.get(prepared['query_ref'])['parents'])
  with self.assertRaises(ValueError):self.service.prepare(**{**args,'data_source_id':'not-observed'},key_ref=keyref)
  self.assertEqual(self.transport.attempts,0)
