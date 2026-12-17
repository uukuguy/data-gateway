import json,sys,tempfile,unittest
from pathlib import Path
from types import SimpleNamespace
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.bindings import source_record_candidates
class SourceBindingTests(unittest.TestCase):
 def setUp(self):
  self.calls=[];self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
  def call(req,timeout):
   self.calls.append(req);p=req['params'];table=p['tablenameeng']
   if table=='SG_META_TABLE':rows=[{'TABLE_NAME_ENG':{'value':'SG_CON_PWRGRID_H1_MEA_2026'}}]
   elif table=='SG_META_PROPERTY':rows=[{'PROPERTY_NAME_ENG':{'value':x}} for x in ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']]
   else:rows=[{k:{'value':v} for k,v in {'ID':'grid-fixture','MEAS_TYPE':'metric-fixture','DATASOURCE_ID':x,'CREATE_TIME':1781452800000}.items()} for x in ['source-a','source-b']]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(rows),'values':rows}})}
  self.service=SimpleNamespace(call=call,root=Path(self.tmp.name),fingerprint='fixture')
 def test_real_source_keys_do_not_require_a_previous_successful_rpc(self):
  r=source_record_candidates(self.service,'PwrgridConMeasure',['grid-fixture'],'metric-fixture','2026-06-15T00:00:00+08:00','2026-08-16T00:00:00+08:00')
  self.assertEqual({x['data_source_id'] for x in r['candidate_bindings']},{'source-a','source-b'});self.assertTrue(r['source_key_scan_complete']);self.assertEqual(len(self.calls),3)
  self.assertIn("ID IN ('grid-fixture')",self.calls[-1]['params']['sql']);self.assertIn("MEAS_TYPE='metric-fixture'",self.calls[-1]['params']['sql']);self.assertIn('formal_RPC_not_yet_verified',r['candidate_bindings'][0]['verification'])
 def test_metadata_keys_are_not_promoted_to_whole_window_numeric_coverage(self):
  r=source_record_candidates(self.service,'PwrgridConMeasure',['grid-fixture'],'metric-fixture','2026-06-15T00:30:00+08:00','2026-08-16T00:00:00+08:00')
  self.assertFalse(r['requested_window_coverage_verified']);self.assertEqual(r['requested_start_time'],'2026-06-15T00:30:00+08:00')
 def test_history_schema_check_uses_ttl_cache_across_lookups(self):
  from epri_national_dispatch_bus.operations import NationalBus
  bus_calls=[]
  def bus_call(req,timeout):
   bus_calls.append(req)
   return self.calls[0] if not bus_calls else self.service.call(req,timeout)
  bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name+'/bus','source_fingerprint':'fixture'},call=bus_call)
  svc=bus.measurements()
  source_record_candidates(svc,'PwrgridConMeasure',['grid-fixture'],'metric-fixture','2026-06-15T00:00:00+08:00','2026-06-16T00:00:00+08:00')
  first_count=len(bus_calls)
  self.assertEqual(first_count,3)
  source_record_candidates(svc,'PwrgridConMeasure',['grid-fixture'],'metric-fixture','2026-06-15T00:00:00+08:00','2026-06-16T00:00:00+08:00')
  self.assertEqual(len(bus_calls)-first_count,1)
