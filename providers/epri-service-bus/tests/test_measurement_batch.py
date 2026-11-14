import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from epri_service_bus.measurement import SourceError

SERVICE = 'dcloud.bigdata.measure.ConMeasureHis'
METHOD = 'PwrgridConMeasure'


class Transport:
    def __init__(self):
        self.calls = []
        self.fail = set()
        self.discoveries = 0

    def discover(self, timeout=None):
        self.discoveries += 1
        return {SERVICE:{METHOD:'dcloud.bigdata.measure.MeasDataRequest'},
                'dcloud.bigdata.measure.CalculateConMeasHis':{'PwrgridCalConMeas':'dcloud.bigdata.measure.CalMeasDataRequest'}}

    def invoke(self, service, method, payload, timeout=None):
        self.calls.append(payload)
        if len(self.calls) in self.fail:
            raise SourceError('source_timeout', 'synthetic timeout')
        return json.dumps({'code':200, 'result':{json.dumps(obj):[{'time':payload['startTime'], 'value':0,'isNull':1}]
            for obj in payload['ids']}}).encode()+b'\ndubbo>'


class BatchTests(unittest.TestCase):
    def setUp(self):
        from data_gateway.contracts import Settings
        self.transport = Transport()
        settings = Settings(measurement={'mode':'dubbo_diagnostic'}, limits={'cache_path':None})
        self.gateway = SimpleNamespace(limits=settings.limits, catalog=SimpleNamespace(settings=settings),
            measurement=SimpleNamespace(transport=self.transport))
        self.request = {'ids':[{'sgDevId':f'{i:04d}'} for i in range(101)], 'measType':'test',
            'startTime':'2021-01-01T00:00:00+08:00', 'endTime':'2021-01-01T01:00:00+08:00',
            'interval':1,'timeSpace':15}

    def query(self, **kwargs):
        from epri_service_bus.measurement_batch import query_batch
        return query_batch(self.gateway, SERVICE, METHOD, self.request, **kwargs)

    def test_object_chunks_resume_without_repeat(self):
        first = self.query(max_chunks=1)
        self.assertEqual(len(self.transport.calls[0]['ids']), 50)
        self.assertEqual(first['data']['next_offset'], 1)
        second = self.query(offset=1, plan_id=first['data']['plan_id'])
        self.assertIsNone(second['data']['next_offset'])
        self.assertEqual([len(c['ids']) for c in self.transport.calls], [50,50,1])
        self.assertEqual(self.transport.discoveries, 2)
        self.assertEqual(first['data']['chunks'][0]['result']['data']['objects'][0]['records'][0]['value'],0)
        self.assertEqual(first['status'],'partial')
        self.request['measType'] = 'changed'
        with self.assertRaisesRegex(ValueError, 'plan'):
            self.query(offset=1, plan_id=first['data']['plan_id'])
        self.assertEqual(len(self.transport.calls), 3)

    def test_time_chunks_are_adjacent_and_total_scan_is_bounded(self):
        self.request['ids'] = [{'sgDevId':'0001'}]
        self.gateway.limits.max_scan_points = 30
        response = self.query()
        self.assertEqual(len(self.transport.calls),1)
        first = self.transport.calls[0]
        self.assertEqual(first['endTime']-first['startTime']+1, 30*60000)
        next_page = self.query(offset=response['data']['next_offset'],plan_id=response['data']['plan_id'])
        self.assertEqual(self.transport.calls[1]['startTime'], first['endTime']+1)
        self.assertIsNone(next_page['data']['next_offset'])

    def test_failure_preserves_other_chunks_and_does_not_retry(self):
        self.transport.fail = {2}
        response = self.query()
        self.assertEqual(len(self.transport.calls),3)
        self.assertEqual(response['data']['failed_chunks'],[1])
        self.assertEqual(response['data']['record_count'],51)
        self.assertEqual(response['provenance']['source_access']['failed_requests'],1)
        self.assertEqual(response['data']['chunks'][1]['result']['gaps'][0]['reason'],'source_timeout')

    def test_duplicate_objects_rejected_before_discovery(self):
        self.request['ids'].append(self.request['ids'][0])
        with self.assertRaises(ValueError): self.query()
        self.assertEqual(self.transport.discoveries,0)

    def test_output_budget_stops_before_next_chunk(self):
        self.gateway.limits.max_output_points = 50
        response = self.query()
        self.assertEqual(response['data']['record_count'],50)
        self.assertLessEqual(response['data']['record_count'],50)
        self.assertIsNotNone(response['data']['next_offset'])

    def test_features_keep_original_window(self):
        from epri_service_bus.measurement_batch import query_batch
        self.request.pop('interval'); self.request.pop('timeSpace')
        self.request['dataSourceId'] = 'source'
        response = query_batch(self.gateway,'dcloud.bigdata.measure.CalculateConMeasHis','PwrgridCalConMeas',self.request)
        self.assertEqual(len(self.transport.calls),3)
        self.assertTrue(all(c['endTime']-c['startTime']+1==3600000 for c in self.transport.calls))
        self.assertIsNone(response['data']['next_offset'])
        self.assertIsNone(response['data']['scan_points_estimate'])

    def test_time_budget_returns_unexecuted_cursor_and_passes_remaining_timeout(self):
        clock = [0.0]
        original = self.transport.invoke
        observed = []
        def invoke(*args, timeout=None):
            observed.append(timeout)
            response = original(*args, timeout=timeout)
            clock[0] += 2
            return response
        self.transport.invoke = invoke
        self.gateway.limits.max_query_seconds = 1
        with patch('epri_service_bus.measurement_batch.time.monotonic', side_effect=lambda: clock[0]):
            response = self.query()
        self.assertEqual(observed, [1])
        self.assertEqual(response['data']['next_offset'],1)
        self.assertEqual(response['data']['record_count'],50)
        self.assertEqual(response['gaps'][-1]['scope']['stop_reason'],'time_budget')

    def test_source_overflow_is_explicit_and_keeps_earlier_data(self):
        original = self.transport.invoke
        def invoke(service, method, payload, timeout=None):
            raw = original(service, method, payload, timeout)
            if len(self.transport.calls) == 2:
                return json.dumps({'code':200, 'result':{json.dumps(payload['ids'][0]):[{'value':1}]*5001}}).encode()+b'\ndubbo>'
            return raw
        self.transport.invoke = invoke
        response = self.query()
        self.assertEqual(response['data']['failed_chunks'],[1])
        self.assertEqual(response['data']['record_count'],51)
        self.assertEqual(response['provenance']['source_access']['successful_requests'],2)
        self.assertEqual(response['provenance']['source_access']['failed_requests'],1)
        self.assertEqual(response['data']['chunks'][1]['result']['gaps'][0]['reason'],'source_response_limit')

    def test_missing_or_changed_plan_is_rejected_before_source_access(self):
        first = self.query(max_chunks=1)
        self.gateway.limits.max_output_points -= 1
        with self.assertRaises(ValueError):
            self.query(offset=1,plan_id=first['data']['plan_id'])
        with self.assertRaises(ValueError):
            self.query(offset=1)
        self.assertEqual(self.transport.discoveries,1)

    def test_discovery_failure_is_resumable(self):
        self.transport.discover = lambda timeout=None: (_ for _ in ()).throw(SourceError('source_timeout','fixture'))
        response = self.query()
        self.assertEqual(response['status'],'error')
        self.assertEqual(response['data']['next_offset'],0)
        self.assertEqual(response['provenance']['source_access']['attempted_requests'],0)
        self.assertFalse(self.transport.calls)

    def test_invalid_late_object_and_seconds_scan_are_rejected_before_discovery(self):
        self.request['ids'][-1]['sgDevId']=' '
        with self.assertRaises(ValueError): self.query()
        self.assertEqual(self.transport.discoveries,0)
        self.request['ids']=[{'sgDevId':'0001'}]
        self.request['interval']=101
        self.gateway.limits.max_scan_points=10
        with self.assertRaisesRegex(ValueError,'scan'):
            self.query()
        self.assertEqual(self.transport.discoveries,0)

    def test_discovery_transport_honors_page_timeout(self):
        from epri_service_bus.measurement import DubboDiagnosticTransport
        transport = DubboDiagnosticTransport(self.gateway.catalog.settings.measurement)
        durations = []
        def exchange(command, timeout=None):
            durations.append(timeout)
            return b'dcloud.bigdata.measure.ConMeasureHis' if command == b'ls\r\n' else b'com.alibaba.fastjson.JSONObject PwrgridConMeasure(dcloud.bigdata.measure.MeasDataRequest)'
        with patch.object(transport,'_exchange',side_effect=exchange):
            transport.discover(timeout=0.5)
        self.assertEqual(len(durations),2)
        self.assertTrue(all(0 < duration <= 0.5 for duration in durations))
