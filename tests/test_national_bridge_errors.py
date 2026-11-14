"""Classified bridge failures must survive HTTP without leaking SDK details."""
import io,json,sys,tempfile,unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.source import BridgeError,HTTPBridge

class BridgeFailureTests(unittest.TestCase):
 def test_server_preserves_known_reason_but_never_private_details(self):
  from epri_national_dispatch_bus.bridge_server import bridge_failure
  self.assertEqual(bridge_failure(BridgeError('source_timeout')),{'success':False,'error':'source_timeout'})
  self.assertEqual(bridge_failure(RuntimeError('private SDK connection secret')),{'success':False,'error':'bridge_execution_failed'})
 def request_error(self,payload):
  with tempfile.TemporaryDirectory() as directory:
   token=Path(directory)/'token';token.write_text('synthetic-test-token')
   b=HTTPBridge({'url':'http://fixture','token_file':str(token)})
   error=HTTPError('http://fixture/call',502,'Bad Gateway',{},io.BytesIO(payload))
   with patch('urllib.request.build_opener') as factory:
    factory.return_value.open.side_effect=error
    with self.assertRaises(BridgeError) as caught:b.call({'fixture':True},1)
    self.assertEqual(factory.return_value.open.call_count,1)
   return caught.exception.reason
 def test_http_preserves_source_timeout_without_retry(self):
  self.assertEqual(self.request_error(b'{"success":false,"error":"source_timeout"}'),'source_timeout')
 def test_http_preserves_busy_and_process_failure(self):
  for reason in ['source_busy','bridge_exited','bridge_closed_before_response']:
   with self.subTest(reason=reason):self.assertEqual(self.request_error(json.dumps({'success':False,'error':reason}).encode()),reason)
 def test_unknown_or_malformed_failure_stays_sanitized(self):
  for payload in [b'{"error":"private upstream details"}',b'private HTML',b'[]']:
   with self.subTest(payload=payload):self.assertEqual(self.request_error(payload),'bridge_unavailable')
