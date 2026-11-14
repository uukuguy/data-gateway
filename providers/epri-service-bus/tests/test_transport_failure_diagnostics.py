import unittest
from unittest.mock import patch,MagicMock
from data_gateway.contracts import MeasurementConfig
from epri_service_bus.measurement import DubboDiagnosticTransport,SourceError
from epri_service_bus.failure_guidance import failure

class TransportDiagnosticsTests(unittest.TestCase):
 def setUp(self):self.transport=DubboDiagnosticTransport(MeasurementConfig(mode='dubbo_diagnostic',host='production.invalid',port=20880,timeout_seconds=1))
 def test_connect_timeout_is_not_reported_as_query_execution(self):
  with patch('epri_service_bus.measurement.socket.create_connection',side_effect=TimeoutError),self.assertRaises(SourceError) as caught:self.transport._exchange(b'query')
  e=caught.exception;self.assertEqual(e.reason,'source_timeout');self.assertEqual(e.scope['transport_phase'],'connect');self.assertFalse(e.scope['request_sent']);self.assertFalse(e.scope['remote_execution_possible'])
  diagnostic=failure('production_fetch',e)['provenance']['execution_diagnostics'];self.assertEqual(diagnostic['retry_policy'],'after_connection_restored');self.assertNotIn('reduce_scope',[r['change'] for r in diagnostic['recommendations']])
 def test_receive_timeout_keeps_remote_execution_uncertain(self):
  stream=MagicMock();stream.recv.side_effect=TimeoutError
  with patch('epri_service_bus.measurement.socket.create_connection') as connect:
   connect.return_value.__enter__.return_value=stream
   with self.assertRaises(SourceError) as caught:self.transport._exchange(b'query')
  e=caught.exception;self.assertEqual(e.scope['transport_phase'],'receive');self.assertTrue(e.scope['request_sent']);self.assertTrue(e.scope['remote_execution_possible']);self.assertEqual(e.scope['source_outcome'],'unknown')
 def test_partial_send_failure_does_not_claim_request_was_not_sent(self):
  stream=MagicMock();stream.sendall.side_effect=ConnectionResetError
  with patch('epri_service_bus.measurement.socket.create_connection') as connect:
   connect.return_value.__enter__.return_value=stream
   with self.assertRaises(SourceError) as caught:self.transport._exchange(b'query')
  self.assertEqual(caught.exception.scope['transport_phase'],'send');self.assertIsNone(caught.exception.scope['request_sent']);self.assertTrue(caught.exception.scope['remote_execution_possible'])
