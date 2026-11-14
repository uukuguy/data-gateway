"""Synthetic protocol and process tests; no national-bus network access."""
import json
import shutil
import subprocess
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/src'))
from epri_national_dispatch_bus.source import BridgeError, JavaBridge, ModelReader


class ModelReaderTests(unittest.TestCase):
    def packet(self, values, count=1, code='200'):
        return {'success': True, 'body': json.dumps({'code': code, 'data': {'count': count, 'values': values}})}

    def test_read_preserves_source_codes_and_display_labels(self):
        calls = []
        def call(request, timeout):
            calls.append(request)
            return self.packet([{'ID': {'code': 'fixture-id', 'value': 'fixture-id'},
                                 'NAME': {'code': 'fixture-name-code', 'value': 'Fixture'}}], count=2)
        r = ModelReader(call).query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID', 'NAME'], page_size=1)
        self.assertEqual(r['rows'][0]['NAME'], 'Fixture')
        self.assertEqual(r['codes'][0]['NAME'], 'fixture-name-code')
        self.assertEqual(r['next_page'], 2)
        self.assertEqual(calls[0]['method'], 'getDataList')
        self.assertFalse(r['transaction_snapshot_verified'])

    def test_conditions_are_escaped_and_bound_to_columns(self):
        calls = []
        def call(request, timeout):
            calls.append(request)
            return self.packet([], count=0)
        reader = ModelReader(call)
        reader.query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID', 'NAME'], filters={'NAME': "O'Brien"})
        self.assertEqual(calls[0]['params']['filter'], "NAME='O''Brien'")
        with self.assertRaises(ValueError):
            reader.query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID'], filters={'SECRET': 'x'})

    def test_proxy_success_does_not_mask_business_failure(self):
        reader = ModelReader(lambda *a: self.packet([], code='402'))
        with self.assertRaises(BridgeError) as caught:
            reader.query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID'])
        self.assertEqual(caught.exception.source_code, '402')

    def test_org_service_is_not_implicitly_enabled(self):
        reader = ModelReader(lambda *a: self.fail('source called'))
        with self.assertRaises(ValueError):
            reader.query('dcloud.model.common.OrgModel', 'SG_ORG_DCC_B', ['ID'])

    def test_oversize_or_contradictory_source_page_is_rejected(self):
        for packet in [self.packet([{'ID': 'a'}, {'ID': 'b'}], count=2),
                       self.packet([], count=10),
                       self.packet([{'ID': 'a', 'UNREQUESTED': 'value'}])]:
            reader = ModelReader(lambda *a: packet)
            with self.assertRaises(BridgeError):
                reader.query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID'], page_size=1)

    def test_short_nonterminal_page_is_not_treated_as_complete(self):
        reader=ModelReader(lambda *a:self.packet([{'ID':'a'}],count=3))
        with self.assertRaises(BridgeError):
            reader.query('dcloud.model.common.ConModel','SG_CON_PLANT_B',['ID'],page_size=2)

    def test_source_code_only_relation_is_not_discarded(self):
        reader = ModelReader(lambda *a: self.packet([{'ID': {'code': 'a'}}]))
        r = reader.query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID'])
        self.assertEqual(r['rows'][0]['ID'], 'a')
        self.assertEqual(r['code_only_fields'], ['ID'])


class ProcessTests(unittest.TestCase):
    def test_bridge_keeps_one_process_for_multiple_requests(self):
        code = """import json,sys
n=0
for line in sys.stdin:
 n+=1
 print('vendor initialization log' if n==1 else 'vendor call log',flush=True)
 print('NATIONAL_BUS_RESULT '+json.dumps({'success':True,'body':str(n)}),flush=True)
"""
        with JavaBridge([sys.executable, '-u', '-c', code]) as bridge:
            self.assertEqual(bridge.call({'fixture': 1}, 2)['body'], '1')
            self.assertEqual(bridge.call({'fixture': 2}, 2)['body'], '2')

    @unittest.skipUnless(shutil.which('javac') and shutil.which('java'), 'JDK required for cross-language encoding regression')
    def test_java_bridge_output_is_utf8_under_ascii_default(self):
        source = Path(__file__).resolve().parents[1] / 'providers/epri-national-dispatch-bus/java/NationalBusReadBridge.java'
        with tempfile.TemporaryDirectory() as directory:
            harness = Path(directory) / 'EncodingHarness.java'
            harness.write_text('public class EncodingHarness { public static void main(String[] a) throws Exception { '
                               'NationalBusReadBridge.configureOutput(); System.out.println("\\u56fd\\u8c03\\u603b\\u7ebf"); }}')
            subprocess.run(['javac', '--release', '8', '-d', directory, str(source), str(harness)],
                           check=True, capture_output=True)
            result = subprocess.run(['java', '-Dfile.encoding=US-ASCII', '-cp', directory, 'EncodingHarness'],
                                    check=True, capture_output=True)
            self.assertEqual(result.stdout.decode('utf-8').strip(), '国调总线')

    def test_bridge_queue_wait_obeys_call_deadline(self):
        code="import sys,json,time\nfor line in sys.stdin:\n time.sleep(.25)\n print('NATIONAL_BUS_RESULT '+json.dumps({'success':True}),flush=True)"
        with JavaBridge([sys.executable,'-u','-c',code]) as bridge:
            responses=[]
            thread=threading.Thread(target=lambda:responses.append(bridge.call({},2)))
            thread.start()
            deadline=time.monotonic()+1
            while bridge.process is None and time.monotonic()<deadline:time.sleep(.001)
            began=time.monotonic()
            try:
                with self.assertRaises(BridgeError):bridge.call({},.02)
                self.assertLess(time.monotonic()-began,.15)
            finally:thread.join(timeout=3)
            self.assertTrue(responses[0]['success'])

    def test_bridge_timeout_and_output_limit_fail_closed(self):
        for code, limit in [("import time; time.sleep(2)", 1024),
                            ("print('x'*4096,flush=True)", 128)]:
            with JavaBridge([sys.executable, '-u', '-c', code], max_output_bytes=limit) as bridge:
                with self.assertRaises(BridgeError):
                    bridge.call({'fixture': 1}, 0.1)


if __name__ == '__main__':
    unittest.main()
