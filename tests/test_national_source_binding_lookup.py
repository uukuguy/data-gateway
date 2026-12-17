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

 def test_batch_source_record_candidates_uses_single_sql_in_query(self):
  from epri_national_dispatch_bus.bindings import source_record_candidates_batch
  calls=[]
  def call(req,timeout):
   calls.append(req);p=req['params'];table=p['tablenameeng']
   if table=='SG_META_TABLE':rows=[{'TABLE_NAME_ENG':{'value':'SG_CON_PWRGRID_H1_MEA_2026'}}]
   elif table=='SG_META_PROPERTY':rows=[{'PROPERTY_NAME_ENG':{'value':x}} for x in ['ID','MEAS_TYPE','DATASOURCE_ID','CREATE_TIME']]
   else:rows=[
    {'ID':{'value':'grid-fixture'},'MEAS_TYPE':{'value':'m1'},'DATASOURCE_ID':{'value':'source-a'},'CREATE_TIME':{'value':1781452800000}},
    {'ID':{'value':'grid-fixture'},'MEAS_TYPE':{'value':'m2'},'DATASOURCE_ID':{'value':'source-b'},'CREATE_TIME':{'value':1781452800000}},
   ]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(rows),'values':rows}})}
  svc=SimpleNamespace(call=call,root=Path(self.tmp.name),fingerprint='fixture')
  r=source_record_candidates_batch(svc,'PwrgridConMeasure',['grid-fixture'],['m1','m2'],'2026-06-15T00:00:00+08:00','2026-06-16T00:00:00+08:00')
  self.assertEqual(len(calls),3)
  self.assertIn("MEAS_TYPE IN ('m1','m2')",calls[-1]['params']['sql'])
  self.assertEqual([x['data_source_id'] for x in r['m1']['candidate_bindings']],['source-a'])
  self.assertEqual([x['data_source_id'] for x in r['m2']['candidate_bindings']],['source-b'])

 def test_observed_bindings_backfills_legacy_shards_without_evidence_sha256(self):
  from unittest.mock import patch
  from epri_national_dispatch_bus.bindings import observed_bindings
  import epri_national_dispatch_bus.measurements as meas_mod
  from epri_national_dispatch_bus.operations import NationalBus
  def call(req,timeout):
   if req['method']=='getDataListBySQL':
    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'MEAS_ID':{'value':'m1'},'NAME_CHN':{'value':'Fixture M1'},'DESCR':{'value':''}}]}})}
   p=req['params'];rows=[{'time':p['startTime'],'value':1,'isNull':1,'collectTime':'2026-06-15 00:00:00'}]
   return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'grid-fixture'}):rows}}}
  bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name+'/legacy-bus','source_fingerprint':'fixture'},call=call)
  svc=bus.measurements()
  job=svc.prepare('PwrgridConMeasure',['grid-fixture'],'m1','src-legacy','2026-06-15T00:00:00+08:00','2026-06-15T00:02:00+08:00')['job_id']
  svc.fetch(job)
  with svc.engine._db() as db:
   db.execute("UPDATE shards SET evidence_id='', evidence_sha256='' WHERE job=?",(job,))
   db.execute("DELETE FROM shard_bindings WHERE job=?",(job,))
  shard_file=next((svc.root/'source-pages'/job).glob('0-*.json'))
  shard_file.rename(shard_file.with_name('0.json'))
  r1=observed_bindings(svc,'PwrgridConMeasure',['grid-fixture'],'m1')
  self.assertEqual(r1['binding_status'],'unique_observed')
  with svc.engine._db() as db:
   cnt=db.execute("SELECT count(*) FROM shard_bindings WHERE job=?",(job,)).fetchone()[0]
  self.assertEqual(cnt,1)
  with patch.object(meas_mod,'normalize_measurements',wraps=meas_mod.normalize_measurements) as norm:
   r2=observed_bindings(svc,'PwrgridConMeasure',['grid-fixture'],'m1')
  self.assertEqual(r2['binding_status'],'unique_observed')
  self.assertEqual(norm.call_count,0)

 def test_observed_bindings_stops_early_when_max_evidence_per_source_reached(self):
  from epri_national_dispatch_bus.bindings import observed_bindings
  from epri_national_dispatch_bus.operations import NationalBus
  def call(req,timeout):
   if req['method']=='getDataListBySQL':
    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'MEAS_ID':{'value':'m-cap'},'NAME_CHN':{'value':'Fixture Cap'},'DESCR':{'value':''}}]}})}
   p=req['params'];rows=[{'time':p['startTime'],'value':1,'isNull':1,'collectTime':'2026-06-15 00:00:00'}]
   return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'grid-fixture'}):rows}}}
  bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name+'/cap-bus','source_fingerprint':'fixture'},call=call)
  svc=bus.measurements()
  job=svc.prepare('PwrgridConMeasure',['grid-fixture'],'m-cap','src-cap','2026-06-15T00:00:00+08:00','2026-06-16T00:00:00+08:00')['job_id']
  svc.fetch(job)
  capped=observed_bindings(svc,'PwrgridConMeasure',['grid-fixture'],'m-cap',max_pages=16,max_evidence_per_source=2)
  self.assertEqual(capped['binding_status'],'unique_observed')
  self.assertEqual(capped['evidence_pages_examined'],2)
  self.assertEqual(len(capped['verified_bindings'][0]['evidence']),2)
  full=observed_bindings(svc,'PwrgridConMeasure',['grid-fixture'],'m-cap')
  self.assertEqual(full['evidence_pages_examined'],4)
