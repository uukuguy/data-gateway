"""Historical object IDs identify a series, not a unique observation row."""
import sys,tempfile,json,unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus

class HistoryIdentityTests(unittest.TestCase):
 def test_repeated_object_id_across_time_and_pages_is_preserved(self):
  calls=[]
  def call(req,timeout):
   p=req['params']
   if p['tablenameeng']=='SG_META_PROPERTY':
    cols=['ID','CREATE_TIME','MEAS_TYPE'];rows=[{'PROPERTY_NAME_ENG':{'value':c}} for c in cols];n=len(rows)
   else:
    calls.append(p['pageIndex']);n=4;rows=[{'ID':{'value':'same-grid'},'CREATE_TIME':{'value':'2025-06-15 0'+str(i)+':00:00'},'MEAS_TYPE':{'value':'fixture'}} for i in range((p['pageIndex']-1)*2,min(p['pageIndex']*2,4))]
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':n,'values':rows}})}
  with tempfile.TemporaryDirectory() as directory:
   b=NationalBus({'url':'http://fixture','state_path':directory},call=call)
   p=b.prepare_records('SG_CON_PWRGRID_H1_MEA_2025',['ID','CREATE_TIME','MEAS_TYPE'],domain='container',page_size=2)
   self.assertFalse(p['plan']['row_identity_verified'])
   result=b.advance(p['job_id'],max_pages=2);self.assertEqual(result['state'],'succeeded');self.assertEqual(result['stored_rows'],4)
   self.assertEqual(len(b.read(p['job_id'])['rows']),4);self.assertEqual(calls,[1,2])
   self.assertTrue(any(g['reason']=='row_identity_unverified' for g in result['gaps']))
 def test_repeated_known_model_key_has_specific_error(self):
  def call(req,timeout):
   meta=req['params'].get('tablenameeng')=='SG_META_PROPERTY';rows=[{'PROPERTY_NAME_ENG':{'value':'ID'}}] if meta else [{'ID':{'value':'same'}}]*2
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':len(rows),'values':rows}})}
  with tempfile.TemporaryDirectory() as directory:
   b=NationalBus({'url':'http://fixture','state_path':directory},call=call);j=b.prepare_records('SG_CON_PWRGRID_B',['ID'],domain='container')['job_id'];s=b.advance(j)
   self.assertEqual(s['state'],'failed');self.assertEqual(s['error']['reason'],'source_duplicate_or_unstable_pagination')
