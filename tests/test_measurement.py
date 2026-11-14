from datetime import timedelta
import importlib
import json
from pathlib import Path
import socket
import sys
import threading
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from data_gateway.contracts import Dataset, MeasurementConfig, parse_time
from data_gateway.measurement import MeasurementHistoryService, SourceError, parse_payload


class MeasurementTests(unittest.TestCase):
    def dataset(self):
        return Dataset(id='sample', object_name='sample', indicator='unknown', backend='measurement',
                       object_id='0101110000', measurement_id='11012001', source_id='0021110000', step_minutes=15)

    def raw(self, values, code=200):
        return ('{"code":' + str(code) + ',"message":"ok","result":{{"sgDevId":"0101110000"}:' + json.dumps(values) + '}}\r\nelapsed: 1 ms.\r\ndubbo>').encode()

    def test_transport_real_socket_and_request_conversion(self):
        listener = socket.socket()
        listener.bind(('127.0.0.1', 0))
        listener.listen(1)
        self.addCleanup(listener.close)
        captured = []
        def serve():
            with listener.accept()[0] as conn:
                request = b''
                while not request.endswith(b'\r\n'):
                    request += conn.recv(4096)
                captured.append(request)
                raw = self.raw([{'time': 1609776000000, 'value': 0, 'isNull': 1},
                                {'time': 1609776900000, 'isNull': 0},
                                {'time': 1609779600000, 'value': 99, 'isNull': 1}])
                for chunk in [b'dubbo>\r\n', raw[:40], raw[40:-3], raw[-3:]]:
                    conn.sendall(chunk)
        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        service = MeasurementHistoryService(MeasurementConfig(mode='dubbo_diagnostic', host='127.0.0.1', port=listener.getsockname()[1]))
        points = service.query_series(self.dataset(), parse_time('2021-01-05T00:00:00+08:00'), parse_time('2021-01-05T01:00:00+08:00'))
        thread.join(timeout=2)
        self.assertEqual(len(points), 2)  # end exclusive
        self.assertEqual(points[0]['value'], 0)
        self.assertFalse(points[1]['valid'])
        self.assertIn(b'"endTime":1609779599999', captured[0])
        self.assertIn(b'"class":"dcloud.bigdata.measure.MeasDataRequest"', captured[0])

    def test_greeting_coalesced_with_payload(self):
        self.assertEqual(parse_payload(b'dubbo>\r\n' + self.raw([])), {'{"sgDevId": "0101110000"}': []})

    def test_device_query_uses_same_module_and_keeps_station(self):
        class Transport:
            calls = []
            def invoke(transport, service, method, request, timeout=None):
                transport.calls.append((service, method, request))
                key = {'sgDevId': '001101', 'sgStId': '0001'}
                return (json.dumps({'code': 200, 'result': {json.dumps(key): [
                    {'time': 1609776000000, 'value': 0, 'isNull': 1}]}}) + '\r\ndubbo>').encode()
        transport = Transport()
        dataset = Dataset(id='unit.power', object_name='测试机组', indicator='有功功率', backend='measurement',
                          object_id='001101', station_id='0001', measurement_id='0002',
                          service='dcloud.bigdata.measure.DevMeasureHis', method='GeneratorDevMeasure')
        source = MeasurementHistoryService(MeasurementConfig(mode='dubbo_diagnostic'), transport)
        points = source.query_series(dataset, parse_time('2021-01-05T00:00:00+08:00'), parse_time('2021-01-05T01:00:00+08:00'))
        self.assertEqual(points[0]['value'], 0)
        service, method, request = transport.calls[0]
        self.assertEqual(service, 'dcloud.bigdata.measure.DevMeasureHis')
        self.assertEqual(method, 'GeneratorDevMeasure')
        self.assertEqual(request['ids'], [{'sgDevId': '001101', 'sgStId': '0001'}])

    def test_device_response_can_omit_station(self):
        class Transport:
            def invoke(self, service, method, request, timeout=None):
                return (json.dumps({'code': 200, 'result': {json.dumps({'sgDevId': '001101'}): [{'time': 1609776000000, 'value': 0, 'isNull': 1}]}})+'\ndubbo>').encode()
        dataset = Dataset(id='unit.power', object_name='unit', indicator='power', backend='measurement', object_id='001101', station_id='0001', measurement_id='0002', service='dcloud.bigdata.measure.DevMeasureHis', method='GeneratorDevMeasure')
        source = MeasurementHistoryService(MeasurementConfig(mode='dubbo_diagnostic'), Transport())
        self.assertEqual(source.query_series(dataset, parse_time('2021-01-05T00:00:00+08:00'), parse_time('2021-01-05T01:00:00+08:00'))[0]['value'], 0)

    def test_device_rejects_unrequested_station_and_duplicate_identity(self):
        class Transport:
            def __init__(self, keys): self.keys = keys
            def invoke(self, service, method, request, timeout=None):
                return (json.dumps({'code': 200, 'result': {json.dumps(k): [{'time': 1609776000000, 'value': 0, 'isNull': 1}] for k in self.keys}})+'\ndubbo>').encode()
        base = dict(id='unit.power', object_name='unit', indicator='power', backend='measurement', object_id='001101', measurement_id='0002', service='dcloud.bigdata.measure.DevMeasureHis', method='GeneratorDevMeasure')
        start = parse_time('2021-01-05T00:00:00+08:00'); end = parse_time('2021-01-05T01:00:00+08:00')
        cases = [(None, [{'sgDevId': '001101', 'sgStId': 'other'}]), ('0001', [{'sgDevId': '001101'}, {'sgDevId': '001101', 'sgStId': '0001'}])]
        for station, keys in cases:
            with self.subTest(station=station), self.assertRaises(SourceError):
                MeasurementHistoryService(MeasurementConfig(mode='dubbo_diagnostic'), Transport(keys)).query_series(Dataset(**base, station_id=station), start, end)

    def test_line_request_rejects_station_and_sync_condenser_is_supported(self):
        from data_gateway.measurement import METHODS
        self.assertIn('SyncCondenserDevMeasure', METHODS['dcloud.bigdata.measure.DevMeasureHis'])
        with self.assertRaises(ValueError):
            Dataset(id='line', object_name='线路', indicator='有功', backend='measurement', object_id='1210001',
                    measurement_id='0002', station_id='0001', service='dcloud.bigdata.measure.DevMeasureHis', method='AclineDevMeasure')

    def test_business_error_and_truncated_response(self):
        with self.assertRaisesRegex(SourceError, '401'):
            parse_payload(self.raw([], 401))
        with self.assertRaises(SourceError):
            parse_payload(b'broken')
        self.assertEqual(parse_payload(self.raw([], 302)), {})


if __name__ == '__main__':
    unittest.main()
