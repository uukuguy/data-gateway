from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from data_gateway.service import Gateway
from data_gateway.catalog import Catalog


class StatisticsQueriesTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.start, self.end = '2024-07-01T00:00:00+08:00', '2024-07-03T00:00:00+08:00'
        self.config = {'measurement': {'mode': 'dubbo_diagnostic'}, 'limits': {}, 'datasets': [{
            'id': 'load', 'object_name': '合成测试电网', 'indicator': '负荷', 'unit': 'MW', 'value_kind': 'power',
            'semantics_confirmed': True, 'origin': 'synthetic', 'backend': 'measurement',
            'object_id': '001', 'measurement_id': '002', 'interval_minutes': 15, 'step_minutes': 15}]}
        class Source:
            calls = 0
            ranges = None
            fail = False
            gate = None
            lock = threading.Lock()
            def query_series(source, dataset, start, end, timeout=None):
                with source.lock:
                    source.calls += 1
                    if source.ranges is None:
                        source.ranges = []
                    source.ranges.append((start.isoformat(), end.isoformat()))
                if source.gate:
                    source.gate.wait(2)
                if source.fail:
                    from data_gateway.measurement import SourceError
                    raise SourceError('source_connection_error', 'test failure')
                rows = []
                while start < end:
                    rows.append({'time': start.isoformat(), 'value': 10 if start.day == 1 else 20, 'valid': True})
                    start += timedelta(minutes=15)
                return rows
        self.source = Source()

    def gateway(self):
        path = self.root / 'gateway.json'
        path.write_text(json.dumps(self.config))
        return Gateway(Catalog.from_file(path), self.source)

    def query(self, gateway, **extra):
        mode = extra.pop('cache_mode', 'use')
        response = gateway.get_operation_statistics(queries=[{'data_ref': 'load', 'start_time': self.start, 'end_time': self.end, **extra}], cache_mode=mode)
        return response['data'][0]['result'] if response['data'] else response

    def test_daily_statistics_return_multiple_values_and_period_summary(self):
        result = self.query(self.gateway(), resolution='day', statistics=['min', 'max', 'mean', 'count'])
        self.assertEqual(result['status'], 'ok')
        self.assertEqual(result['data']['summary']['count'], 192)
        self.assertEqual(result['data']['summary']['mean'], 15)
        self.assertEqual(len(result['data']['points']), 2)
        self.assertEqual(result['data']['points'][1]['statistics']['max']['value'], 20)
        self.assertEqual(result['data']['points'][0]['calculation']['expected_points'], 96)
        self.assertEqual(self.source.calls, 1)

    def test_batch_mixed_missing_and_present_is_partial(self):
        gateway = self.gateway()
        result = gateway.get_operation_statistics(queries=[
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end, 'resolution': 'day', 'statistics': ['max']},
            {'data_ref': 'missing', 'start_time': self.start, 'end_time': self.end, 'statistics': ['sum']}])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual([r['result']['status'] for r in result['data']], ['ok', 'unavailable'])
        self.assertEqual(result['data'][0]['query']['data_ref'], 'load')

    def test_stats_order_timezones_and_thresholds_share_native_cache(self):
        gateway = self.gateway()
        first = self.query(gateway, statistics=['max', 'min'])
        second = gateway.get_operation_statistics(queries=[{'data_ref': 'load', 'start_time': '2024-06-30T16:00:00Z', 'end_time': '2024-07-02T16:00:00Z', 'statistics': ['min', 'max']}])['data'][0]['result']
        self.assertEqual(self.source.calls, 1)
        self.assertTrue(second['calculation']['cache_hit'])
        self.assertEqual(second['provenance']['source_query_id'], first['provenance']['request_id'])
        self.assertGreaterEqual(second['calculation']['cache']['age_seconds'], 0)
        self.query(gateway, statistics=['above_count'], threshold=10)
        self.query(gateway, statistics=['above_count'], threshold=15)
        self.assertEqual(self.source.calls, 1)

    def test_refresh_failure_never_uses_old_success_and_bypass_does_not_replace_cache(self):
        gateway = self.gateway()
        self.query(gateway)
        bypass = self.query(gateway, cache_mode='bypass')
        self.assertFalse(bypass['calculation']['cache_hit'])
        self.assertEqual(self.source.calls, 2)
        self.assertTrue(self.query(gateway)['calculation']['cache_hit'])
        self.source.fail = True
        failed = self.query(gateway, cache_mode='refresh')
        self.assertEqual(failed['status'], 'error')
        self.assertEqual(self.query(self.gateway())['status'], 'error')

    def test_same_request_is_coalesced_under_concurrency(self):
        gateway = self.gateway()
        self.source.gate = threading.Event()
        with ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(self.query, gateway) for _ in range(4)]
            time.sleep(0.05)
            self.source.gate.set()
            results = [f.result(timeout=3) for f in futures]
        self.assertEqual(self.source.calls, 1)
        self.assertEqual(len({r['provenance']['request_id'] for r in results}), 4)
        self.assertTrue(all(r['data']['count'] == 192 for r in results))

    def test_revision_changes_cache_identity_and_batch_has_total_scan_limit(self):
        gateway = self.gateway()
        self.query(gateway)
        gateway.catalog.datasets['load'].data_revision = 'revised'
        self.query(gateway)
        self.assertEqual(self.source.calls, 2)
        gateway.limits.max_scan_points = 200
        limited = gateway.get_operation_statistics(queries=[
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end},
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end}])
        self.assertEqual(limited['status'], 'unavailable')
        self.assertEqual(limited['gaps'][0]['reason'], 'query_limit_exceeded')

    def test_partial_bucket_and_empty_buckets_are_explicit(self):
        result = self.gateway().get_operation_statistics(queries=[{'data_ref': 'load', 'start_time': self.start, 'end_time': '2024-07-02T01:00:00+08:00', 'resolution': 'day'}])['data'][0]['result']
        self.assertFalse(result['data']['points'][0]['partial_bucket'])
        self.assertTrue(result['data']['points'][1]['partial_bucket'])

    def test_disabled_cache_and_oversize_entry_do_not_cache(self):
        for setting, value in [('cache_ttl_seconds', 0), ('cache_max_bytes', 1)]:
            with self.subTest(setting=setting):
                self.config['limits'] = {setting: value}
                gateway = self.gateway()
                before = self.source.calls
                self.query(gateway)
                again = self.query(gateway)
                self.assertFalse(again['calculation']['cache_hit'])
                self.assertEqual(self.source.calls - before, 2)

    def test_configured_expiry_applies_to_complete_and_partial_results(self):
        gateway = self.gateway()
        gateway.limits.cache_ttl_seconds = 604800
        clock = [100.0]
        with patch('data_gateway.cache.time.time', side_effect=lambda: clock[0]):
            first = self.query(gateway)
            self.assertEqual(first['calculation']['cache']['ttl_seconds'], 604800)
            clock[0] += 604799
            self.assertTrue(self.query(gateway)['calculation']['cache_hit'])
            clock[0] += 2
            self.assertFalse(self.query(gateway)['calculation']['cache_hit'])
        gateway.catalog.datasets['load'].semantics_confirmed = False
        partial = self.query(gateway)
        self.assertEqual(partial['status'], 'partial')
        self.assertEqual(partial['calculation']['cache']['ttl_seconds'], 604800)

    def test_default_year_and_persistent_cache_survive_gateway_restart(self):
        first = self.query(self.gateway())
        self.assertEqual(first['calculation']['cache']['ttl_seconds'], 31536000)
        self.assertFalse(first['calculation']['cache']['hit'])
        gateway = self.gateway()
        second = self.query(gateway)
        self.assertEqual(self.source.calls, 1)
        self.assertTrue(second['calculation']['cache']['hit'])
        self.assertEqual(second['calculation']['cache']['storage'], 'sqlite')
        self.assertEqual(second['provenance']['source_query_id'], first['provenance']['request_id'])
        self.assertTrue(second['provenance']['served_from_cache'])
        self.assertIsNotNone(second['calculation']['cache']['expires_at'])

    def test_lru_access_order_and_capacity_survive_restart(self):
        self.config['limits']['cache_entries'] = 2
        gateway = self.gateway()
        self.query(gateway)
        self.start, self.end = '2024-08-01T00:00:00+08:00', '2024-08-02T00:00:00+08:00'
        self.query(gateway)
        self.start, self.end = '2024-07-01T00:00:00+08:00', '2024-07-03T00:00:00+08:00'
        self.query(gateway)  # July is most recently used
        self.start, self.end = '2024-09-01T00:00:00+08:00', '2024-09-02T00:00:00+08:00'
        self.query(gateway)
        before = self.source.calls
        restarted = self.gateway()
        self.start, self.end = '2024-07-01T00:00:00+08:00', '2024-07-03T00:00:00+08:00'
        self.assertTrue(self.query(restarted)['calculation']['cache_hit'])
        self.start, self.end = '2024-08-01T00:00:00+08:00', '2024-08-02T00:00:00+08:00'
        self.assertFalse(self.query(restarted)['calculation']['cache_hit'])
        self.assertEqual(self.source.calls, before + 1)
        info = restarted.cache.info()
        self.assertEqual(info['entries'], 2)
        self.assertLessEqual(info['bytes'], restarted.limits.cache_max_bytes)

    def test_forever_retention_and_explicit_refresh(self):
        self.config['limits']['cache_ttl_seconds'] = None
        gateway = self.gateway()
        first = self.query(gateway)
        self.assertIsNone(first['calculation']['cache']['expires_at'])
        second = self.query(self.gateway())
        self.assertTrue(second['calculation']['cache_hit'])
        self.assertFalse(self.query(gateway, cache_mode='refresh')['calculation']['cache_hit'])
        self.assertEqual(self.source.calls, 2)

    def test_persistent_cache_shorter_retention_is_honored(self):
        gateway = self.gateway()
        clock = [100.0]
        with patch('data_gateway.cache.time.time', side_effect=lambda: clock[0]):
            self.query(gateway)
            clock[0] += 8 * 86400
            self.config['limits']['cache_ttl_seconds'] = 7 * 86400
            restarted = self.gateway()
            value = self.query(restarted)
            self.assertFalse(value['calculation']['cache_hit'])
            self.assertEqual(value['calculation']['cache']['ttl_seconds'], 604800)
            self.assertEqual(self.source.calls, 2)

    def test_configurable_week_month_year_and_memory_cache_option(self):
        for ttl in [604800, 2592000, 31536000]:
            with self.subTest(ttl=ttl):
                self.config['limits'].update(cache_ttl_seconds=ttl, cache_path=None)
                gateway = self.gateway()
                self.assertEqual(self.query(gateway)['calculation']['cache']['ttl_seconds'], ttl)
                cached = self.query(gateway)
                self.assertTrue(cached['calculation']['cache_hit'])
                self.assertEqual(cached['calculation']['cache']['storage'], 'memory')

    def test_empty_groups_and_local_file_revision(self):
        self.config['measurement']['mode'] = 'disabled'
        self.config['datasets'][0].update(backend='local', path='points.json')
        path = self.root / 'points.json'
        path.write_text(json.dumps([{'time': self.start, 'value': 3, 'valid': True}]))
        gateway = self.gateway()
        first = self.query(gateway, resolution='day')
        self.assertEqual(first['data']['points'][1]['statistics']['count'], 0)
        self.assertIsNone(first['data']['points'][1]['statistics']['max'])
        self.assertEqual(first['data']['points'][1]['status'], 'partial')
        path.write_text(json.dumps([{'time': self.start, 'value': 3000, 'valid': True}]))
        second = self.query(gateway, resolution='day')
        self.assertFalse(second['calculation']['cache_hit'])
        self.assertEqual(second['data']['summary']['max']['value'], 3000)

    def test_batch_mixed_source_error_does_not_hide_good_query(self):
        self.config['datasets'].append({'id': 'broken', 'object_name': 'broken', 'indicator': 'unknown', 'backend': 'local', 'path': 'missing.json', 'origin': 'synthetic'})
        result = self.gateway().get_operation_statistics(queries=[
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end},
            {'data_ref': 'broken', 'start_time': self.start, 'end_time': self.end}])
        self.assertEqual(result['status'], 'partial')
        self.assertEqual(result['data'][1]['result']['status'], 'error')

    def test_batch_output_limit_is_checked_before_source_reads(self):
        gateway = self.gateway()
        gateway.limits.max_output_points = 3
        result = gateway.get_operation_statistics(queries=[
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end, 'resolution': 'day'},
            {'data_ref': 'load', 'start_time': self.start, 'end_time': self.end, 'resolution': 'day'}])
        self.assertEqual(result['status'], 'unavailable')
        self.assertEqual(result['gaps'][0]['reason'], 'result_limit_exceeded')
        self.assertEqual(self.source.calls, 0)

    def test_empty_batch_is_rejected(self):
        with self.assertRaises(ValueError):
            self.gateway().get_operation_statistics(queries=[])

    def test_overlap_fetches_only_uncovered_and_changes_statistics_without_source(self):
        gateway = self.gateway()
        self.end = '2024-07-02T00:00:00+08:00'
        self.query(gateway)
        self.end = '2024-07-03T00:00:00+08:00'
        extended = self.query(gateway, statistics=['mean', 'above_days'], threshold=15)
        self.assertEqual(extended['data']['mean'], 15)
        self.assertEqual(extended['data']['above_days'], 1)
        self.assertEqual(self.source.ranges, [(self.start, '2024-07-02T00:00:00+08:00'),
                                              ('2024-07-02T00:00:00+08:00', self.end)])
        self.assertEqual(extended['calculation']['cache']['reused_months'], 1)
        before = self.source.calls
        changed = self.query(gateway, resolution='hour', statistics=['max'])
        self.assertTrue(changed['calculation']['cache_hit'])
        self.assertEqual(self.source.calls, before)
        self.assertEqual(len(changed['data']['points']), 48)

    def test_refresh_subrange_invalidates_other_windows(self):
        gateway = self.gateway()
        self.query(gateway)
        self.end = '2024-07-02T00:00:00+08:00'
        self.query(gateway, cache_mode='refresh')
        self.end = '2024-07-03T00:00:00+08:00'
        result = self.query(gateway)
        self.assertFalse(result['calculation']['cache_hit'])
        self.assertEqual(self.source.calls, 3)

    def test_month_boundary_and_weighted_mean(self):
        self.start = '2024-07-31T23:00:00+08:00'
        self.end = '2024-08-01T02:00:00+08:00'
        gateway = self.gateway()
        result = self.query(gateway, resolution='month', statistics=['mean', 'count'])
        self.assertEqual(result['data']['summary']['count'], 12)
        self.assertAlmostEqual(result['data']['summary']['mean'], 160 / 12)
        self.assertEqual(self.source.calls, 2)
        self.assertEqual(len(result['calculation']['cache']['months']), 2)
        self.assertTrue(self.query(self.gateway())['calculation']['cache_hit'])

    def test_disjoint_month_fragments_only_fetch_internal_gap(self):
        gateway = self.gateway()
        self.end = '2024-07-01T01:00:00+08:00'
        self.query(gateway)
        self.start, self.end = '2024-07-01T02:00:00+08:00', '2024-07-01T03:00:00+08:00'
        self.query(gateway)
        self.start = '2024-07-01T00:00:00+08:00'
        merged = self.query(self.gateway())
        self.assertEqual(self.source.ranges[-1], ('2024-07-01T01:00:00+08:00', '2024-07-01T02:00:00+08:00'))
        self.assertEqual(self.source.calls, 3)
        self.assertEqual(merged['data']['count'], 12)
        self.assertTrue(self.query(self.gateway())['calculation']['cache_hit'])

    def test_extending_month_does_not_renew_old_samples(self):
        gateway = self.gateway()
        gateway.limits.cache_ttl_seconds = 100
        clock = [1000.0]
        with patch('data_gateway.cache.time.time', side_effect=lambda: clock[0]):
            self.end = '2024-07-02T00:00:00+08:00'
            self.query(gateway)
            clock[0] += 90
            self.end = '2024-07-03T00:00:00+08:00'
            self.query(gateway)
            clock[0] += 11
            expired = self.query(gateway)
            self.assertFalse(expired['calculation']['cache_hit'])
            self.assertEqual(self.source.calls, 3)

    def test_refresh_failure_invalidates_all_intersecting_months(self):
        self.start, self.end = '2024-07-31T23:00:00+08:00', '2024-08-01T01:00:00+08:00'
        gateway = self.gateway()
        self.query(gateway)
        self.source.fail = True
        self.assertEqual(self.query(gateway, cache_mode='refresh')['status'], 'error')
        self.start = '2024-08-01T00:00:00+08:00'
        self.assertEqual(self.query(self.gateway())['status'], 'error')

    def test_empty_month_not_cached_and_threshold_uses_original_samples(self):
        gateway = self.gateway()
        original = self.source.query_series
        self.source.query_series = lambda *args, **kwargs: []
        self.assertEqual(self.query(gateway)['status'], 'unavailable')
        self.assertEqual(gateway.cache.info()['entries'], 0)
        self.source.query_series = original
        first = self.query(gateway, statistics=['above_days'], threshold=15)
        second = self.query(gateway, statistics=['above_days'], threshold=5)
        self.assertEqual(first['data']['above_days'], 1)
        self.assertEqual(second['data']['above_days'], 2)
        self.assertTrue(second['calculation']['cache_hit'])

    def test_cache_and_aggregation_stages_are_observable(self):
        from data_gateway.diagnostics import Diagnostics
        sink = Diagnostics(self.root / 'timings.jsonl')
        self.addCleanup(sink.close)
        gateway = self.gateway()
        with sink.call('statistics'):
            self.query(gateway)
            self.query(gateway)
        events = [json.loads(line) for line in sink.path.read_text().splitlines()]
        stages = {e.get('stage') for e in events if e['event'] == 'finished'}
        self.assertTrue({'cache.wait','cache.lock.wait','cache.lookup','cache.decode','cache.encode',
                         'cache.merge','cache.write','statistics.normalize','statistics.aggregate'} <= stages, stages)


if __name__ == '__main__':
    unittest.main()
