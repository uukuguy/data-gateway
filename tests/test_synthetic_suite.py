"""The synthetic suite must use the same public MCP contracts and native adapters."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
from build_synthetic_suite import build,validate
from data_gateway.catalog import Catalog
from data_gateway.service import Gateway
from data_gateway.server import create_server


class SuiteTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary=tempfile.TemporaryDirectory()
        cls.root=Path(cls.temporary.name)/'suite'
        build(cls.root,profile='quick')
        cls.gateway=Gateway(Catalog.from_file(cls.root/'gateway.json'))

    @classmethod
    def tearDownClass(cls):
        models = cls.gateway.__dict__.get('_network_models')
        if models is not None:
            models.close()
        cls.temporary.cleanup()

    def test_same_tool_schemas_for_synthetic_and_source_configs(self):
        async def check():
            base=Gateway(Catalog.from_file(self.root/'gateway.json'))
            settings=Catalog.from_file(self.root/'gateway.json')
            settings.settings.database.origin='source'
            for dataset in settings.settings.datasets:dataset.origin='source'
            settings.settings.network_models.cache_path=str(self.root/'.cache/parity')
            comparison=Gateway(settings)
            try:
                with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(self.root / 'parity-state')}):
                    first=await create_server(base).list_tools()
                    second=await create_server(comparison).list_tools()
                def contract(tools):return {t.name:(t.inputSchema,t.outputSchema) for t in tools}
                self.assertEqual(contract(first),contract(second))
                self.assertGreater(len(first),40)
            finally:
                for instance in (base, comparison):
                    models = instance.__dict__.get('_network_models')
                    if models is not None:
                        models.close()
        asyncio.run(check())

    def test_docker_host_initialization_keeps_rebinding_protection(self):
        from starlette.testclient import TestClient
        isolated = Gateway(Catalog.from_file(self.root/'gateway.json'))
        try:
            with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(self.root / 'docker-state')}):
                server = create_server(isolated, port=18005)
            request = {'jsonrpc': '2.0', 'id': 1, 'method': 'initialize', 'params': {
                'protocolVersion': '2025-03-26', 'capabilities': {},
                'clientInfo': {'name': 'docker-host-test', 'version': '1'}}}
            with TestClient(server.streamable_http_app()) as client:
                for host, expected in [('host.docker.internal:18005', 200),
                                       ('host.docker.internal:9999', 421),
                                       ('untrusted.example:18005', 421)]:
                    response = client.post('/mcp', json=request, headers={
                        'Host': host, 'Accept': 'application/json, text/event-stream'})
                    self.assertEqual(response.status_code, expected, host)
        finally:
            models = isolated.__dict__.get('_network_models')
            if models is not None:
                models.close()

    def test_native_discovery_metrics_weather_and_transfer(self):
        g=self.gateway
        discovery=g.discover_network_models()
        self.assertEqual(discovery['status'],'ok',discovery)
        self.assertEqual(discovery['data']['count'],33)
        self.assertIsInstance(discovery['data']['formats'],dict)
        self.assertIn('electrical_views',discovery['data'])
        args=g.network_models._arguments('source-grid:SYN-PROVINCE-0')
        self.assertEqual(args['selection_profile'],'station')
        self.assertIsInstance(g.network_models.view('source-grid:SYN-PROVINCE-0',level='region',limit=2),dict)
        obj=g.find_business_objects('grid',object_id='SYN-PROVINCE-0')['data']['objects'][0]['object_ref']
        metrics=g.list_object_metrics(obj,measurement_id='LOAD_MW')
        self.assertEqual(metrics['status'],'ok',metrics)
        metric=metrics['data']['metrics'][0]
        self.assertEqual(metric['unit'],'MW')
        ref=metric['query_options'][0]['metric_ref']
        response=g.query_object_series(ref,'2026-07-15T00:00:00+08:00','2026-07-15T01:00:00+08:00',source_id='synthetic:baseline')
        self.assertEqual(response['status'],'ok',response)
        self.assertEqual(len(response['data']['points']),60)
        self.assertEqual(response['data']['points'][0]['time'],'2026-07-15T00:00:00+08:00')
        weather=g.query_grid_weather(obj,'2026-07-15T00:00:00+08:00','2026-07-15T01:00:00+08:00',source_id='synthetic:baseline')
        self.assertIn(weather['status'],['ok','partial'],weather)
        self.assertEqual(len(weather['data']['observations']),4)
        routes=g.find_transfer_routes('tie_line')
        self.assertEqual(routes['status'],'ok',routes)
        plan=g.query_transfer_plans(routes['data']['routes'][0]['route_ref'],'2026-07-15',source_id='synthetic:baseline')
        self.assertIn(plan['status'],['ok','partial'],plan)
        self.assertEqual(len(plan['data']['plans'][0]['slots']),96)
        self.assertEqual(plan['data']['plans'][0]['unit'],'MW')

    def test_deterministic_full_fixture(self):
        self.assertEqual(validate(self.root)['backend'],'research_suite')


class SuiteMCPTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_stdio_discovery_and_case_resources(self):
        from mcp import ClientSession,StdioServerParameters
        from mcp.client.stdio import stdio_client
        with tempfile.TemporaryDirectory() as tmp:
            with (Path(tmp)/'stderr.log').open('w') as log:
                params=StdioServerParameters(command=sys.executable,args=[str(ROOT/'scripts/serve_offline.py'),'--fixture','research','--research-profile','quick'])
                async with stdio_client(params,errlog=log) as (read,write):
                    async with ClientSession(read,write) as session:
                        await session.initialize()
                        result=await session.call_tool('discover_network_models',{})
                        self.assertEqual(result.structuredContent['data']['count'],33)
                        resources=await session.list_resources()
                        self.assertIn('gateway://synthetic-catalog',[str(r.uri) for r in resources.resources])
                        case=await session.read_resource('gateway://synthetic-case/SYN-PROVINCE-0')
                        self.assertIn('loads',json.loads(case.contents[0].text)['sections'])
                        page=await session.read_resource('gateway://synthetic-case/SYN-PROVINCE-0/loads/0')
                        self.assertGreater(len(json.loads(page.contents[0].text)['rows']),0)


class ResearchStartupTests(unittest.TestCase):
    def test_research_startup_opens_saved_database_without_validation(self):
        import serve_offline
        fixture = Path(tempfile.mkdtemp()) / 'fixture'
        fixture.mkdir()
        (fixture / '.cache').mkdir()
        (fixture / 'data.sqlite').write_bytes(b'not-a-regenerated-database')
        args = type('Args', (), {'fixture': 'research'})()

        def reject_validation(*unused, **also_unused):
            raise AssertionError('startup validated the synthetic database')

        original = validate
        try:
            import build_synthetic_suite
            build_synthetic_suite.validate = reject_validation
            serve_offline.prepare_fixture(args, fixture)
        finally:
            import build_synthetic_suite
            build_synthetic_suite.validate = original
        self.assertEqual((fixture / 'data.sqlite').read_bytes(), b'not-a-regenerated-database')


def test_manifest_checkpoints_last_metadata_write(tmp_path, monkeypatch):
    """An idle handle must not defer the final page flush until after discovery."""
    from contextlib import ExitStack, closing
    import sqlite3
    import build_synthetic_suite as suite

    original = suite.metadata
    root = tmp_path / 'suite'
    with ExitStack() as stack:
        def keep_open(path):
            held = stack.enter_context(closing(sqlite3.connect(path / 'data.sqlite')))
            held.execute('PRAGMA journal_mode=WAL').fetchone()
            original(path)

        monkeypatch.setattr(suite, 'metadata', keep_open)
        manifest = suite.build(root, profile='quick')
        wal = root / 'data.sqlite-wal'
        assert not wal.exists() or wal.stat().st_size == 0
    assert manifest['files']['data.sqlite']['sha256'] == suite.sha(root / 'data.sqlite')


if __name__=='__main__':unittest.main()
