import json,sys,tempfile,threading,time,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus

class PagingPolicyTests(unittest.TestCase):
 def setUp(self):
  self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup);self.calls=[]
  def call(req,timeout):
   p=req['params'];self.calls.append(req)
   if p['tablenameeng']=='SG_META_PROPERTY':rows=[{'PROPERTY_NAME_ENG':{'value':name},'DATA_TYPE':{'value':typ}} for name,typ in [('ID','VC(18)'),('DATE_TIME','T')]];count=len(rows)
   else:rows=[{'ID':{'value':str(i)},'DATE_TIME':{'value':'2026-06-15 00:00:00'}} for i in range(p['pageSize'])];count=5000
   if p['tablenameeng']=='SG_META_PROPERTY' and 'DATA_TYPE' not in p['sql']:
    rows=[{k:v for k,v in r.items() if k!='DATA_TYPE'} for r in rows]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':count,'values':rows}})}
  self.bus=NationalBus({'url':'http://fixture','state_path':self.tmp.name},call=call)
 def test_small_page_background_scan_stops_and_preserves_original_scope(self):
  filters=[{'field':'DATE_TIME','op':'gte','value':'2026-06-15 00:00:00'}]
  p=self.bus.prepare_records('SG_COM_TYPHOON_H_PATH_2026',['ID','DATE_TIME'],filters=filters,page_size=5)
  j=p['job_id'];self.bus.advance(j,background=True)
  deadline=time.monotonic()+2
  while self.bus.status(j)['background_running'] and time.monotonic()<deadline:time.sleep(.01)
  s=self.bus.status(j);self.assertEqual((s['state'],s['source_calls'],s['stored_rows']),('paused',1,5))
  before=len(self.calls)
  snapshot=self.bus.monitor_state()
  self.assertEqual(len(self.calls),before)
  self.assertEqual((snapshot[0]['stored_rows'],snapshot[0]['page_size'],snapshot[0]['source_calls']),(5,5,1))
  self.assertNotIn('sql',snapshot[0])
  self.assertTrue(s['replan_required']);self.assertEqual(s['paging_profile']['recommended_page_size'],200)
  self.bus.advance(j,max_pages=8);self.assertEqual(self.bus.status(j)['source_calls'],1)
  from epri_national_dispatch_bus.guidance import actions
  a=next(a for a in actions('get_national_query',{'job_id':j},s) if a['tool']=='prepare_national_query')
  self.assertEqual(a['arguments']['filters'],filters);self.assertEqual(a['arguments']['page_size'],200)
 def test_explicit_one_call_probe_does_not_get_stuck_behind_cost_guard(self):
  j=self.bus.prepare_records('SG_COM_TYPHOON_H_PATH_2026',['ID','DATE_TIME'],page_size=5,max_source_calls=1)['job_id']
  s=self.bus.advance(j);self.assertEqual(s['state'],'budget_exhausted');self.assertFalse(s.get('replan_required',False))
 def test_epoch_milliseconds_are_not_sql_timestamp_literals(self):
  with self.assertRaises(ValueError) as error:self.bus.prepare_records('SG_COM_TYPHOON_H_PATH_2026',['ID','DATE_TIME'],filters=[{'field':'DATE_TIME','op':'gte','value':1781481600000}])
  self.assertEqual(getattr(error.exception,'reason',None),'source_time_requires_date_literal');self.assertEqual(len(self.calls),1)
 def test_bad_aggregate_alias_is_not_reported_as_source_unavailability(self):
  with self.assertRaises(ValueError) as error:self.bus.prepare_records('SG_COM_TYPHOON_H_PATH_2026',[],aggregates=[{'function':'count','column':'*','alias':'cnt'}])
  self.assertEqual(getattr(error.exception,'reason',None),'invalid_aggregate_alias');self.assertEqual(self.calls,[])
