import json,tempfile,unittest
from pathlib import Path
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.bus_query import BusQuery
from data_gateway.analysis_store import Store

ORG='SG_ORG_DCC_B';MEAS='SG_DEV_GENERATOR_H1_MEA_2020'
CONFIG={'prod':{'host':'production.invalid','origin':'production','tables':{}}}
POLICY={'prod':{'service':'dcloud.model.common.ConModel','allowed_tables':[ORG,MEAS],'max_rows':1000}}
class Directory:
 def search(self,source,kind,table=None,limit=100,offset=0,**kwargs):
  columns=['ID','NAME','PARENT_ID','LEVEL'] if table==ORG else ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']+[f'V{i:02d}' for i in range(60)]
  return {'objects':[{'attributes':{'PROPERTY_NAME_ENG':c}} for c in columns[offset:offset+limit]],'next_offset':None,'tables':[{'complete':True}]}
class Transport:
 def __init__(self):self.calls=[]
 def _exchange(self,command,timeout=None):
  self.calls.append(command);r=json.loads(command.decode().split('.getDataListBySQL(')[1].split(')\r\n')[0])
  offset=(r['pageIndex']-1)*r['pageSize'];rows=[{'LEVEL':{'value':str(i)},'OBJECT_COUNT':{'value':2}} for i in range(offset,min(offset+r['pageSize'],3))]
  return json.dumps({'code':200,'data':{'count':3,'values':rows}}).encode()+b'\ndubbo>'
class QueryTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name);self.transport=Transport();self.models=ModelSources(CONFIG,root,lambda c:self.transport);self.store=Store(root/'artifacts','test');self.engine=BusQuery(self.models,POLICY,self.store,directory=Directory())
 def test_prepare_offline_grouping_and_execute_pages_as_result_references(self):
  p=self.engine.prepare_sql('prod','SELECT LEVEL,COUNT(*) AS OBJECT_COUNT FROM orgs GROUP BY LEVEL ORDER BY LEVEL',{'orgs':ORG},max_rows=10)
  self.assertEqual(self.transport.calls,[]);self.assertFalse(p['source_accessed'])
  a=self.engine.execute(p['query_ref'],page_size=2);b=self.engine.execute(p['query_ref'],page_index=2,page_size=2)
  self.assertEqual(a['next_page'],2);self.assertIsNone(b['next_page']);self.assertEqual(a['returned_rows'],2)
  self.assertEqual(self.store.get(a['result_ref'])['kind'],'records');self.assertIn('SG_DB:'+ORG,self.transport.calls[0].decode());self.assertNotIn('"SG_DB:',self.transport.calls[0].decode())
 def test_named_parameters_are_literals_and_support_apostrophes(self):
  p=self.engine.prepare_sql('prod','SELECT ID,NAME FROM orgs WHERE ID=:id',{'orgs':ORG},{'id':"x'y"})
  self.assertIn("'x''y'",p['compiled_sql'])
 def test_readonly_boundary_and_field_binding_before_network(self):
  cases=['DELETE FROM orgs','SELECT * INTO stolen FROM orgs','SELECT ID FROM orgs; DELETE FROM orgs','WITH Q AS (SELECT ID FROM orgs) SELECT * FROM Q','SELECT pg_sleep(3) FROM orgs','SELECT MISSING FROM orgs','SELECT * FROM external','SELECT ID FROM orgs FOR UPDATE']
  for sql in cases:
   with self.subTest(sql=sql),self.assertRaises(ValueError):self.engine.prepare_sql('prod',sql,{'orgs':ORG})
  self.assertEqual(self.transport.calls,[])
 def test_execute_sends_the_from_table_not_the_first_binding(self):
  sql=('SELECT z.ID FROM z JOIN a ON z.ID=a.ID WHERE z.ID=:id AND z.MEAS_TYPE=:metric '
       'AND z.DATASOURCE_ID=:source AND z.CREATE_TIME>=:start AND z.CREATE_TIME<:end')
  params={'id':'object','metric':'metric','source':'agency','start':'2020-01-01 00:00:00','end':'2020-01-01 03:00:00'}
  prepared=self.engine.prepare_sql('prod',sql,{'a':ORG,'z':MEAS},params)
  self.engine.execute(prepared['query_ref'])
  request=json.loads(self.transport.calls[0].decode().split('.getDataListBySQL(')[1].split(')\r\n')[0])
  self.assertEqual(request['tablenameeng'],MEAS)
 def test_bounded_join_subquery_window_allowed(self):
  for sql in ['SELECT C.ID,P.NAME FROM orgs C LEFT JOIN orgs P ON C.PARENT_ID=P.ID WHERE C.ID=:id','SELECT ID,ROW_NUMBER() OVER (ORDER BY ID) AS RN FROM orgs WHERE ID=:id','SELECT ID FROM (SELECT ID FROM orgs WHERE ID=:id) Q']:
   self.engine.prepare_sql('prod',sql,{'orgs':ORG},{'id':'source-id'})
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod','SELECT a.ID FROM orgs a CROSS JOIN orgs b',{'orgs':ORG})
 def test_structured_query_builds_same_backend(self):
  p=self.engine.prepare_structured('prod',{'o':ORG},{'from':'o','select':['o.LEVEL',{'aggregate':'count','column':'*','as':'OBJECT_COUNT'}],'group_by':['o.LEVEL'],'order_by':[{'column':'o.LEVEL'}]},10)
  self.assertEqual(p['mode'],'structured');self.engine.execute(p['query_ref'],expected_mode='structured')
  with self.assertRaises(ValueError):self.engine.execute(p['query_ref'],expected_mode='sql')
 def test_large_measurement_table_needs_identity_and_time_guards(self):
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod','SELECT AVG(V00) n FROM m',{'m':MEAS})
  sql='SELECT AVG(V00) n FROM m WHERE ID=:id AND MEAS_TYPE=:metric AND DATASOURCE_ID=:source AND CREATE_TIME>=:start AND CREATE_TIME<:end'
  params={'id':'object','metric':'metric','source':'agency','start':'2020-01-01 00:00:00','end':'2020-01-01 03:00:00'}
  p=self.engine.prepare_sql('prod',sql,{'m':MEAS},params);self.assertEqual(p['scan_budget']['estimated_points'],180)
  params['end']='2020-02-01 00:00:00'
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod',sql,{'m':MEAS},params)
 def test_or_does_not_bypass_large_table_guards(self):
  sql="SELECT V00 FROM m WHERE ID='x' AND MEAS_TYPE='m' AND DATASOURCE_ID='s' AND CREATE_TIME>='2020-01-01' AND CREATE_TIME<'2020-01-02' OR 1=1"
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod',sql,{'m':MEAS})
 def test_result_budget_and_source_changes_are_checked(self):
  p=self.engine.prepare_sql('prod','SELECT ID FROM orgs',{'orgs':ORG},max_rows=2)
  result=self.engine.execute(p['query_ref'],page_size=2);self.assertTrue(result['truncated']);self.assertIsNone(result['next_page'])
  with self.assertRaises(ValueError):self.engine.execute(p['query_ref'],page_index=2,page_size=2)
  changed=json.loads(json.dumps(POLICY));changed['prod']['service']='dcloud.model.common.OrgModel'
  with self.assertRaises(ValueError):BusQuery(self.models,changed,self.store,directory=Directory()).execute(p['query_ref'])
 def test_test_source_and_unknown_table_policy_rejected(self):
  config=json.loads(json.dumps(CONFIG));config['prod']['origin']='test'
  with self.assertRaises(ValueError):BusQuery(ModelSources(config,Path(self.temp.name)),POLICY,self.store,directory=Directory())
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod','SELECT ID FROM q',{'q':'SECRET;DROP TABLE X'})
 def test_gateway_execution_reuses_shared_readonly_engine_on_actual_artifacts(self):
  from data_gateway.readonly_query import ReadonlySQL
  from grid_database.database.readonly_sql import ReadonlySQL as DatabaseReadonlySQL
  self.assertIs(ReadonlySQL,DatabaseReadonlySQL)
  ref=self.store.put('dataset',{'rows':[{'object_id':'o','time':'2020-01-01T00:00:00+08:00','value':2.0,'valid':True},{'object_id':'o','time':'2020-01-01T00:01:00+08:00','value':4.0,'valid':True}],'metadata':{'source_environment':'production','model_source_id':'prod','source_fingerprint':'actual-production'}})
  sql='WITH Q AS (SELECT object_id,value FROM samples) SELECT object_id,SUM(value) AS total,COUNT(*) AS n FROM Q GROUP BY object_id'
  p=self.engine.prepare_sql('prod',sql,{'samples':'artifact:'+ref},execution='gateway')
  self.assertEqual(p['execution_location'],'gateway');self.assertEqual(p['execution_plan']['kind'],'sqlite_explain_query_plan')
  result=self.engine.execute(p['query_ref']);data=self.store.get(result['result_ref'])['data'];self.assertEqual(data['rows'][0]['total'],6.0)
  self.assertEqual(result['metadata']['execution_location'],'gateway');self.assertEqual(self.transport.calls,[])
 def test_gateway_artifact_windows_and_test_source_rejection(self):
  ref=self.store.put('records',{'rows':[{'ID':'a','VALUE':1},{'ID':'b','VALUE':2}],'metadata':{'source_environment':'production','model_source_id':'prod'}})
  p=self.engine.prepare_sql('prod','SELECT ID,ROW_NUMBER() OVER (ORDER BY ID) AS RN FROM items',{'items':'artifact:'+ref},execution='auto')
  self.assertEqual(p['execution_location'],'gateway');self.engine.execute(p['query_ref'])
  bad=self.store.put('dataset',{'rows':[{'value':1}],'metadata':{'source_environment':'test'}})
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod','SELECT value FROM items',{'items':'artifact:'+bad},execution='gateway')
 def test_gateway_artifact_bindings_never_load_unbounded_source_tables(self):
  with self.assertRaises(ValueError):self.engine.prepare_sql('prod','SELECT ID FROM orgs',{'orgs':ORG},execution='gateway')
 def test_failure_returns_stage_budget_and_actionable_corrections(self):
  from epri_service_bus.investigation import Investigation
  from epri_service_bus.measurement import SourceError
  p=self.engine.prepare_sql('prod','SELECT ID FROM orgs',{'orgs':ORG})
  class Timeout:
   def _exchange(self,*args,**kwargs):raise SourceError('source_timeout','bounded timeout')
  self.models.transport_factory=lambda c:Timeout()
  service=Investigation.__new__(Investigation);service._queries=self.engine;service.store=self.store
  response=service.execute_bus_readonly_sql(p['query_ref'])
  self.assertEqual(response['status'],'error');d=response['provenance']['execution_diagnostics']
  self.assertEqual(d['stage'],'source_execute');self.assertEqual(d['source_outcome'],'unknown');self.assertFalse(d['remote_cancellation_confirmed'])
  self.assertTrue(d['recommendations']);self.assertGreater(d['timeout_seconds'],0);self.assertEqual(d['query_ref'],p['query_ref'])
 def test_source_business_error_preserves_code_and_message(self):
  from epri_service_bus.investigation import Investigation
  class Rejected:
   def _exchange(self,*args,**kwargs):return json.dumps({'code':501,'message':'DB operation failed','data':{}}).encode()+b'\ndubbo>'
  self.models.transport_factory=lambda c:Rejected();p=self.engine.prepare_sql('prod','SELECT ID FROM orgs',{'orgs':ORG})
  service=Investigation.__new__(Investigation);service._queries=self.engine;service.store=self.store
  d=service.execute_bus_readonly_sql(p['query_ref'])['provenance']['execution_diagnostics']
  self.assertEqual(d['source_code'],501);self.assertEqual(d['source_message'],'DB operation failed');self.assertEqual(d['stage'],'source_response')
 def test_gateway_tables_order_is_stable_between_prepare_and_execute(self):
  a=self.store.put('records',{'rows':[{'ID':'a','V':1}],'metadata':{'source_environment':'production','model_source_id':'prod'}})
  b=self.store.put('records',{'rows':[{'ID':'a','N':'name'}],'metadata':{'source_environment':'production','model_source_id':'prod'}})
  p=self.engine.prepare_sql('prod','SELECT x.ID,y.N FROM x JOIN y ON x.ID=y.ID',{'y':'artifact:'+b,'x':'artifact:'+a},execution='gateway')
  rows=self.store.get(self.engine.execute(p['query_ref'])['result_ref'])['data']['rows'];self.assertEqual(rows,[{'ID':'a','N':'name'}])

 def test_failure_guidance_does_not_claim_unobserved_results_or_cancellation(self):
  from epri_service_bus.failure_guidance import failure
  from epri_service_bus.measurement import SourceError
  response=failure('execute_bus_query',SourceError('source_timeout','timeout',stage='source_execute',source_accessed=True))
  diagnostic=response['provenance']['execution_diagnostics']
  self.assertEqual(diagnostic['result_state'],'unknown')
  self.assertFalse(diagnostic['remote_cancellation_confirmed'])
  self.assertFalse(diagnostic['automatic_retry'])
  self.assertEqual(diagnostic['reason'],'source_timeout')
  self.assertEqual(diagnostic['message'],'timeout')
  self.assertEqual(response['gaps'][0]['scope']['diagnostics'],diagnostic)
 def test_failure_guidance_preserves_reusable_partial_result_references(self):
  from epri_service_bus.failure_guidance import failure
  from epri_service_bus.measurement import SourceError
  d=failure('execute_bus_query',SourceError('source_timeout','timeout',result_ref='saved-page',result_state='partial'))['provenance']['execution_diagnostics']
  self.assertEqual(d['result_ref'],'saved-page');self.assertEqual(d['result_state'],'partial')
 def test_parenthesized_scope_and_fractional_time_are_preserved(self):
  sql="SELECT ID FROM m WHERE (ID='a' AND MEAS_TYPE='p' AND DATASOURCE_ID='d') AND (CREATE_TIME>='2020-01-01T00:00:00.500+08:00' AND CREATE_TIME<'2020-01-01T01:00:00.500+08:00')"
  plan=self.engine.prepare_sql('prod',sql,{'m':MEAS})
  self.assertIn('00:00:00.500000',plan['compiled_sql'])
 def test_structured_null_is_explicit_null_predicate(self):
  plan=self.engine.prepare_structured('prod',{'o':ORG},{'from':'o','select':['ID'],'where':[{'column':'PARENT_ID','op':'eq','value':None}]})
  self.assertIn('IS NULL',plan['compiled_sql'])
 def test_empty_code_does_not_hide_value_in_aggregate_cells(self):
  class Aggregate:
   def _exchange(self,*args,**kwargs):return json.dumps({'code':200,'data':{'count':1,'values':[{'N':{'code':'','value':3}}]}}).encode()+b'\ndubbo>'
  self.models.transport_factory=lambda c:Aggregate()
  plan=self.engine.prepare_sql('prod','SELECT COUNT(*) AS N FROM o',{'o':ORG})
  rows=self.store.get(self.engine.execute(plan['query_ref'])['result_ref'])['data']['rows']
  self.assertEqual(rows,[{'N':3}])
 def test_transport_connect_evidence_is_not_overwritten_by_query_wrapper(self):
  from epri_service_bus.measurement import SourceError
  class Offline:
   def _exchange(self,*args,**kwargs):raise SourceError('source_timeout','connect timeout',stage='source_connect',source_accessed=False,source_outcome='not_attempted',transport_phase='connect',request_sent=False)
  self.models.transport_factory=lambda c:Offline();p=self.engine.prepare_sql('prod','SELECT ID FROM orgs',{'orgs':ORG})
  with self.assertRaises(SourceError) as caught:self.engine.execute(p['query_ref'])
  self.assertFalse(caught.exception.scope['source_accessed']);self.assertEqual(caught.exception.scope['stage'],'source_connect')

 def test_query_is_open_without_a_table_allowlist(self):
  engine=BusQuery(self.models,{'prod':{'service':'dcloud.model.common.ConModel','max_rows':1000}},self.store,directory=Directory())
  plan=engine.prepare_structured('prod',{'t':'SG_EXTRA_B'},{'from':'t','select':['t.ID']},max_rows=1)
  self.assertIn('SG_DB:SG_EXTRA_B',plan['compiled_sql'])
 def test_legacy_allowlist_cannot_block_other_tables(self):
  plan=self.engine.prepare_structured('prod',{'t':'SG_EXTRA_B'},{'from':'t','select':['t.ID']},max_rows=1)
  self.assertIn('SG_DB:SG_EXTRA_B',plan['compiled_sql'])
 def test_legacy_allowlist_logs_explicit_warning(self):
  with self.assertLogs('data_gateway',level='WARNING') as captured:
   BusQuery(self.models,POLICY,self.store,directory=Directory())
  self.assertTrue(any('allowed_tables' in msg for msg in captured.output))
