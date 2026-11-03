import json
from pathlib import Path
import tempfile
import unittest

from data_gateway.service import Gateway


class SourceMetadataTests(unittest.TestCase):
    def fixture(self, root):
        directory=root/'metadata';directory.mkdir()
        (directory/'sg_con_pwrgrid_b.csv').write_bytes(('"ID","NAME","PARENT_ID","NOTE"\r\n'
            "'0101110000','北京电网','0101990101','逗号,和\n换行'\r\n"
            "'0101990000','全国电网',NULL,'NULL'\r\n").encode('gb18030'))
        (directory/'SG_SYS_MEAS_B.csv').write_bytes(('"OBJ_ID","MEAS_ID","NAME_CHN","DESCR","TABLE_NAME_ENG"\r\n'
            "'0101','11012001','电网发电有功','发电有功','SG_CON_PWRGRID_B'\r\n"
            "'0021','11012001','调度口径发电有功功率','另一源定义',NULL\r\n").encode('gb18030'))
        config={'measurement':{'mode':'dubbo_diagnostic'},'limits':{'cache_path':None},
                'source_metadata':{'directory':'metadata','encoding':'gb18030','dialect':'sql_export'},'datasets':[]}
        path=root/'gateway.json';path.write_text(json.dumps(config));return path

    def test_source_tables_rows_and_composite_keys_preserve_source_meaning(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gateway=Gateway.from_file(self.fixture(root))
            tables=gateway.list_source_tables()
            self.assertEqual(tables['status'],'ok')
            self.assertEqual(len(tables['data']['tables']),2)
            self.assertEqual(tables['provenance']['metadata_origin'],'csv_snapshot')
            table=next(t for t in tables['data']['tables'] if t['table']=='SG_SYS_MEAS_B')
            self.assertIsNone(table['primary_key'])
            self.assertEqual(table['lookup_key_fields'],['OBJ_ID','MEAS_ID'])
            rows=gateway.query_source_metadata('sg_con_pwrgrid_b',query='北京')
            self.assertEqual(rows['data']['rows'][0]['ID'],'0101110000')
            self.assertEqual(rows['data']['rows'][0]['NOTE'],'逗号,和\n换行')
            row=gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101990000'})['data']['rows'][0]
            self.assertIsNone(row['PARENT_ID']);self.assertEqual(row['NOTE'],'NULL')
            all_meas=gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'MEAS_ID':'11012001'},limit=1)
            self.assertEqual(all_meas['data']['total'],2);self.assertEqual(all_meas['data']['next_offset'],1)
            exact=gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'OBJ_ID':'0101','MEAS_ID':'11012001'})
            self.assertEqual(exact['data']['rows'][0]['NAME_CHN'],'电网发电有功')
            self.assertFalse(exact['calculation']['measurement_availability_verified'])
            with self.assertRaises(ValueError):gateway.query_source_metadata('../outside')
            with self.assertRaises(ValueError):gateway.query_source_metadata('SG_SYS_MEAS_B',filters={'unknown':'x'})

    def test_source_series_uses_explicit_source_keys_without_business_remapping(self):
        class Measurement:
            def query_series(self,dataset,start,end,timeout=None):
                self.dataset=dataset
                return [{'time':start.isoformat(),'value':12.5,'valid':True}]
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gateway=Gateway.from_file(self.fixture(root));measurement=Measurement();gateway.measurement=measurement
            result=gateway.query_source_series('sg_con_pwrgrid_b','0101110000','0101','11012001',
                '2021-01-05T00:00:00+08:00','2021-01-05T00:01:00+08:00',source_id='0021110000')
            self.assertEqual(result['status'],'partial')
            self.assertEqual(result['data']['points'][0]['value'],12.5)
            self.assertEqual(result['provenance']['object_name'],'北京电网')
            self.assertEqual(result['provenance']['indicator'],'电网发电有功')
            self.assertIsNone(result['provenance']['unit'])
            self.assertEqual(measurement.dataset.method,'PwrgridConMeasure')
            self.assertEqual(result['provenance']['source_metadata']['measurement']['OBJ_ID'],'0101')
            missing=gateway.query_source_series('sg_con_pwrgrid_b','not-registered','0101','11012001',
                '2021-01-05T00:00:00+08:00','2021-01-05T00:01:00+08:00')
            self.assertEqual(missing['status'],'unavailable')
            self.assertFalse(missing['provenance']['source_request_attempted'])

    def test_duplicate_keys_and_unterminated_export_are_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=self.fixture(root)
            data=root/'metadata'/'SG_SYS_MEAS_B.csv';text=data.read_bytes().decode('gb18030');data.write_bytes((text+text.splitlines()[1]+'\n').encode('gb18030'))
            with self.assertRaises(ValueError):Gateway.from_file(path).list_source_tables()
        from data_gateway.source_metadata import sql_export_rows
        with self.assertRaises(ValueError):list(sql_export_rows("'unterminated"))
        self.assertEqual(list(sql_export_rows("'a''b',NULL,'NULL',0001\n")),[["a'b",None,'NULL','0001']])

    def test_real_mcp_exposes_source_metadata_and_exact_key_queries(self):
        import asyncio
        from data_gateway.client import connect
        async def execute(path):
            async with connect(path) as session:
                listed=await session.list_tools()
                self.assertIn('query_source_series',[t.name for t in listed.tools])
                tables=await session.call_tool('list_source_tables',{})
                self.assertEqual(tables.structuredContent['data']['tables'][0]['row_count'],2)
                found=await session.call_tool('query_source_metadata',{'table':'sg_con_pwrgrid_b','filters':{'ID':'0101110000'}})
                self.assertEqual(found.structuredContent['data']['rows'][0]['NAME'],'北京电网')
        with tempfile.TemporaryDirectory() as directory:
            asyncio.run(execute(self.fixture(Path(directory))))

    def test_source_statistics_reuses_general_quality_and_cache_contract(self):
        class Measurement:
            calls=0
            def query_series(self,dataset,start,end,timeout=None):
                self.calls+=1
                return [{'time':start.isoformat(),'value':12.5,'valid':True}]
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gateway=Gateway.from_file(self.fixture(root));measurement=Measurement();gateway.measurement=measurement
            args=dict(table='sg_con_pwrgrid_b',object_id='0101110000',measurement_obj_id='0101',measurement_id='11012001',
                start_time='2021-01-05T00:00:00+08:00',end_time='2021-01-05T00:01:00+08:00')
            response=gateway.query_source_statistics(**args,statistics=['count','max'])
            self.assertEqual(response['data'][0]['result']['data']['count'],1)
            self.assertEqual(response['data'][0]['result']['data']['max']['value'],12.5)
            self.assertEqual(response['data'][0]['result']['provenance']['source_metadata']['object']['NAME'],'北京电网')

    def test_only_statistics_uses_measurement_cache_raw_series_always_reads_source(self):
        class Measurement:
            calls=0
            def query_series(self,dataset,start,end,timeout=None):
                self.calls+=1
                return [{'time':start.isoformat(),'value':float(self.calls),'valid':True}]
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=self.fixture(root);config=json.loads(path.read_text());config['limits']['cache_path']='cache.sqlite3';path.write_text(json.dumps(config))
            gateway=Gateway.from_file(path);measurement=Measurement();gateway.measurement=measurement
            args=dict(table='sg_con_pwrgrid_b',object_id='0101110000',measurement_obj_id='0101',measurement_id='11012001',start_time='2021-01-05T00:00:00+08:00',end_time='2021-01-05T00:01:00+08:00')
            first=gateway.query_source_statistics(**args)
            repeated=gateway.query_source_statistics(**args)
            self.assertEqual(measurement.calls,1)
            self.assertTrue(repeated['data'][0]['result']['provenance']['served_from_cache'])
            raw1=gateway.query_source_series(**args)
            raw2=gateway.query_source_series(**args)
            self.assertEqual(measurement.calls,3)
            self.assertEqual(raw1['data']['points'][0]['value'],2.0)
            self.assertEqual(raw2['data']['points'][0]['value'],3.0)
            self.assertFalse(raw2['provenance']['served_from_cache'])
            bypass=gateway.query_source_statistics(**args,cache_mode='bypass')
            self.assertEqual(measurement.calls,4)
            self.assertFalse(bypass['data'][0]['result']['provenance']['served_from_cache'])

    def test_source_energy_protocol_selection_does_not_infer_business_additivity(self):
        class Measurement:
            def query_series(self,dataset,start,end,timeout=None):
                self.dataset=dataset
                return [{'time':start.isoformat(),'value':7.0,'valid':True}]
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);gateway=Gateway.from_file(self.fixture(root));measurement=Measurement();gateway.measurement=measurement
            args=dict(table='sg_con_pwrgrid_b',object_id='0101110000',measurement_obj_id='0101',measurement_id='11012001',start_time='2021-01-05T00:00:00+08:00',end_time='2021-01-05T00:15:00+08:00')
            response=gateway.query_source_series(**args,data_type=10,step_minutes=15)
            self.assertEqual(measurement.dataset.method,'GenericConMeasure')
            self.assertEqual(measurement.dataset.data_type,10)
            self.assertEqual(response['data']['points'][0]['value'],7.0)
            self.assertFalse(measurement.dataset.semantics_confirmed)
            self.assertIsNone(measurement.dataset.unit)
            refused=gateway.query_source_series(**args,source_method='unknown')
            self.assertEqual(refused['status'],'unavailable')
            self.assertFalse(refused['provenance']['source_request_attempted'])

    def test_snapshot_refresh_rejects_bad_batch_without_replacing_valid_snapshot(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);path=self.fixture(root);gateway=Gateway.from_file(path)
            before=gateway.list_source_tables()['provenance']['metadata_snapshot']
            file=root/'metadata'/'sg_con_pwrgrid_b.csv';original=file.read_bytes()
            file.write_bytes(original+b"'broken'\n")
            with self.assertRaises(ValueError):gateway.list_source_tables(refresh=True)
            self.assertEqual(gateway.list_source_tables()['provenance']['metadata_snapshot'],before)
            self.assertEqual(gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101110000'})['data']['rows'][0]['NAME'],'北京电网')
            file.write_bytes(original.replace('北京电网'.encode('gb18030'),'源侧新名称'.encode('gb18030')))
            after=gateway.list_source_tables(refresh=True)['provenance']['metadata_snapshot']
            self.assertNotEqual(after,before)
            self.assertEqual(gateway.query_source_metadata('sg_con_pwrgrid_b',filters={'ID':'0101110000'})['data']['rows'][0]['NAME'],'源侧新名称')

    def test_offline_source_preserves_identity_and_distinguishes_cache_from_access(self):
        from data_gateway.measurement import SourceError
        class Measurement:
            calls = 0
            offline = False
            def query_series(self, dataset, start, end, timeout=None):
                self.calls += 1
                if self.offline:
                    raise SourceError('source_connection_error', 'Cannot connect to configured measurement provider')
                return [{'time': start.isoformat(), 'value': 12.5, 'valid': True}]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); path = self.fixture(root)
            config = json.loads(path.read_text()); config['limits']['cache_path'] = 'cache.sqlite3'
            path.write_text(json.dumps(config))
            gateway = Gateway.from_file(path); measurement = Measurement(); gateway.measurement = measurement
            args = dict(table='sg_con_pwrgrid_b', object_id='0101110000', measurement_obj_id='0101', measurement_id='11012001',
                        start_time='2021-01-05T00:00:00+08:00', end_time='2021-01-05T00:01:00+08:00')
            fresh = gateway.query_source_statistics(**args)
            self.assertEqual(fresh['provenance']['source_access']['status'], 'succeeded')
            measurement.offline = True
            cached = gateway.query_source_statistics(**args)
            self.assertEqual(cached['data'][0]['result']['data']['count'], 1)
            self.assertEqual(cached['provenance']['source_access']['status'], 'not_attempted')
            self.assertFalse(cached['provenance']['source_request_attempted'])
            self.assertFalse(cached['provenance']['measurement_availability_verified'])
            self.assertEqual(measurement.calls, 1)
            self.assertEqual(gateway.list_source_tables()['status'], 'ok')
            self.assertEqual(gateway.query_source_metadata('sg_con_pwrgrid_b', query='北京')['data']['total'], 1)
            for call in (lambda: gateway.query_source_series(**args),
                         lambda: gateway.query_source_statistics(**args, cache_mode='bypass'),
                         lambda: gateway.query_source_statistics(**args, cache_mode='refresh')):
                response = call()
                actual = response['data'][0]['result'] if response.get('data') and isinstance(response['data'], list) else response
                self.assertEqual(response['status'], 'error')
                self.assertIsNone(actual['data'])
                self.assertIn('source_connection_error', [g['reason'] for g in actual['gaps']])
                self.assertEqual(response['provenance']['source_access']['status'], 'failed')
                self.assertEqual(actual['provenance']['source_access']['failed_requests'], 1)
                self.assertEqual(actual['provenance']['object_name'], '北京电网')
                self.assertEqual(actual['provenance']['indicator'], '电网发电有功')
                self.assertFalse(response['provenance']['measurement_availability_verified'])
            missing = gateway.query_source_series(**{**args, 'object_id': 'unknown'})
            self.assertFalse(missing['provenance']['source_request_attempted'])
            self.assertEqual(measurement.calls, 4)

    def test_successful_empty_source_response_is_not_a_connection_failure(self):
        class EmptyMeasurement:
            def query_series(self, dataset, start, end, timeout=None):
                return []
        with tempfile.TemporaryDirectory() as directory:
            gateway = Gateway.from_file(self.fixture(Path(directory))); gateway.measurement = EmptyMeasurement()
            response = gateway.query_source_series('sg_con_pwrgrid_b', '0101110000', '0101', '11012001',
                '2021-01-05T00:00:00+08:00', '2021-01-05T00:01:00+08:00')
            self.assertEqual(response['status'], 'unavailable')
            self.assertEqual(response['provenance']['source_access']['status'], 'succeeded')
            self.assertFalse(response['provenance']['measurement_availability_verified'])
            self.assertIn('no_records', [g['reason'] for g in response['gaps']])

    def test_standard_mcp_keeps_directory_when_measurement_endpoint_is_unavailable(self):
        import asyncio
        import socket
        from data_gateway.client import connect
        async def execute(path):
            async with connect(path) as session:
                tables = await session.call_tool('list_source_tables', {})
                self.assertEqual(tables.structuredContent['status'], 'ok')
                args = dict(table='sg_con_pwrgrid_b', object_id='0101110000', measurement_obj_id='0101', measurement_id='11012001',
                            start_time='2021-01-05T00:00:00+08:00', end_time='2021-01-05T00:01:00+08:00', step_minutes=1)
                response = await session.call_tool('query_source_series', args)
                self.assertTrue(response.isError)
                value = response.structuredContent
                self.assertEqual(value['status'], 'error')
                self.assertIn(value['gaps'][0]['reason'], {'source_connection_error', 'source_timeout'})
                self.assertEqual(value['provenance']['source_access']['failed_requests'], 1)
                self.assertEqual(value['provenance']['object_name'], '北京电网')
                self.assertIsNone(value['data'])
                rows = await session.call_tool('query_source_metadata', {'table':'sg_con_pwrgrid_b','query':'北京'})
                self.assertEqual(rows.structuredContent['data']['total'], 1)
        # Bound without listening: reserve a local unavailable endpoint, never contact the research server.
        with tempfile.TemporaryDirectory() as directory, socket.socket() as endpoint:
            endpoint.bind(('127.0.0.1', 0))
            path = self.fixture(Path(directory)); config = json.loads(path.read_text())
            config['measurement'].update(host='127.0.0.1', port=endpoint.getsockname()[1], timeout_seconds=0.2)
            path.write_text(json.dumps(config))
            asyncio.run(execute(path))
