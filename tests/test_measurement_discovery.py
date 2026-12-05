import asyncio
import json
import tempfile
import unittest
from pathlib import Path

from data_gateway.service import Gateway
from data_gateway.measurement import SourceError

PREFIX = 'dcloud.bigdata.measure.'


class Provider:
    def __init__(self):
        self.invocations = []
        self.records = [{'time': '2021-01-05 00:00:00', 'isNull': 1, 'value': 0,
                         'problemType': 7, 'collectTime': '2021-01-05 00:00:01'}]

    def discover(self):
        return {PREFIX+'ConMeasureHis': {'PwrgridConMeasure': PREFIX+'MeasDataRequest'},
                PREFIX+'DevMeasureHis': {'PwrgridFMeasure': PREFIX+'MeasDataRequest',
                                         'BusbarDevMeasure': PREFIX+'MeasDataRequest'},
                PREFIX+'CalculateConMeasHis': {'PwrgridCalConMeas': PREFIX+'CalMeasDataRequest'},
                PREFIX+'CalculateDevMeasHis': {'BusbarCalDevMeasure': PREFIX+'CalMeasDataRequest'}}

    def invoke(self, service, method, request, timeout=None):
        self.invocations.append((service, method, request))
        return (json.dumps({'code': 200, 'result': {json.dumps(obj): self.records for obj in request['ids']}})+'\ndubbo>').encode()


class MeasurementDiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.config = Path(self.tmp.name)/'gateway.json'
        self.config.write_text(json.dumps({'measurement': {'mode': 'dubbo_diagnostic'},
                                           'tool_selection': {'toolsets': {'epri_test_measurements': True}},
                                           'limits': {'cache_path': None}, 'datasets': []}))
        self.gateway = Gateway.from_file(self.config)
        self.provider = Provider();self.gateway.measurement.transport = self.provider
        self.args = dict(service=PREFIX+'ConMeasureHis', method='PwrgridConMeasure', request={
            'ids': [{'sgDevId': '0101110000'}], 'measType': '11012001',
            'startTime': '2021-01-05T00:00:00+08:00', 'endTime': '2021-01-05T00:01:00+08:00',
            'interval': 1, 'timeSpace': 1, 'dataType': 0})

    def test_discovery_covers_live_services_and_explains_metadata_gaps(self):
        r = self.gateway.discover_measurement_services()
        self.assertEqual(r['status'], 'ok')
        self.assertEqual(len(r['data']['services']), 4)
        self.assertEqual(r['data']['method_count'], 5)
        self.assertFalse(r['provenance']['measurement_availability_verified'])
        self.assertEqual(r['data']['metadata_discovery']['tools'], [])
        for service in r['data']['services']:
            for method in service['methods']:
                self.assertTrue(method['callable'])
                self.assertIn('parameters', method)
                self.assertIn('constraints', method)

    def test_exact_keys_without_csv_and_batch_preserve_zero_quality_and_station(self):
        self.args['request']['ids'].append({'sgDevId': '0101990000', 'sgStId': 'station'})
        r = self.gateway.query_measurement_history(**self.args)
        self.assertEqual(r['status'], 'partial')
        self.assertEqual(len(r['data']['objects']), 2)
        self.assertEqual(r['data']['objects'][0]['records'][0]['value'], 0)
        self.assertEqual(r['data']['objects'][0]['records'][0]['problemType'], 7)
        req = self.provider.invocations[0][2]
        self.assertEqual(req['class'], PREFIX+'MeasDataRequest')
        self.assertEqual(req['ids'][1]['sgStId'], 'station')
        self.assertEqual(req['endTime']-req['startTime'], 59999)
        self.assertEqual(r['provenance']['source_access']['status'], 'succeeded')
        self.assertFalse(r['provenance']['served_from_cache'])

    def test_device_response_without_station_matches_only_unique_device(self):
        self.args['service'] = PREFIX+'DevMeasureHis'; self.args['method'] = 'BusbarDevMeasure'
        self.args['request']['ids'] = [{'sgDevId': 'device', 'sgStId': 'station'}]
        self.provider.invoke = lambda *a, **kw: (json.dumps({'code': 200, 'result': {json.dumps({'sgDevId': 'device'}): self.provider.records}})+'\ndubbo>').encode()
        r = self.gateway.query_measurement_history(**self.args)
        self.assertEqual(r['status'], 'partial')
        self.assertEqual(len(r['data']['objects']), 1)
        self.assertEqual(r['data']['objects'][0]['object'], {'sgDevId': 'device'})
        self.provider.invoke = lambda *a, **kw: (json.dumps({'code': 200, 'result': {json.dumps({'sgDevId': 'device', 'sgStId': 'wrong'}): self.provider.records}})+'\ndubbo>').encode()
        self.assertEqual(self.gateway.query_measurement_history(**self.args)['status'], 'error')
        self.provider.invoke = lambda *a, **kw: (json.dumps({'code': 200, 'result': {json.dumps({'sgDevId': 'device'}): self.provider.records}})+'\ndubbo>').encode()
        self.args['request']['ids'].append({'sgDevId': 'device', 'sgStId': 'other'})
        self.assertEqual(self.gateway.query_measurement_history(**self.args)['status'], 'error')

    def test_features_use_native_dto_and_preserve_precomputed_fields(self):
        self.provider.records = [{'average': 12, 'max_value': 19, 'integral_power': 123,
                                  'create_time': '2021-01-01'}]
        a = self.args;a['service'] = PREFIX+'CalculateConMeasHis';a['method'] = 'PwrgridCalConMeas'
        a['request'].pop('interval');a['request'].pop('timeSpace');a['request']['dataSourceId'] = '0021110000'
        r = self.gateway.query_measurement_history(**a)
        self.assertEqual(r['data']['objects'][0]['records'][0]['integral_power'], 123)
        self.assertEqual(self.provider.invocations[0][2]['class'], PREFIX+'CalMeasDataRequest')
        self.assertEqual(r['calculation']['location'], 'source')

    def test_seconds_do_not_pass_through_minute_resampling(self):
        self.args['service'] = PREFIX+'DevMeasureHis';self.args['method'] = 'PwrgridFMeasure'
        self.args['request']['interval'] = 101
        r = self.gateway.query_measurement_history(**self.args)
        self.assertEqual(self.provider.invocations[0][2]['interval'], 101)
        self.assertEqual(r['data']['objects'][0]['records'], self.provider.records)

    def test_rejects_unadvertised_methods_invalid_modes_and_unbounded_request(self):
        for changes in [{'method': 'PlantConMeasure'}, {'method': 'process_request'}, {'service': 'evil'}]:
            with self.assertRaises(ValueError):self.gateway.query_measurement_history(**{**self.args, **changes})
        self.assertEqual(self.provider.invocations, [])
        for changes in [{'timeSpace': 0}, {'interval': 5, 'timeSpace': 1}, {'dataType': 50},
                        {'ids': [{'sgDevId': 123}]}, {'class': 'evil'}, {'ids': []}]:
            with self.assertRaises(ValueError):
                self.gateway.query_measurement_history(**{**self.args, 'request': {**self.args['request'], **changes}})
        self.assertEqual(self.provider.invocations, [])

    def test_empty_and_failed_source_are_distinct(self):
        self.provider.records = []
        r = self.gateway.query_measurement_history(**self.args)
        self.assertEqual(r['status'], 'unavailable')
        self.assertEqual(r['gaps'][0]['reason'], 'no_records')
        self.assertEqual(r['provenance']['source_access']['status'], 'succeeded')
        def fail(*a, **kw):raise SourceError('source_timeout', 'Timeout')
        self.provider.invoke = fail
        r = self.gateway.query_measurement_history(**self.args)
        self.assertEqual(r['status'], 'error')
        self.assertEqual(r['provenance']['source_access']['status'], 'failed')

    def test_standard_mcp_lists_new_tools_and_typed_request_schema(self):
        from data_gateway.server import create_server
        async def run():
            tools = {t.name: t for t in await create_server(self.gateway).list_tools()}
            self.assertIn('discover_measurement_services', tools)
            self.assertIn('query_measurement_history', tools)
            schema = tools['query_measurement_history'].inputSchema
            self.assertIn('request', schema['properties'])
            self.assertIn('ids', json.dumps(schema))
        asyncio.run(run())

    def test_transport_discovery_retains_unknown_dto_as_a_visible_gap(self):
        from data_gateway.measurement import DubboDiagnosticTransport
        transport=DubboDiagnosticTransport(self.gateway.catalog.settings.measurement)
        def exchange(command, timeout=None):
            if command == b'ls\r\n':return (PREFIX+'ConMeasureHis\ndubbo>').encode()
            return ('com.alibaba.fastjson.JSONObject NewReadQuery(example.UnknownRequest)\n'
                    'com.alibaba.fastjson.JSONObject PwrgridConMeasure('+PREFIX+'MeasDataRequest)\ndubbo>').encode()
        transport._exchange=exchange
        methods=transport.discover()[PREFIX+'ConMeasureHis']
        self.assertEqual(methods['NewReadQuery'], 'example.UnknownRequest')
