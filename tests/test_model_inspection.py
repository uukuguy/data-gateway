import asyncio
from concurrent.futures import ThreadPoolExecutor
import json
import threading
import time
import unittest
from unittest.mock import patch

import test_network_models as fixtures
from data_gateway.measurement import SourceError
from data_gateway.network_model_source import ModelSource
from data_gateway.network_models import NetworkModels


class ModelInspectionTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.NetworkModelsTest('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.models = self.fixture.service

    def done(self, **kwargs):
        job = self.models.inspect('north', **kwargs)
        job = self.fixture.wait(job['job_ref'])
        self.assertEqual(job['state'], 'succeeded', job)
        return job

    def test_slow_inspection_returns_job_without_waiting_and_reuses_inflight(self):
        release, entered = threading.Event(), threading.Event()
        original = ModelSource.extract
        def slow(source, *args, **kwargs):
            entered.set()
            release.wait(5)
            return original(source, *args, **kwargs)
        with patch.object(ModelSource, 'extract', slow), ThreadPoolExecutor(1) as caller:
            try:
                future = caller.submit(self.models.inspect, 'north', purpose='power_flow')
                self.assertTrue(entered.wait(1))
                job = future.result(timeout=.5)
                self.assertIn(job['state'], ['queued', 'running'])
                self.assertNotIn('inspection', job)
                self.assertEqual(job['next_action']['tool'], 'get_network_model_job')
                self.assertGreater(job['poll_after_seconds'], 0)
                second = self.models.inspect('华北', purpose='power_flow')
                self.assertEqual(job['job_ref'], second['job_ref'])
            finally:
                release.set()

    def test_completed_check_is_cached_with_baseline_and_quality(self):
        first = self.done(purpose='power_flow')
        self.assertFalse(first['inspection']['quality']['power_flow_ready'])
        self.assertIn('model_revision', first['inspection'])
        self.assertIn('source_snapshot_ref', first['inspection'])
        with patch.object(ModelSource, 'extract', side_effect=AssertionError('Repeated source read')):
            cached = self.models.inspect('north', purpose='power_flow')
        self.assertEqual(cached['job_ref'], first['job_ref'])
        self.assertTrue(cached['cache_hit'])
        self.assertNotIn('next_action', cached)

    def test_failure_is_diagnosable_and_does_not_automatically_rescan(self):
        with patch.object(ModelSource, 'extract', side_effect=SourceError('query_timeout', 'Fixture read timed out')) as read:
            first = self.models.inspect('north')
            failed = self.fixture.wait(first['job_ref'])
            again = self.models.inspect('north')
        self.assertEqual(failed['state'], 'failed')
        self.assertEqual(failed['error']['reason'], 'query_timeout')
        self.assertEqual(failed['job_ref'], again['job_ref'])
        self.assertEqual(read.call_count, 1)
        self.assertIn('failed_stage', failed)
        self.assertIn('completed_at', failed)
        self.assertNotIn('next_action', failed)

    def test_inspect_and_both_view_formats_share_one_source_capture(self):
        original = ModelSource.extract
        with patch.object(ModelSource, 'extract', autospec=True, side_effect=original) as read:
            inspected = self.done()['inspection']
            for schema in ['gateway-electrical-view/1', 'gateway-electrical-view/2']:
                opened = self.models.open_view('grid:north', view_schema=schema)
                if opened['state'] == 'preparing':
                    ready = self.fixture.wait(opened['preparation_ref'])
                    self.assertEqual(ready['state'], 'succeeded', ready)
                    opened = self.models.open_view('grid:north', view_schema=schema)
                self.assertEqual(opened['model_revision'], inspected['model_revision'])
            strict = self.fixture.wait(self.models.build('north', purpose='power_flow')['job_ref'])
            self.assertEqual(strict['error']['reason'], 'model_not_calculation_ready')
            self.assertEqual(read.call_count, 1)

    def test_backend_switch_uses_published_capture_and_preserves_origin(self):
        self.models.cache_dataset_id = 'fixture'
        original = self.done()['inspection']
        other = NetworkModels(self.fixture.backend, self.fixture.root/'models', self.fixture.rules,
                              schema='main', cache_dataset_id='fixture')
        self.addCleanup(other.close)
        with patch.object(self.fixture.backend.driver, 'name', 'dameng'), \
             patch.object(self.fixture.backend, 'source_id', 'other-backend'), \
             patch.object(ModelSource, 'extract', side_effect=AssertionError('Backend switch reread source')):
            # A different purpose forces a new readiness job while reusing the same frozen source.
            job = other.inspect('north', purpose='power_flow')
            done = self.fixture.wait(job['job_ref'])
            self.assertEqual(done['state'], 'succeeded', done)
            inspection = done['inspection']
            self.assertEqual(inspection['model_revision'], original['model_revision'])
            self.assertEqual(inspection['source_snapshot']['source_instance'], 'fixture')
            self.assertEqual(inspection['source_cache']['captured_backend'], 'sqlite')
            self.assertTrue(inspection['source_cache']['hit'])

    def test_explicit_refresh_makes_new_job_but_preserves_old_receipt(self):
        first = self.done()
        with patch.object(ModelSource, 'extract', autospec=True, side_effect=ModelSource.extract) as read:
            second = self.done(refresh_source=True)
        self.assertNotEqual(first['job_ref'], second['job_ref'])
        self.assertEqual(read.call_count, 1)
        self.assertEqual(self.models.job(first['job_ref'])['inspection'], first['inspection'])

    def test_source_cache_returns_independent_objects_and_rule_change_invalidates(self):
        args = self.models._arguments('north')
        first = self.models._extract(args)
        first['source_records']['lines'][0]['NAME'] = 'mutated'
        with patch.object(ModelSource, 'extract', side_effect=AssertionError('Source reread')):
            second = self.models._extract(args)
        self.assertEqual(second['source_records']['lines'][0]['NAME'], '线路')
        local = self.fixture.root/'rules.json'
        rules = json.loads(self.fixture.rules.read_text())
        rules['version'] += '-new'
        local.write_text(json.dumps(rules))
        self.models.rules_path = local
        with patch.object(ModelSource, 'extract', autospec=True, side_effect=ModelSource.extract) as read:
            self.models._extract(args)
            self.assertEqual(read.call_count, 1)

    def test_progress_records_source_tables_and_stage_durations(self):
        job = self.done()
        self.assertIn('extracting_source', job['stage_seconds'])
        self.assertIn('checking_readiness', job['stage_seconds'])
        self.assertTrue(job['source_reads'])
        self.assertTrue(all('seconds' in row and 'rows' in row for row in job['source_reads']))
        self.assertGreaterEqual(job['elapsed_seconds'], 0)
        self.assertNotIn('poll_after_seconds', job)

    def test_mcp_inspection_pending_is_not_missing_data_and_failure_has_guidance(self):
        from data_gateway.service import Gateway
        from data_gateway.server import create_server
        config = self.fixture.root/'gateway.json'
        database = {'driver': 'sqlite', 'data_path': str(self.fixture.db), 'source_id': 'fixture', 'schemas': ['main']}
        from tests.binding_fixture import isolated_state, write_saved_binding
        write_saved_binding(self.fixture.root, database)
        config.write_text(json.dumps({'data_backend': 'database', 'limits': {'cache_path': None},
            'database': database,
            'network_models': {'cache_path': str(self.fixture.root/'mcp-models'),
                               'rules_path': str(self.fixture.rules), 'schema_name': 'main'}}))
        gateway = Gateway.from_file(config)
        self.addCleanup(gateway.network_models.close)
        with isolated_state(self.fixture.root):
            server = create_server(gateway)
        async def run():
            with patch.object(ModelSource, 'extract', side_effect=SourceError('query_timeout', 'Fixture timeout')):
                response = await server.call_tool('inspect_network_model', {'scope_id': 'north'})
                data = response.structuredContent
                self.assertEqual(data['status'], 'ok', data)
                self.assertFalse(data['gaps'])
                self.assertEqual(data['provenance']['agent_guidance']['next_actions'][0]['tool'], 'get_network_model_job')
                ref = data['data']['job_ref']
                for _ in range(100):
                    response = await server.call_tool('get_network_model_job', {'job_ref': ref})
                    if response.structuredContent['data']['state'] == 'failed':
                        break
                    await asyncio.sleep(.01)
                self.assertTrue(response.isError)
                self.assertEqual(response.structuredContent['gaps'][0]['reason'], 'query_timeout')
                self.assertTrue(response.structuredContent['provenance']['request_id'])
                self.assertFalse(response.structuredContent['provenance']['agent_guidance']['next_actions'])
        asyncio.run(run())

    def test_refresh_does_not_invalidate_other_prebuilt_scopes(self):
        original = self.models.capture_generation(scope='east')
        self.models.capture_generation(refresh=True, scope='north')
        self.assertEqual(self.models.capture_generation(scope='east'), original)
        self.assertNotEqual(self.models.capture_generation(scope='north'), original)

    def test_capacity_rejection_retains_published_capture(self):
        args = self.models._arguments('north')
        original = self.models._extract(args)
        self.models.source_cache_max_bytes = sum(p.stat().st_size for p in self.models.source_captures.root.glob('*.json.gz'))
        self.models.capture_generation(refresh=True, scope='north')
        with self.assertRaises(SourceError) as caught:
            self.models._extract(args)
        self.assertEqual(caught.exception.reason, 'model_cache_capacity')
        self.assertTrue((self.models.source_captures.root / (original['source_cache']['capture_ref'] + '.json.gz')).exists())
