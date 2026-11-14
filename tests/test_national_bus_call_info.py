import json,sys,tempfile,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus,SOURCE_CALLS
from epri_national_dispatch_bus.source import BridgeError

class BusCallInfoTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.fail=None
  def source(req,timeout):
   if self.fail=='transport':raise BridgeError('source_timeout')
   if self.fail=='business':return {'success':True,'body':json.dumps({'code':'501','data':None})}
   table=req['params'].get('tablenameeng')
   if table=='SG_META_PROPERTY':rows=[{'PROPERTY_NAME_ENG':{'value':'ID'},'DATA_TYPE':{'value':'VC'}}]
   elif table=='SG_META_TABLE':rows=[{'TABLE_NAME_ENG':{'value':'TABLE_FIXTURE'}}]
   else:rows=[{'ID':{'value':'private-business-marker'}}]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(rows),'values':rows}})}
  self.bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name,'token_file':'private-token-path'},call=source)
 def capture(self,fn):
  counter=[0,[]];token=SOURCE_CALLS.set(counter)
  try:return fn(),counter
  finally:SOURCE_CALLS.reset(token)
 def test_call_details_identify_actual_service_and_result_without_payload_or_sql(self):
  _,c=self.capture(lambda:self.bus.search_directory('tables',query='private-filter-marker'))
  self.assertEqual(c[0],1);self.assertEqual(len(c[1]),1)
  info=c[1][0];self.assertEqual(info['service'],'dcloud.model.common.ConModel');self.assertEqual(info['method'],'getDataListBySQL');self.assertEqual(info['table'],'SG_META_TABLE');self.assertEqual(info['bus_response_code'],'200');self.assertEqual(info['returned_records'],1);self.assertTrue(info['bridge_response_received']);self.assertGreaterEqual(info['elapsed_ms'],0)
  encoded=json.dumps(info);self.assertNotIn('private-filter-marker',encoded);self.assertNotIn('private-token-path',encoded);self.assertNotIn('private-business-marker',encoded);self.assertNotIn('SELECT',encoded)
 def test_cache_hit_has_no_bus_call(self):
  self.bus.search_directory('tables');_,c=self.capture(lambda:self.bus.search_directory('tables'));self.assertEqual(c,[0,[]])
 def test_business_failure_is_distinct_from_transport_response(self):
  self.fail='business';c=[0,[]];token=SOURCE_CALLS.set(c)
  try:
   with self.assertRaises(BridgeError):self.bus.search_directory('tables')
  finally:SOURCE_CALLS.reset(token)
  self.assertEqual(c[1][0]['bus_response_code'],'501');self.assertEqual(c[1][0]['bus_result'],'declared_error');self.assertTrue(c[1][0]['bridge_response_received'])
 def test_transport_timeout_is_reported_without_claiming_remote_cancellation(self):
  self.fail='transport';c=[0,[]];token=SOURCE_CALLS.set(c)
  try:
   with self.assertRaises(BridgeError):self.bus.search_directory('tables')
  finally:SOURCE_CALLS.reset(token)
  self.assertFalse(c[1][0]['bridge_response_received']);self.assertEqual(c[1][0]['error_reason'],'source_timeout');self.assertEqual(c[1][0]['remote_execution'],'unknown')
 def test_job_cumulative_history_survives_status_and_read_without_requery(self):
  p=self.bus.prepare_records('TABLE_FIXTURE',['ID']);j=p['job_id']
  d,c=self.capture(lambda:self.bus.advance(j));self.assertEqual(c[0],1)
  info=d['service_bus_calls'];self.assertEqual(info['attempt_count'],1);self.assertEqual(info['observed_attempt_count'],1);self.assertTrue(info['history_complete']);self.assertEqual(info['scope'],'job_business_fetch')
  read,c=self.capture(lambda:self.bus.read(j));self.assertEqual(c,[0,[]]);self.assertEqual(read['service_bus_calls']['attempt_count'],1)
  other=NationalBus({'url':'http://fixture','state_path':self.tmp.name},call=self.bus.call);self.assertEqual(other.status(j)['service_bus_calls']['attempt_count'],1)
 def test_legacy_job_history_is_unknown_not_invented_zero_duration(self):
  j=self.bus.prepare_records('TABLE_FIXTURE',['ID'])['job_id']
  with self.bus.db() as db:db.execute('UPDATE jobs SET attempts=3 WHERE id=?',(j,))
  info=self.bus.status(j)['service_bus_calls'];self.assertEqual(info['attempt_count'],3);self.assertFalse(info['history_complete']);self.assertIsNone(info['observed_elapsed_ms'])
 def test_background_does_not_mutate_foreground_source_ledger(self):
  j=self.bus.prepare_records('TABLE_FIXTURE',['ID'])['job_id']
  _,c=self.capture(lambda:self.bus.advance(j,background=True))
  deadline=time.monotonic()+3
  while self.bus.status(j)['background_running'] and time.monotonic()<deadline:time.sleep(.01)
  self.assertEqual(c,[0,[]]);self.assertEqual(self.bus.status(j)['service_bus_calls']['attempt_count'],1)
 def test_truncating_detail_does_not_lose_total_counts(self):
  from epri_national_dispatch_bus.bus_observation import begin,finish,current_call
  details=[]
  for _ in range(25):
   item=begin({'service':'fixture','method':'read','params':{}},10,{})
   finish(item,.001,{'success':True,'body':{'code':200}});details.append(item)
  info=current_call([25,details]);self.assertEqual(info['attempt_count'],25);self.assertEqual(info['finished_count'],25);self.assertEqual(len(info['details']),10);self.assertTrue(info['details_truncated']);self.assertEqual(info['observed_elapsed_ms'],25)
 def test_observation_corruption_does_not_break_business_status(self):
  j=self.bus.prepare_records('TABLE_FIXTURE',['ID'])['job_id']
  with self.bus.db() as db:db.execute('INSERT INTO bus_call_jobs VALUES(?,?,?)',('records',j,'invalid json'))
  d=self.bus.status(j);self.assertEqual(d['state'],'queued');self.assertFalse(d['service_bus_calls']['history_complete'])
 def test_published_wrapper_reports_source_cache_and_failure(self):
  import asyncio
  from data_gateway.instance_context import InstanceContext
  from data_gateway.toolset_runtime import ToolsetRuntime
  root=Path(__file__).resolve().parents[1]
  config=Path(self.tmp.name)/'gateway.json'
  config.write_text(json.dumps({'toolset_sources':[str(p) for p in (root/'providers/epri-national-dispatch-bus/contracts').glob('*.json')],'tool_connections':{'epri-national-dispatch-bus':{**self.bus.config,'token_file':'fixture'}}}))
  context=InstanceContext.from_file(config);context._resources['epri-national-dispatch-bus']=self.bus
  runtime=ToolsetRuntime(context)
  async def run():
   reply=(await runtime.call('search_national_directory',{'kind':'tables','query':'wrapper-fixture'})).structuredContent
   self.assertEqual(reply['provenance']['service_bus_calls']['attempt_count'],1)
   cached=(await runtime.call('search_national_directory',{'kind':'tables','query':'wrapper-fixture'})).structuredContent
   self.assertEqual(cached['provenance']['service_bus_calls']['attempt_count'],0)
   self.fail='business'
   failure=(await runtime.call('search_national_directory',{'kind':'tables','query':'new-wrapper-fixture'})).structuredContent
   self.assertEqual(failure['status'],'error');self.assertEqual(failure['provenance']['service_bus_calls']['bus_declared_error_count'],1)
  asyncio.run(run())
