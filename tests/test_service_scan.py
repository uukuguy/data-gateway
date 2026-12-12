import unittest
from data_gateway.service_scan import align_facts, ScanConfig

P = 'dcloud.bigdata.measure.'


class ServiceScanTests(unittest.TestCase):
    def capability(self):
        return {'data': {'services': [{'service': P+'ConMeasureHis', 'methods': [
            {'method': 'PwrgridConMeasure', 'request_class': P+'MeasDataRequest', 'callable': True,
             'tool': 'query_measurement_history', 'parameters': {'schema_ref': '#/request_schema'},
             'constraints': {'data_types': [0, 1, 2, 9]}}]}]}}

    def test_missing_and_extra_and_uncallable_methods_are_reported(self):
        upstream = {P+'ConMeasureHis': {'PwrgridConMeasure': P+'MeasDataRequest', 'PlantConMeasure': P+'MeasDataRequest'}}
        r = align_facts(upstream, self.capability(), {'query_measurement_history'})
        self.assertFalse(r['aligned'])
        self.assertEqual(r['missing_in_mcp'], [P+'ConMeasureHis.PlantConMeasure'])
        r = align_facts({}, self.capability(), {'query_measurement_history'})
        self.assertEqual(r['extra_in_mcp'], [P+'ConMeasureHis.PwrgridConMeasure'])
        r = align_facts({P+'ConMeasureHis': {'PwrgridConMeasure': P+'MeasDataRequest'}}, self.capability(), set())
        self.assertFalse(r['aligned']);self.assertTrue(r['contract_gaps'])

    def test_correct_alignment_does_not_claim_sample_data(self):
        r = align_facts({P+'ConMeasureHis': {'PwrgridConMeasure': P+'MeasDataRequest'}}, self.capability(), {'query_measurement_history'})
        self.assertTrue(r['aligned'])
        self.assertFalse(r['business_data_verified'])

    def test_dto_mismatch_is_a_contract_gap(self):
        r = align_facts({P+'ConMeasureHis': {'PwrgridConMeasure': P+'CalMeasDataRequest'}}, self.capability(), {'query_measurement_history'})
        self.assertFalse(r['aligned']);self.assertTrue(r['contract_gaps'])

    def test_config_rejects_unknown_fields_and_duplicate_probe_ids(self):
        with self.assertRaises(ValueError):ScanConfig.model_validate({'gateway_config': 'x', 'output_dir': 'y', 'bogus': True})
        probe={'id':'x','service':P+'ConMeasureHis','method':'PwrgridConMeasure','request':{}}
        with self.assertRaises(ValueError):ScanConfig.model_validate({'gateway_config':'x','output_dir':'y','probes':[probe,probe]})

    def test_independent_scan_writes_failed_facts_when_provider_is_unreachable(self):
        import asyncio, json, socket, tempfile
        from pathlib import Path
        from data_gateway.service_scan import scan
        with tempfile.TemporaryDirectory() as directory, socket.socket() as reserved:
            reserved.bind(('127.0.0.1', 0));root=Path(directory)
            (root/'gateway.json').write_text(json.dumps({'measurement': {'mode': 'dubbo_diagnostic',
                'host': '127.0.0.1', 'port': reserved.getsockname()[1], 'timeout_seconds': .1}, 'datasets': []}))
            path=root/'scan.json';path.write_text(json.dumps({'gateway_config':'gateway.json','output_dir':'out'}))
            facts=asyncio.run(scan(path))
            self.assertEqual(facts['status'], 'failed')
            self.assertTrue(facts['errors'])
            self.assertTrue((root/'out/facts.json').exists())
            self.assertTrue((root/'out/report.md').exists())

    def test_configured_scan_uses_real_stdio_mcp_against_local_provider(self):
        import asyncio, json, socket, tempfile, threading
        from pathlib import Path
        from data_gateway.service_scan import scan
        with tempfile.TemporaryDirectory() as directory, socket.socket() as listener:
            listener.bind(('127.0.0.1',0));listener.listen();listener.settimeout(.1)
            stopped=threading.Event()
            def serve():
                while not stopped.is_set():
                    try:conn,_=listener.accept()
                    except TimeoutError:continue
                    with conn:
                        conn.settimeout(2);data=b''
                        while not data.endswith(b'\r\n'):data+=conn.recv(4096)
                        if data==b'ls\r\n':body=P+'ConMeasureHis\n'
                        elif data.startswith(b'ls -l'):body='com.alibaba.fastjson.JSONObject PwrgridConMeasure('+P+'MeasDataRequest)\n'
                        else:body=json.dumps({'code':302,'result':{}})+'\n'
                        conn.sendall((body+'dubbo>').encode())
            thread=threading.Thread(target=serve,daemon=True);thread.start()
            try:
                root=Path(directory)
                (root/'gateway.json').write_text(json.dumps({'tool_selection':{'toolsets':{'epri_service_discovery':True,'epri_measurement_data':True,'epri_test_measurements':True}},'measurement':{'mode':'dubbo_diagnostic','host':'127.0.0.1','port':listener.getsockname()[1]},'datasets':[]}))
                config={'gateway_config':'gateway.json','output_dir':'out','probes':[{'id':'empty',
                    'service':P+'ConMeasureHis','method':'PwrgridConMeasure','request':{
                        'ids':[{'sgDevId':'0001'}],'measType':'0001','startTime':'2021-01-01T00:00:00+08:00',
                        'endTime':'2021-01-01T00:01:00+08:00','interval':1,'timeSpace':1,'dataType':0}}]}
                path=root/'scan.json';path.write_text(json.dumps(config));facts=asyncio.run(scan(path))
                self.assertTrue(facts['alignment']['aligned'])
                self.assertEqual(facts['status'],'passed_with_gaps')
                self.assertEqual(facts['probes'][0]['status'],'unavailable')
                self.assertEqual(facts['probes'][0]['source_access']['status'],'succeeded')
                self.assertTrue((root/'out/mcp-trace.jsonl').read_text())
            finally:
                stopped.set();thread.join(2)

    def test_metadata_alignment_detects_stale_counts_and_missing_tables(self):
        from data_gateway.service_scan import align_metadata
        expected={'grid': {'table':'grid','row_count':2,'sha256':'new','columns':['ID']}}
        actual={'status':'ok','data':{'tables':[{'table':'grid','row_count':1,'sha256':'old','columns':['ID']}]}}
        r=align_metadata(expected,actual)
        self.assertFalse(r['aligned'])
        self.assertEqual(len(r['differences']),2)
        self.assertEqual(align_metadata(expected,{'status':'unavailable'})['missing_in_mcp'],['grid'])
