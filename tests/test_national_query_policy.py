import sys,tempfile,json,threading,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus

class QueryPolicyTests(unittest.TestCase):
 def test_semantic_classes_have_different_bounded_deadlines(self):
  from epri_national_dispatch_bus.record_execution import execution_policy
  for table,aggregate,kind,seconds in [('SG_META_TABLE',False,'metadata',10),('SG_CON_PWRGRID_B',False,'model_detail',30),('SG_CON_PWRGRID_H1_MEA_2021',False,'history_detail',60),('SG_CON_PWRGRID_B',True,'aggregate',60),('SG_CON_PWRGRID_H1_MEA_2021',True,'historical_aggregate',120)]:
   with self.subTest(kind=kind):
    p=execution_policy({},table,aggregate);self.assertEqual((p['query_class'],p['source_timeout_seconds']),(kind,seconds));self.assertGreaterEqual(p['max_total_source_seconds'],seconds)
 def test_configuration_is_bounded_and_unknown_class_cannot_bypass_it(self):
  from epri_national_dispatch_bus.record_execution import execution_policy
  self.assertEqual(execution_policy({'query_policy':{'aggregate':{'source_timeout_seconds':45}}},'SG_CON_X_B',True)['source_timeout_seconds'],45)
  for value in [0,121,True,float('inf')]:
   with self.assertRaises(ValueError):execution_policy({'query_policy':{'aggregate':{'source_timeout_seconds':value}}},'SG_CON_X_B',True)
 def test_background_returns_while_source_waits_and_does_not_duplicate_launch(self):
  entered=threading.Event();release=threading.Event();calls=[]
  def call(req,timeout):
   if req['params']['tablenameeng']=='SG_META_PROPERTY':return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'PROPERTY_NAME_ENG':{'value':'ID'}}]}})}
   calls.append(timeout);entered.set();release.wait(2)
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'ID':{'value':'fixture'}}]}})}
  with tempfile.TemporaryDirectory() as directory:
   bus=NationalBus({'url':'http://fixture','state_path':directory},call=call)
   job=bus.prepare_records('SG_CON_PWRGRID_H1_MEA_2021',['ID'])['job_id']
   try:
    result=bus.advance(job,background=True);self.assertTrue(entered.wait(1));self.assertTrue(result['background_running'])
    bus.advance(job,background=True);self.assertEqual(len(calls),1);self.assertGreater(calls[0],55)
   finally:
    release.set()
    for worker in list(bus._record_workers.values()):worker.join(2)
   self.assertEqual(bus.status(job)['state'],'succeeded')

class DurableBudgetTests(unittest.TestCase):
 def make_bus(self,directory,call):return NationalBus({'url':'http://fixture','state_path':directory,'query_policy':{'model_detail':{'source_timeout_seconds':5,'max_total_source_seconds':5}}},call=call)
 def test_interrupted_running_job_is_held_and_not_retried(self):
  with tempfile.TemporaryDirectory() as directory:
   bus=NationalBus({'url':'http://fixture','state_path':directory},call=lambda *a:None)
   # A zero-column count needs no definition request.
   j=bus.prepare_records('SG_CON_X_B',[],aggregates=[{'function':'count','column':'*','alias':'N'}])['job_id']
   with bus.db() as db:db.execute("UPDATE jobs SET state='running',attempts=1 WHERE id=?",(j,))
   recovered=NationalBus(bus.config,call=lambda *a:self.fail('must not retry unknown source outcome'))
   self.assertEqual(recovered.status(j)['state'],'failed')
   self.assertEqual(recovered.status(j)['error']['reason'],'process_interrupted_outcome_unknown')
   self.assertEqual(recovered.status(j)['elapsed_source_seconds'],60)
   recovered.advance(j,background=True);self.assertFalse(recovered.status(j)['background_running'])
 def test_consumed_total_budget_survives_restart_and_prevents_new_call(self):
  with tempfile.TemporaryDirectory() as directory:
   bus=NationalBus({'url':'http://fixture','state_path':directory},call=lambda *a:None)
   j=bus.prepare_records('SG_CON_X_B',[],aggregates=[{'function':'count','column':'*','alias':'N'}])['job_id']
   with bus.db() as db:db.execute('UPDATE jobs SET elapsed_source_seconds=900 WHERE id=?',(j,))
   recovered=NationalBus(bus.config,call=lambda *a:self.fail('must not spend an exhausted budget'))
   result=recovered.advance(j);self.assertEqual(result['state'],'budget_exhausted');self.assertEqual(result['source_calls'],0)
 def test_recovery_does_not_touch_a_live_locked_job(self):
  import fcntl
  with tempfile.TemporaryDirectory() as directory:
   bus=NationalBus({'url':'http://fixture','state_path':directory},call=lambda *a:None)
   j=bus.prepare_records('SG_CON_X_B',[],aggregates=[{'function':'count','column':'*','alias':'N'}])['job_id']
   with (Path(directory)/(j+'.lock')).open('a') as lock:
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    with bus.db() as db:db.execute("UPDATE jobs SET state='running' WHERE id=?",(j,))
    other=NationalBus(bus.config,call=lambda *a:None)
    self.assertEqual(other.status(j)['state'],'running')
    self.assertEqual(other.status(j)['elapsed_source_seconds'],0)
