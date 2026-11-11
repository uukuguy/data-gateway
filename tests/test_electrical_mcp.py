import asyncio
import json
import time
import unittest
from unittest.mock import patch

import test_network_models as fixtures
from data_gateway.measurement import SourceError


class ElectricalMCPTests(unittest.TestCase):
    def setUp(self):
        self.fixture = fixtures.NetworkModelsTest('runTest')
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)
        self.models = self.fixture.service

    def open_ready(self):
        opened = self.models.open_view('grid:north')
        if opened['state'] == 'preparing':
            for _ in range(200):
                job = self.models.job(opened['preparation_ref'])
                if job['state'] == 'succeeded':
                    return self.models.open_view('grid:north')
                if job['state'] == 'failed':
                    self.fail(str(job))
                time.sleep(.01)
            self.fail('view preparation timed out')
        return opened

    def test_open_and_downstream_pages_do_not_reextract_source(self):
        root = self.open_ready()
        with patch('data_gateway.network_model_source.ModelSource.extract', side_effect=AssertionError('source reread')):
            groups = self.models.read_view(root['view_ref'], 'groups')['records']
            child = self.models.open_view('grid:north', parent_view_ref=root['view_ref'],
                       expected_model_revision=root['model_revision'], target=groups[0]['id'])
            records = self.models.read_view(child['view_ref'], 'devices')['records']
            self.assertTrue(records)
            with self.assertRaises(SourceError) as caught:
                self.models.open_view('grid:east', parent_view_ref=root['view_ref'],
                           expected_model_revision=root['model_revision'], target=groups[0]['id'])
            self.assertEqual(caught.exception.reason, 'revision_mismatch')

    def test_live_backend_is_not_blocked_by_advanced_consistency_requirement(self):
        # Exercise live-backend policy using a local fixture; not a real Dameng connectivity claim.
        with patch.object(self.models.backend.driver, 'name', 'dameng'):
            root = self.open_ready()
            self.assertFalse(root['capture']['source_transaction_consistency_verified'])
            self.assertEqual(root['capture']['change_detection'], 'connection_identity_only')
            self.assertTrue(self.models.discover()['build_enabled'])
            job = self.fixture.wait(self.models.build('north', purpose='demo_power_flow')['job_ref'])
            self.assertEqual(job['state'], 'succeeded', job)

    def test_explicit_refresh_reextracts_without_invalidating_old_pages(self):
        root = self.open_ready()
        before = self.models.read_view(root['view_ref'], 'devices')
        old = self.models.capture_generation(scope='north')
        opened = self.models.open_view('grid:north', refresh_source=True)
        self.assertEqual(opened['state'], 'preparing')
        self.assertNotEqual(old, self.models.capture_generation(scope='north'))
        job = self.fixture.wait(opened['preparation_ref'])
        self.assertEqual(job['state'], 'succeeded', job)
        self.assertEqual(before, self.models.read_view(root['view_ref'], 'devices'))

    def test_actual_mcp_tool_discovery_and_call(self):
        from data_gateway.service import Gateway
        from data_gateway.server import create_server
        config = self.fixture.root / 'gateway.json'
        database = {'driver': 'sqlite', 'data_path': str(self.fixture.db), 'source_id': 'fixture', 'schemas': ['main']}
        from tests.binding_fixture import isolated_state, write_saved_binding
        write_saved_binding(self.fixture.root, database)
        config.write_text(json.dumps({'data_backend': 'database', 'limits': {'cache_path': None},
            'database': database,
            'network_models': {'cache_path': str(self.fixture.root / 'other-models'),
                               'rules_path': str(self.fixture.rules), 'schema_name': 'main'}}))
        gateway = Gateway.from_file(config)
        self.addCleanup(gateway.network_models.close)
        with isolated_state(self.fixture.root):
            mcp = create_server(gateway)
        async def check():
            names = {t.name for t in await mcp.list_tools()}
            self.assertIn('open_network_model_view', names)
            self.assertIn('read_network_model_view', names)
            response = await mcp.call_tool('open_network_model_view', {'model_ref': 'grid:north','view_schema':'gateway-electrical-view/2'})
            # FastMCP returns a structured CallToolResult for this server.
            data = response.structuredContent
            self.assertEqual(data['status'], 'ok', data)
            self.assertEqual(data['data']['state'], 'preparing')
            self.assertEqual(data['data']['schema'], 'gateway-electrical-view/2')
            built = await mcp.call_tool('build_network_model', {'scope_id':'north','purpose':'demo_power_flow',
                                                             'expected_model_revision':'wrong'})
            self.assertFalse(built.isError, built)
            self.assertIn('job_ref', built.structuredContent['data'])
        asyncio.run(check())

    def test_calculation_view_is_bound_to_artifact_and_common_source_baseline(self):
        root = self.open_ready()
        created = self.models.build('north', purpose='demo_power_flow')
        job = self.fixture.wait(created['job_ref'])
        self.assertEqual(job['state'], 'succeeded', job)
        artifact = self.models.artifact(job['artifact_ref'])
        self.assertIn('element-map.json', artifact['files'])
        self.assertEqual(artifact['baseline']['model_revision'], root['model_revision'])
        view = self.models.open_view('grid:north', representation='calculation_bus_branch', artifact_ref=job['artifact_ref'],
                                    expected_model_revision=root['model_revision'])
        self.assertEqual(view['model_revision'], root['model_revision'])
        self.assertEqual(view['artifact_ref'], job['artifact_ref'])
        devices = self.models.read_view(view['view_ref'], 'devices')['records']
        self.assertEqual(sum(d['kind']=='bus' for d in devices), 2)
        line = next(d for d in devices if d['kind']=='line')
        self.assertEqual(line['element_table'], 'line')
        self.assertIsInstance(line['element_key'], int)
        self.assertTrue(view['derivation']['demo_only'])
        with self.assertRaises(SourceError):
            self.models.open_view('grid:east', representation='calculation_bus_branch', artifact_ref=job['artifact_ref'])

    def test_build_rejects_wrong_common_baseline(self):
        job = self.fixture.wait(self.models.build('north', purpose='demo_power_flow', expected_model_revision='wrong')['job_ref'])
        self.assertEqual(job['state'], 'failed')
        self.assertEqual(job['error']['reason'], 'revision_mismatch')

    def test_unavailable_source_name_does_not_become_an_identifier(self):
        ref = 'grid:source-grid:unknown'
        self.models.electrical.registry[ref] = {
            'source_instance': 'fixture', 'object_type': 'grid', 'object_id': 'unknown'}
        self.assertIsNone(self.models.electrical.capabilities()['source_grid_models'][0]['name'])
        with patch.object(self.models.backend, 'query_records',
                          side_effect=SourceError('source_not_connected', 'offline')):
            self.assertIsNone(self.models.electrical.capabilities()['source_grid_models'][0]['name'])

    def test_source_grid_names_are_resolved_for_legacy_catalog_and_views(self):
        from data_gateway.electrical_model_service import ElectricalModels
        from data_gateway.electrical_structure import digest
        scope = {'source_instance': 'fixture', 'object_type': 'grid', 'object_id': '0101990101'}
        ref = 'grid:source-grid:0101990101'
        # Existing releases stored identity and selection only.
        self.models._save(self.models.electrical.scope_root / (digest(ref) + '.json'),
                          {'model_ref': ref, 'scope': scope, 'selection_profile': 'station'})
        restarted = ElectricalModels(self.models)
        item = restarted.capabilities()['source_grid_models'][0]
        self.assertEqual(item['name'], '华北电网')
        opened = restarted.open(ref)
        self.assertEqual(opened['name'], '华北电网')
        self.assertEqual(self.fixture.wait(opened['preparation_ref'])['state'], 'succeeded')
        root = restarted.open(ref)
        self.assertEqual(root['name'], '华北电网')
        self.assertEqual(root['model_ref'], ref)
        # Persisted display metadata works without source access after restart.
        restarted = ElectricalModels(self.models)
        with patch.object(self.models.backend, 'query_records', side_effect=AssertionError('source read')):
            self.assertEqual(restarted.capabilities()['source_grid_models'][0]['name'], '华北电网')
            self.assertEqual(restarted.open(ref)['name'], '华北电网')

    def test_explicit_source_grid_root_survives_restart_and_uses_one_capture(self):
        from data_gateway.electrical_model_service import ElectricalModels
        scope = {'source_instance':'fixture', 'object_type':'grid', 'object_id':'0101990101'}
        opened = self.models.electrical.open(None, scope=scope, selection_profile='station')
        job = self.fixture.wait(opened['preparation_ref'])
        self.assertEqual(job['state'], 'succeeded', job)
        root = self.models.electrical.open(None, scope=scope, selection_profile='station')
        self.assertEqual(root['model_ref'], 'grid:source-grid:0101990101')
        self.assertEqual(root['schema'], 'gateway-electrical-view/2')
        restarted = ElectricalModels(self.models)
        with patch('data_gateway.network_model_source.ModelSource.extract', side_effect=AssertionError('source reread')):
            reopened = restarted.open(root['model_ref'], selection_profile='station')
        self.assertEqual(reopened['view_ref'], root['view_ref'])
        with self.assertRaises((SourceError, ValueError)):
            restarted.open(None, scope={**scope, 'source_instance':'foreign'})
