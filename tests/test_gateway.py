import copy
import importlib
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))


class GatewayTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        self.points = [
            {'time': '2024-07-01T00:00:00+08:00', 'value': 0, 'valid': True},
            {'time': '2024-07-01T00:15:00+08:00', 'value': 8, 'valid': True},
            {'time': '2024-07-01T00:30:00+08:00', 'value': None, 'valid': False},
            {'time': '2024-07-01T00:45:00+08:00', 'value': 4, 'valid': True},
        ]
        self.catalog = {'measurement': {'mode': 'disabled'}, 'limits': {'max_output_points': 100}, 'datasets': [
            {'id': 'load', 'kind': 'timeseries', 'object_name': '测试电网', 'indicator': '用电负荷', 'aliases': ['负荷'],
             'unit': 'MW', 'value_kind': 'power', 'step_minutes': 15, 'backend': 'local', 'path': 'load.json',
             'semantics_confirmed': True, 'origin': 'synthetic'},
            {'id': 'weather', 'kind': 'timeseries', 'object_name': '测试电网', 'indicator': '气温', 'unit': 'C', 'backend': 'unavailable'}]}
        self.save()

    def save(self):
        (self.root / 'load.json').write_text(json.dumps(self.points))
        (self.root / 'gateway.json').write_text(json.dumps(self.catalog))

    def gateway(self):
        self.assertTrue((Path(__file__).resolve().parents[1] / 'src/data_gateway/service.py').exists(), 'gateway not implemented')
        return importlib.import_module('data_gateway.service').Gateway.from_file(self.root / 'gateway.json')

    def window(self):
        return {'data_ref': 'load', 'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-01T01:00:00+08:00'}

    def test_series_summary_uses_the_entire_normalized_grid_and_separates_quantity_kinds(self):
        self.points[2].update(valid=True, value=8)
        self.save()
        response = self.gateway().get_operation_series(**self.window())
        summary = response['calculation']['sample_summary']
        self.assertEqual(summary['valid_points'], 4)
        self.assertEqual(summary['maximum'], 8)
        self.assertEqual(summary['maximum_times'], [p['time'] for p in self.points[1:3]])
        self.assertTrue(summary['maximum_times_complete'])
        self.assertEqual(summary['rectangular_estimate']['value'], 5.0)
        self.assertEqual(summary['rectangular_estimate']['unit'], 'MWh')
        self.assertNotIn('interval_sum', summary)
        self.catalog['datasets'][0].update(value_kind='energy', unit='MWh')
        self.save()
        energy = self.gateway().get_operation_series(**self.window())['calculation']['sample_summary']
        self.assertEqual(energy['interval_sum']['value'], 20)
        self.assertNotIn('rectangular_estimate', energy)
        self.catalog['datasets'][0]['unit'] = 'MW'
        self.save()
        unknown = self.gateway().get_operation_series(**self.window())['calculation']['sample_summary']
        self.assertNotIn('interval_sum', unknown)
        self.assertNotIn('rectangular_estimate', unknown)

    def test_series_claims_require_verified_meaning_and_exact_grid_boundaries(self):
        self.assertNotIn('sample_summary', self.gateway().get_operation_series(**self.window())['calculation'])
        self.points[2].update(valid=True, value=1)
        self.save()
        clipped = {**self.window(), 'end_time': '2024-07-01T00:51:00+08:00'}
        response = self.gateway().get_operation_series(**clipped)
        self.assertEqual(response['calculation']['valid_points'], 4)
        self.assertNotIn('sample_summary', response['calculation'])
        self.catalog['datasets'][0]['semantics_confirmed'] = False
        self.save()
        self.assertNotIn('sample_summary', self.gateway().get_operation_series(**self.window())['calculation'])

    def test_tied_peak_list_is_bounded_and_marks_omissions(self):
        self.catalog['datasets'][0]['step_minutes'] = 1
        self.points = [{'time': f'2024-07-01T00:{i:02d}:00+08:00', 'valid': True, 'value': 0}
                       for i in range(60)]
        self.save()
        response = self.gateway().get_operation_series(**self.window())
        summary = response['calculation']['sample_summary']
        self.assertEqual(len(response['data']['points']), 60)
        self.assertEqual(summary['maximum_time_count'], 60)
        self.assertEqual(len(summary['maximum_times']), 16)
        self.assertFalse(summary['maximum_times_complete'])

    def test_catalog_miss_suggests_only_same_object_and_kind_without_promoting_candidates(self):
        gateway = self.gateway()
        response = gateway.find_operation_data(query='测试电网 未知量', kind='timeseries')
        self.assertEqual(response['status'], 'unavailable')
        self.assertEqual(response['data'], [])
        scope = response['gaps'][0]['scope']
        self.assertEqual([d['data_ref'] for d in scope['catalog_candidates']], ['load'])
        self.assertFalse(scope['candidates_truncated'])
        for query, kind in [('电网 未知量', 'timeseries'), ('测试电网 未知量', 'records')]:
            miss = gateway.find_operation_data(query=query, kind=kind)
            self.assertNotIn('catalog_candidates', miss['gaps'][0]['scope'])

    def stats(self, gateway, **query):
        response = gateway.get_operation_statistics(queries=[query])
        return response['data'][0]['result'] if response['data'] else response

    def test_daily_source_grid_is_beijing_midnight(self):
        self.points = [{'time': '2024-07-01T00:00:00+08:00', 'value': 20, 'valid': True}]
        self.catalog['datasets'][0]['step_minutes'] = 1440
        self.save()
        response = self.stats(self.gateway(), **{**self.window(), 'end_time': '2024-07-02T00:00:00+08:00'})
        self.assertEqual(response['status'], 'ok')
        self.assertEqual(response['calculation']['off_grid_points'], 0)

    def test_malformed_record_source_does_not_leak_partial_rows(self):
        self.catalog['datasets'].append({'id': 'events', 'kind': 'records', 'object_name': '测试电网', 'indicator': '故障',
                                        'record_type': 'fault', 'backend': 'local', 'path': 'events.json', 'origin': 'synthetic'})
        (self.root / 'events.json').write_text(json.dumps([
            {'time': '2024-07-01T00:30:00+08:00', 'object_name': '测试电网'}, 'invalid']))
        self.save()
        response = self.gateway().query_operation_records('fault', '测试电网', self.window()['start_time'], self.window()['end_time'])
        self.assertEqual(response['status'], 'error')
        self.assertIsNone(response['data'])

    def test_discovery_has_semantics_and_unavailable_capability(self):
        gateway = self.gateway()
        response = gateway.find_operation_data(query='负荷')
        self.assertEqual(response['data'][0]['data_ref'], 'load')
        self.assertEqual(response['data'][0]['unit'], 'MW')
        self.assertNotIn('host', json.dumps(response))
        unavailable = gateway.get_operation_series(**{**self.window(), 'data_ref': 'weather'})
        self.assertEqual(unavailable['status'], 'unavailable')
        self.assertEqual(unavailable['gaps'][0]['reason'], 'source_not_connected')

    def test_statistics_keep_zero_and_flag_missing(self):
        result = self.stats(self.gateway(), **self.window(), statistics=['max', 'min', 'mean', 'count'])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['data']['min']['value'], 0)
        self.assertEqual(result['data']['max']['value'], 8)
        self.assertEqual(result['data']['mean'], 4)
        self.assertEqual(result['data']['count'], 3)
        self.assertEqual(result['calculation']['expected_points'], 4)
        self.assertEqual(result['calculation']['valid_points'], 3)
        self.assertNotIn('points', result['data'])

    def test_daily_aggregation_is_not_sampling(self):
        result = self.stats(self.gateway(), **self.window(), resolution='day', statistics=['max'])
        self.assertEqual(len(result['data']['points']), 1)
        self.assertEqual(result['data']['points'][0]['statistics']['max']['value'], 8)
        self.assertEqual(result['data']['points'][0]['status'], 'partial')

    def test_sum_for_energy_only_and_threshold_statistics(self):
        gateway = self.gateway()
        invalid = self.stats(gateway, **self.window(), statistics=['sum'])
        self.assertEqual(invalid['status'], 'unavailable')
        self.assertEqual(invalid['gaps'][0]['reason'], 'statistic_not_supported')
        result = self.stats(gateway, **self.window(), statistics=['above_count'], threshold=4)
        self.assertEqual(result['data']['above_count'], 1)

    def test_empty_unknown_and_invalid_window(self):
        gateway = self.gateway()
        self.assertEqual(self.stats(gateway, **{**self.window(), 'data_ref': 'unknown'})['status'], 'unavailable')
        self.assertEqual(gateway.get_operation_series(**{**self.window(), 'start_time': '2025-01-01T00:00:00+08:00', 'end_time': '2025-01-02T00:00:00+08:00'})['status'], 'unavailable')
        with self.assertRaises(ValueError):
            gateway.get_operation_series(**{**self.window(), 'end_time': self.window()['start_time']})

    def test_output_limit_is_explicit_not_truncation(self):
        self.catalog['limits']['max_output_points'] = 2
        self.save()
        result = self.gateway().get_operation_series(**self.window())
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['gaps'][0]['reason'], 'result_limit_exceeded')
        self.assertIsNone(result['data'])

    def test_local_failure_is_error_not_empty(self):
        (self.root / 'load.json').write_text('bad JSON')
        result = self.stats(self.gateway(), **self.window())
        self.assertEqual(result['status'], 'error')

    def test_non_measurement_contracts_and_local_records(self):
        self.catalog['datasets'].append({'id': 'events', 'kind': 'records', 'object_name': '测试电网', 'indicator': '故障事件',
                                        'record_type': 'fault', 'backend': 'local', 'path': 'events.json', 'origin': 'synthetic', 'semantics_confirmed': True})
        (self.root / 'events.json').write_text(json.dumps([{'id': 'e1', 'time': '2024-07-01T00:30:00+08:00', 'object_name': '测试电网', 'title': '测试事件'}]))
        self.save()
        gateway = self.gateway()
        records = gateway.query_operation_records(record_type='fault', object_name='测试电网', start_time=self.window()['start_time'], end_time=self.window()['end_time'])
        self.assertEqual(records['status'], 'ok')
        self.assertEqual(records['data'][0]['id'], 'e1')
        self.assertEqual(gateway.get_network_snapshot(object_name='测试电网', at_time=self.window()['start_time'])['status'], 'unavailable')
        self.assertEqual(gateway.search_operation_documents(query='保供')['status'], 'unavailable')

    def test_unconfirmed_record_semantics_are_partial(self):
        self.catalog['datasets'].append({'id': 'events', 'kind': 'records', 'object_name': '测试电网', 'indicator': '事件',
                                        'record_type': 'fault', 'backend': 'local', 'path': 'events.json', 'origin': 'synthetic'})
        (self.root / 'events.json').write_text(json.dumps([{'time': '2024-07-01T00:30:00+08:00', 'object_name': '测试电网'}]))
        self.save()
        response = self.gateway().query_operation_records('fault', '测试电网', self.window()['start_time'], self.window()['end_time'])
        self.assertEqual(response['status'], 'partial')
        self.assertEqual(response['gaps'][0]['reason'], 'metadata_unconfirmed')

    def test_streaming_measurement_chunks_and_cache(self):
        from datetime import timedelta
        from data_gateway.catalog import Catalog
        from data_gateway.service import Gateway
        self.catalog['measurement']['mode'] = 'dubbo_diagnostic'
        self.catalog['limits']['chunk_days'] = 1
        self.catalog['datasets'][0].update(backend='measurement', object_id='0101', measurement_id='1101', interval_minutes=15)
        self.save()
        class Source:
            calls = 0
            def query_series(self, dataset, start, end, timeout=None):
                self.calls += 1
                points = []
                while start < end:
                    points.append({'time': start.isoformat(), 'value': 10 if self.calls == 1 else 20, 'valid': True})
                    start += timedelta(minutes=15)
                return points
        source = Source()
        gateway = Gateway(Catalog.from_file(self.root / 'gateway.json'), source)
        query = {**self.window(), 'end_time': '2024-07-03T00:00:00+08:00'}
        response = self.stats(gateway, **query)
        self.assertEqual(response['status'], 'ok')
        self.assertEqual(response['data']['max']['value'], 20)
        self.assertEqual(response['data']['mean'], 15)
        self.assertEqual(source.calls, 2)
        cached = self.stats(gateway, **query)
        self.assertTrue(cached['calculation']['cache_hit'])
        self.assertEqual(source.calls, 2)
        self.assertNotEqual(cached['provenance']['request_id'], response['provenance']['request_id'])
        self.assertEqual(cached['provenance']['source_query_id'], response['provenance']['request_id'])

    def test_statistics_use_source_interval_not_display_sampling(self):
        from data_gateway.catalog import Catalog
        from data_gateway.service import Gateway
        from datetime import timedelta
        self.catalog['measurement']['mode'] = 'dubbo_diagnostic'
        self.catalog['datasets'][0].update(backend='measurement', object_id='0101', measurement_id='1101', interval_minutes=1)
        self.save()
        class Source:
            def query_series(self, dataset, start, end, timeout=None):
                points = []
                while start < end:
                    points.append({'time': start.isoformat(), 'value': 99 if start.minute == 7 else 1, 'valid': True})
                    start += timedelta(minutes=dataset.step_minutes)
                return points
        gateway = Gateway(Catalog.from_file(self.root / 'gateway.json'), Source())
        stats = self.stats(gateway, **self.window(), statistics=['max'])
        self.assertEqual(stats['data']['max']['value'], 99)
        self.assertEqual(stats['calculation']['input_step_minutes'], 1)
        series = self.stats(gateway, **self.window(), resolution='hour', statistics=['max'])
        self.assertEqual(series['data']['points'][0]['statistics']['max']['value'], 99)

    def test_all_missing_days_are_visible(self):
        result = self.stats(self.gateway(), **{**self.window(), 'end_time': '2024-07-03T00:00:00+08:00'}, resolution='day', statistics=['max'])
        self.assertEqual(len(result['data']['points']), 2)
        self.assertIsNone(result['data']['points'][1]['statistics']['max'])
        self.assertEqual(result['data']['points'][1]['calculation']['valid_points'], 0)

    def test_energy_sum_and_documents_snapshot(self):
        self.catalog['datasets'][0].update(value_kind='energy', unit='MWh')
        self.save()
        self.assertEqual(self.stats(self.gateway(), **self.window(), statistics=['sum'])['data']['sum'], 12)
        from data_gateway.service import Gateway
        demo = Gateway.from_file(Path(__file__).resolve().parents[1] / 'examples/synthetic/gateway.json')
        snapshot = demo.get_network_snapshot(object_name='合成测试电网', at_time='2024-07-01T00:00:00+08:00')
        self.assertEqual(snapshot['data']['origin'], 'synthetic')
        self.assertEqual(len(snapshot['data']['nodes']), 2)
        docs = demo.search_operation_documents(query='保供')
        self.assertEqual(docs['status'], 'ok')
        self.assertIn('locator', docs['data'][0])
        self.assertIn('excerpt', docs['data'][0])

    def test_unconfirmed_energy_cannot_be_summed(self):
        self.catalog['datasets'][0].update(value_kind='energy', semantics_confirmed=False)
        self.save()
        result = self.stats(self.gateway(), **self.window(), resolution='day', statistics=['sum'])
        self.assertEqual(result['status'], 'unavailable')

    def test_duplicates_do_not_double_count(self):
        self.points.append(copy.deepcopy(self.points[1]))
        self.save()
        result = self.stats(self.gateway(), **self.window(), statistics=['count'])
        self.assertEqual(result['data']['count'], 3)


if __name__ == '__main__':
    unittest.main()
