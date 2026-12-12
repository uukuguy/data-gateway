import asyncio
import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.service import Gateway
from data_gateway.contracts import Settings
from data_gateway.service_manifest import synchronize_manifest

P = 'dcloud.bigdata.measure.'


class ServiceManifestTests(unittest.TestCase):
    def test_zero_registered_services_become_discoverable_without_gateway_restart(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);config=root/'gateway.json'
            config.write_text(json.dumps({'measurement': {'mode':'dubbo_diagnostic',
                'discovery_manifest':'discovery.json'}, 'datasets':[]}))
            gateway=Gateway.from_file(config)
            before=gateway.discover_measurement_services()
            self.assertEqual(before['status'],'unavailable')
            self.assertEqual(before['data']['method_count'],0)
            observed={P+'ConMeasureHis':{'PwrgridConMeasure':P+'MeasDataRequest'}}
            synchronize_manifest(gateway.catalog.settings.measurement, root, observed)
            after=gateway.discover_measurement_services()
            self.assertEqual(after['status'],'ok')
            self.assertEqual(after['data']['method_count'],1)
            self.assertEqual(after['provenance']['service_discovery'],'scanned_manifest')

    def test_manifest_for_different_provider_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory)
            settings=Settings.model_validate({'measurement':{'mode':'dubbo_diagnostic','discovery_manifest':'discovery.json'}})
            synchronize_manifest(settings.measurement,root,{P+'ConMeasureHis':{'PwrgridConMeasure':P+'MeasDataRequest'}})
            config=root/'gateway.json';settings.measurement.port=9998;config.write_text(settings.model_dump_json())
            r=Gateway.from_file(config).discover_measurement_services()
            self.assertEqual(r['status'],'error')
            self.assertEqual(r['gaps'][0]['reason'],'discovery_provider_mismatch')

    def test_empty_source_observation_does_not_erase_last_valid_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);settings=Settings.model_validate({'measurement':{'mode':'dubbo_diagnostic','discovery_manifest':'discovery.json'}})
            synchronize_manifest(settings.measurement,root,{P+'ConMeasureHis':{'PwrgridConMeasure':P+'MeasDataRequest'}})
            original=(root/'discovery.json').read_bytes()
            with self.assertRaises(ValueError):synchronize_manifest(settings.measurement,root,{})
            self.assertEqual((root/'discovery.json').read_bytes(),original)

    def test_scan_automatically_populates_running_http_gateway_from_zero(self):
        import socket, threading, time
        import uvicorn
        from data_gateway.server import create_server
        from data_gateway.service_scan import scan
        with tempfile.TemporaryDirectory() as directory, socket.socket() as source, socket.socket() as http:
            source.bind(('127.0.0.1',0));source.listen();source.settimeout(.1)
            stopped=threading.Event()
            def serve_source():
                while not stopped.is_set():
                    try:conn,_=source.accept()
                    except TimeoutError:continue
                    with conn:
                        conn.settimeout(2);command=b''
                        while not command.endswith(b'\r\n'):command+=conn.recv(4096)
                        body=(P+'ConMeasureHis\n' if command==b'ls\r\n' else
                              'com.alibaba.fastjson.JSONObject PwrgridConMeasure('+P+'MeasDataRequest)\n')
                        conn.sendall((body+'dubbo>').encode())
            worker=threading.Thread(target=serve_source,daemon=True);worker.start()
            root=Path(directory);(root/'metadata').mkdir()
            csv=root/'metadata/grid.csv';csv.write_text('ID,NAME\n0001,old\n')
            gateway_config=root/'gateway.json';gateway_config.write_text(json.dumps({
                'tool_selection':{'toolsets':{'epri_service_discovery':True,'epri_measurement_data':True,'epri_test_measurements':True}},'measurement':{'mode':'dubbo_diagnostic','host':'127.0.0.1','port':source.getsockname()[1],
                               'discovery_manifest':'registered.json'},
                'source_metadata':{'directory':'metadata'},'datasets':[], 'toolset_sources':['python:data_gateway.grid_toolsets:load', str(Path(__import__('data_gateway').__file__).parent / 'assets/toolsets/examples/legacy_source_metadata.json')]}))
            gateway=Gateway.from_file(gateway_config);gateway.list_source_tables()
            self.assertEqual(gateway.discover_measurement_services()['data']['method_count'],0)
            csv.write_text('ID,NAME\n0001,new\n')
            http.bind(('127.0.0.1',0));port=http.getsockname()[1]
            server=uvicorn.Server(uvicorn.Config(create_server(gateway,port=port).streamable_http_app(),log_level='error'))
            thread=threading.Thread(target=server.run,kwargs={'sockets':[http]},daemon=True);thread.start()
            try:
                for _ in range(200):
                    if server.started:break
                    time.sleep(.01)
                self.assertTrue(server.started)
                path=root/'scan.json';path.write_text(json.dumps({'gateway_config':'gateway.json',
                    'mcp_url':f'http://127.0.0.1:{port}/mcp','output_dir':'out'}))
                before=asyncio.run(scan(path,synchronize=False))
                self.assertEqual(before['status'],'failed')
                self.assertFalse((root/'registered.json').exists())
                after=asyncio.run(scan(path))
                self.assertEqual(after['status'],'passed')
                self.assertEqual(after['synchronization']['status'],'synchronized')
                self.assertTrue(after['alignment']['aligned'])
                self.assertTrue(after['metadata_alignment']['aligned'])
                self.assertEqual(gateway.discover_measurement_services()['data']['method_count'],1)
                self.assertEqual(gateway.query_source_metadata('grid')['data']['rows'][0]['NAME'],'new')
                self.assertTrue(thread.is_alive())
            finally:
                server.should_exit=True;thread.join(3);stopped.set();worker.join(2)
