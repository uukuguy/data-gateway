"""A measured 27-second page must not hit a hidden 25-second cutoff."""
import json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.source import HTTPBridge

class DeadlineTests(unittest.TestCase):
 def test_bridge_uses_bounded_caller_deadline_with_return_margin(self):
  from epri_national_dispatch_bus.bridge_server import request_timeout_seconds
  self.assertEqual(request_timeout_seconds({}),25)
  self.assertGreater(request_timeout_seconds({'X-National-Timeout-Seconds':'30'}),27)
  self.assertLess(request_timeout_seconds({'X-National-Timeout-Seconds':'30'}),30)
  for value in ['nan','inf','0','-1','121','private']:
   with self.subTest(value=value),self.assertRaises(ValueError):request_timeout_seconds({'X-National-Timeout-Seconds':value})
 def test_http_transmits_caller_deadline(self):
  with tempfile.TemporaryDirectory() as directory:
   token=Path(directory)/'token';token.write_text('fixture')
   with patch('urllib.request.build_opener') as factory:
    factory.return_value.open.return_value.__enter__.return_value.read.return_value=b'{"success":true}'
    HTTPBridge({'url':'http://fixture','token_file':str(token)}).call({},30)
    request=factory.return_value.open.call_args.args[0]
    headers={k.lower():v for k,v in request.header_items()}
    self.assertEqual(float(headers['x-national-timeout-seconds']),30)
 def test_slow_page_pauses_before_another_call_and_resumes_saved_next_page(self):
  now=[0.];calls=[]
  def call(request,timeout):
   params=request['params']
   if params['tablenameeng']=='SG_META_PROPERTY':return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[{'PROPERTY_NAME_ENG':{'value':'ID'}}]}})}
   page=params['pageIndex'];calls.append(page);now[0]+=27
   return {'success':True,'body':json.dumps({'code':'200','data':{'count':2,'values':[{'ID':{'value':str(page)}}]}})}
  with tempfile.TemporaryDirectory() as directory:
   bus=NationalBus({'url':'http://fixture','state_path':directory},call=call)
   job=bus.prepare_records('SG_FIXTURE_B',['ID'],page_size=1)['job_id']
   with patch('epri_national_dispatch_bus.operations.time.monotonic',side_effect=lambda:now[0]):
    first=bus.advance(job,max_pages=8)
    self.assertEqual((first['state'],first['source_calls'],first['stored_rows']),('paused',1,1))
    second=bus.advance(job,max_pages=8)
   self.assertEqual((second['state'],second['source_calls'],second['stored_rows']),('succeeded',2,2))
   self.assertEqual(calls,[1,2])
