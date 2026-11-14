import json,tempfile,unittest
from copy import deepcopy
from pathlib import Path
from test_production_measurements import CONFIG,ROUTES,Transport
from epri_service_bus.model_sources import ModelSources
from epri_service_bus.production_measurements import ProductionMeasurements
from epri_service_bus.production_exploration import ProductionExploration
from epri_service_bus.measurement import SourceError
from data_gateway.analysis_store import Store

class ProductionExplorationTests(unittest.TestCase):
 def setUp(self):
  self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);root=Path(self.temp.name)
  self.transport=Transport();self.store=Store(root/'store','production-test');self.models=ModelSources(CONFIG,root/'models',lambda c:self.transport)
  self.production=ProductionMeasurements(self.models,ROUTES,self.store);self.api=ProductionExploration(self.production,self.store)
 def query(self,start='2020-01-01T00:00:00+08:00',end='2020-01-01T02:00:00+08:00'):
  return self.production.prepare('grid2020','obj','metric','agency',start,end)['query_ref']
 def plan(self,refs=None,**budget):return self.api.plan(refs or [self.query()],{'page_size':1,'max_source_attempts':8,'max_estimated_points':1000,**budget})
 def test_plan_uses_known_window_and_cardinality_not_resolution_to_assert_overflow(self):
  q1=self.query(end='2020-01-01T00:10:00+08:00');q2=self.query(start='2020-01-01T01:00:00+08:00')
  p=self.plan([q1,q2]);self.assertEqual(p['expected_grid_points'],70);self.assertEqual(p['estimated_source_requests'],2);self.assertEqual(self.transport.calls,[])
  self.assertEqual(p['budget_scope'],'linked_production_fetch_attempts_only')
  with self.assertRaises(SourceError) as caught:self.plan([q1,q2],max_source_attempts=1)
  self.assertEqual(caught.exception.scope['estimated_source_requests'],2)
  with self.assertRaises(SourceError):self.plan([q1,q2],max_estimated_points=1)
 def test_duplicate_semantic_query_is_rejected_even_with_another_ref(self):
  q=self.query();copy=self.store.put('production_query',self.store.get(q)['data'])
  with self.assertRaises(ValueError):self.plan([q,copy])
 def test_linked_fetch_is_durable_and_resumes_one_cumulative_branch(self):
  q=self.query();p=self.plan([q]);first=self.api.fetch(p['plan_ref'],q,page_size=1)
  c=self.api.coverage(p['plan_ref']);self.assertEqual(c['queries'][0]['status'],'partial');self.assertEqual(c['queries'][0]['valid_points'],60)
  with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],q,page_size=1)
  second=self.api.fetch(p['plan_ref'],q,dataset_ref=first['dataset_ref'],page_size=1)
  c=self.api.coverage(p['plan_ref']);self.assertEqual(c['attempts_used'],2);self.assertEqual(c['queries'][0]['status'],'completed');self.assertEqual(c['queries'][0]['grid_coverage'],1)
  cached=self.api.fetch(p['plan_ref'],q,dataset_ref=second['dataset_ref'],page_size=1)
  self.assertFalse(cached['source_accessed']);self.assertEqual(self.api.coverage(p['plan_ref'])['attempts_used'],2)
  with self.assertRaises(ValueError):self.api.coverage(p['plan_ref'],[first['dataset_ref'],second['dataset_ref']])
 def test_failures_are_not_turned_into_unrequested_or_refunded(self):
  q=self.query();p=self.plan([q]);self.transport.fail=True
  with self.assertRaises(SourceError) as caught:self.api.fetch(p['plan_ref'],q,page_size=1)
  self.assertGreaterEqual(caught.exception.scope['elapsed_ms'],0);self.assertGreater(caught.exception.scope['timeout_seconds'],0)
  c=self.api.coverage(p['plan_ref']);self.assertEqual(c['queries'][0]['status'],'failed');self.assertEqual(c['attempts_used'],1)
  self.assertTrue(c['queries'][0]['attempts'][0]['reason']);self.assertFalse(c['automatic_retry'])
  with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],q,page_size=1)
  self.assertEqual(self.transport.attempts,1)
 def test_source_sampling_gaps_are_distinct_from_page_completion(self):
  q=self.query();p=self.plan([q],page_size=24)
  class Empty:
   def _exchange(self,*args,**kwargs):return json.dumps({'code':200,'data':{'count':0,'values':[]}}).encode()+b'\ndubbo>'
  self.models.transport_factory=lambda c:Empty();self.api.fetch(p['plan_ref'],q,page_size=24)
  row=self.api.coverage(p['plan_ref'])['queries'][0];self.assertEqual(row['status'],'completed_empty');self.assertEqual(row['grid_coverage'],0)
 def test_pending_attempt_is_visible_and_no_duplicate_call_is_sent(self):
  q=self.query();p=self.plan([q]);original=self.transport._exchange
  def inspect(*args,**kwargs):
   c=self.api.coverage(p['plan_ref']);self.assertEqual(c['queries'][0]['status'],'pending_or_interrupted')
   with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],q,page_size=1)
   return original(*args,**kwargs)
  self.transport._exchange=inspect;self.api.fetch(p['plan_ref'],q,page_size=1);self.assertEqual(self.transport.attempts,1)
 def test_foreign_query_or_dataset_and_page_size_mismatch_rejected_without_network(self):
  q=self.query();p=self.plan([q]);other=self.query(end='2020-01-01T01:00:00+08:00')
  with self.assertRaises(ValueError):self.api.fetch(p['plan_ref'],other,page_size=1)
  with self.assertRaises(ValueError):self.api.fetch(p['plan_ref'],q,page_size=2)
  bogus=self.store.put('dataset',{'rows':[],'metadata':{'source_environment':'test','production_query_ref':q}})
  with self.assertRaises(ValueError):self.api.coverage(p['plan_ref'],[bogus])
  self.assertEqual(self.transport.calls,[])
 def test_ledger_bytes_count_towards_store_quota(self):
  self.store.max_total_bytes=100
  with self.assertRaises(ValueError):self.store._write(self.store.path/('a'*64+'.exploration'),b'x'*90);self.store._write(self.store.path/('b'*64+'.exploration'),b'x'*90)
 def test_saved_result_reference_survives_ledger_commit_failure(self):
  q=self.query();p=self.plan([q]);original=self.api._finish
  def broken(*args,**kwargs):raise ValueError('storage budget exceeded')
  self.api._finish=broken
  with self.assertRaises(SourceError) as caught:self.api.fetch(p['plan_ref'],q,page_size=1)
  self.assertEqual(caught.exception.reason,'exploration_checkpoint_failed')
  ref=caught.exception.scope['available_result_refs'][0];self.assertEqual(len(self.store.get(ref,'dataset')['data']['rows']),60)
  self.api._finish=original
  self.assertEqual(self.api.coverage(p['plan_ref'])['queries'][0]['status'],'pending_or_interrupted')
 def test_completed_page_with_invalid_samples_reports_sampling_gap(self):
  q=self.query();p=self.plan([q],page_size=24)
  f=self.api.fetch(p['plan_ref'],q,page_size=24)
  data=deepcopy(self.store.get(f['dataset_ref'],'dataset')['data']);data['rows'][0].update(value=None,valid=False)
  ref=self.store.put('dataset',data)
  row=self.api.coverage(p['plan_ref'],[ref])['queries'][0]
  self.assertEqual(row['status'],'completed_with_gaps');self.assertEqual(row['on_grid_valid_points'],119);self.assertTrue(row['page_complete'])
 def test_real_bindings_publish_typed_plan_coverage_and_linked_fetch(self):
  import asyncio
  from jsonschema import Draft202012Validator
  from data_gateway.instance_context import InstanceContext
  from epri_service_bus import implementation as impl
  root=Path(self.temp.name);cfg=root/'gateway.json';cfg.write_text(json.dumps({'measurement':{'mode':'disabled'},'service_bus_models':CONFIG,'service_bus_measurements':ROUTES,'limits':{'cache_path':None}}))
  host=InstanceContext.from_file(cfg)
  source=Path(__file__).resolve().parents[3]/'src/data_gateway/assets/toolsets/defaults/epri_measurement_data.json'
  bindings=impl.load(host,json.loads(source.read_text()));service=host.resource('epri-service-bus',lambda:None);service.production.models.transport_factory=lambda c:self.transport
  q=service.prepare_production_measurement_query('grid2020','obj','metric','agency','2020-01-01T00:00:00+08:00','2020-01-01T02:00:00+08:00')['data']['query_ref']
  async def run():
   async def call(name,args):
    tool=bindings['epri_service_bus.implementation:'+name];response=await tool.run(args)
    Draft202012Validator(tool.fn_metadata.output_schema).validate(response)
    self.assertIn(response['status'],{'ok','partial'});return response
   p=await call('plan_production_measurement_exploration',{'query_refs':[q],'budget':{'page_size':1}})
   self.assertTrue(p['provenance']['next_actions']);ref=p['data']['plan_ref']
   f=await call('fetch_production_measurements',{'query_ref':q,'page_size':1,'exploration_ref':ref})
   self.assertEqual(f['data']['attempts_used'],1)
   coverage=await call('read_production_measurement_coverage',{'plan_ref':ref})
   self.assertEqual(coverage['data']['queries'][0]['status'],'partial')
  asyncio.run(run())
 def test_two_queries_share_attempt_quota_including_failure(self):
  a=self.query();b=self.query(start='2020-01-01T01:00:00+08:00',end='2020-01-01T03:00:00+08:00')
  p=self.plan([a,b],page_size=24,max_source_attempts=2)
  self.api.fetch(p['plan_ref'],a,page_size=24)
  # Fixture intentionally returns out-of-window rows for b; the failed attempt remains charged.
  with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],b,page_size=24)
  self.assertEqual(self.api.coverage(p['plan_ref'])['attempts_remaining'],0)
  with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],b,page_size=24)
  self.assertEqual(self.transport.attempts,2)
 def test_historical_coverage_remains_readable_after_mapping_change(self):
  q=self.query();p=self.plan([q]);self.api.fetch(p['plan_ref'],q,page_size=1)
  self.production.routes['grid2020']['unit']='MW'
  coverage=self.api.coverage(p['plan_ref'])
  self.assertFalse(coverage['queries'][0]['mapping_current']);self.assertEqual(coverage['queries'][0]['observed_points'],60)
  with self.assertRaises(ValueError):self.api.fetch(p['plan_ref'],q,page_size=1)
 def test_reusing_complete_dataset_is_visible_without_consuming_attempt(self):
  q=self.query();existing=self.production.fetch(q,page_size=24);p=self.plan([q],page_size=24)
  before=self.transport.attempts
  reused=self.api.fetch(p['plan_ref'],q,existing['dataset_ref'],page_size=24)
  coverage=self.api.coverage(p['plan_ref'])
  self.assertEqual(coverage['attempts_used'],0);self.assertEqual(coverage['queries'][0]['status'],'completed')
  self.assertFalse(reused['source_accessed']);self.assertEqual(self.transport.attempts,before)
 def test_recorded_connect_failure_does_not_recommend_other_queries_on_same_endpoint(self):
  from data_gateway.contracts import result
  from epri_service_bus.response_guidance import attach
  a=self.query();b=self.query(start='2020-01-01T01:00:00+08:00',end='2020-01-01T03:00:00+08:00');p=self.plan([a,b])
  def offline(*args,**kwargs):raise SourceError('source_timeout','connect timeout',transport_phase='connect',request_sent=False,source_endpoint='production.invalid:20880',source_accessed=False)
  self.transport._exchange=offline
  with self.assertRaises(SourceError):self.api.fetch(p['plan_ref'],a,page_size=1)
  coverage=self.api.coverage(p['plan_ref']);self.assertTrue(coverage['queries'][1]['blocked_by_recorded_connection_failure'])
  response=attach('read_production_measurement_coverage',{'plan_ref':p['plan_ref']},result('ok',coverage))
  self.assertFalse(any(action['tool']=='fetch_production_measurements' for action in response['provenance']['next_actions']))
