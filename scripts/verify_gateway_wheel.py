#!/usr/bin/env python3
"""Build and exercise each locked wheel from a fresh offline environment."""
import argparse
import asyncio
import importlib
import importlib.metadata
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PROJECTS = {'gateway': ROOT, 'catalog': ROOT / 'services/epri-catalog-mcp',
            'query': ROOT / 'services/epri-query-mcp'}
DISTRIBUTIONS = {'gateway': 'data-gateway', 'catalog': 'epri-catalog-mcp', 'query': 'epri-query-mcp'}


async def probe_monitor(root):
    """Verify both installed ASGI apps offline with no source or listening socket."""
    import httpx
    from unittest.mock import patch
    from data_gateway.instance_context import InstanceContext
    from data_gateway.server import BearerMiddleware, create_server
    from data_gateway.task_ui import create_task_app

    from data_gateway.toolset_management import ToolsetManagement
    from data_gateway.toolset_runtime import PLATFORM_NAMES
    from data_gateway.instance_identity import instance_identity
    from epri_national_dispatch_bus.contracts import contract_directory

    # Model the older development publication in isolated storage. No credentials
    # or source URL are present, and all mutations below affect only this fixture.
    config = root / 'monitor-gateway.json'
    provider = 'epri-national-dispatch-bus'
    config.write_text(json.dumps({
        'toolset_sources': sorted(str(p) for p in contract_directory().glob('*.json')),
        'tool_connections': {provider: {'metadata_only': True, 'state_path': str(root/'national'),
                                       'source_fingerprint': 'monitor-fixture'}},
    }))
    log = root / 'calls.jsonl'
    with patch.dict(os.environ, {'DATA_GATEWAY_STATE_DIR': str(root),
                                'DATA_GATEWAY_DIAGNOSTICS_PATH': str(log),
                                'DATA_GATEWAY_WORKBENCH_TOKEN': 'fixture-workbench'}):
        management = ToolsetManagement(InstanceContext.from_file(config), root)
        for name in ('lookup_national_dictionary', 'sample_national_measurement_windows'):
            management.set_activation(tool_name=name, enabled=False)
        previous_policy = management.active.read_bytes()
        instance_id = instance_identity()['instance_id']
        expected = set(management.runtime.published)
        assert len(expected) == 14 and all(
            management.runtime.tools[name].provider_metadata['provider_id'] == provider for name in expected)
        server = create_server(InstanceContext.from_file(config))
        assert {tool.name for tool in await server.list_tools()} == expected | set(PLATFORM_NAMES)
        app = BearerMiddleware(server.streamable_http_app(), 'fixture-reader', 'fixture-admin')
        ui = create_task_app(config, None, root / 'runs', root / 'presets')
        before = log.read_bytes()
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
            assert (await client.get('/admin/runtime', headers={'Authorization':'Bearer fixture-reader'})).status_code == 401
            packet = await client.get('/admin/runtime', headers={'Authorization':'Bearer fixture-admin'})
            assert packet.status_code == 200 and packet.json()['active'] == 0
            assert packet.json()['instance_id'] == instance_id
            assert packet.json()['running_jobs'] == 0 and packet.json()['unknown'] == []
        async with ui.router.lifespan_context(ui):
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=ui), base_url='http://127.0.0.1') as client:
                page = await client.get('/monitor')
                assert page.status_code == 200 and '/api/monitor?' in page.text and '/*monitor-script*/' not in page.text
                assert (await client.get('/api/monitor')).status_code == 401
                async with asyncio.timeout(5):
                    while True:
                        packet = await client.get('/api/monitor', headers={'Authorization':'Bearer fixture-workbench'})
                        if packet.status_code == 200 and packet.json()['updated'] is not None:
                            break
                        assert packet.status_code in (200, 503)
                        await asyncio.sleep(.05)
                assert packet.json()['coverage']['state'] == 'ok'
                assert packet.json()['counts']['tools'] == packet.json()['counts']['sources'] == 0
        assert log.read_bytes() == before
        assert management.active.read_bytes() == previous_policy
        assert {tool.name for tool in await server.list_tools()} == expected | set(PLATFORM_NAMES)
        server.diagnostics.close()


def probe_gateway(root):
    from data_gateway.release_check import check_distribution, check_resources, check_runtime
    check_distribution(); check_resources(); check_runtime()
    asyncio.run(probe_monitor(root))
    from grid_database.database.backend import DatabaseBackend
    from grid_database.database.drivers import SQLiteDriver
    path = root / 'grid.sqlite'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE fixture (ID TEXT PRIMARY KEY, VALUE INTEGER)')
        db.execute("INSERT INTO fixture VALUES ('g1', 42)")
    backend = DatabaseBackend(SQLiteDriver(path), source_id='fixture', schemas=['main'])
    assert backend.query_records('main.fixture', columns=['ID', 'VALUE'])['rows'] == [{'ID': 'g1', 'VALUE': 42}]
    from epri_service_bus.analytics import run
    rows = [{'object_id': 'g1', 'time': '2026-01-01T00:00:00+08:00', 'value': 42, 'valid': True}]
    result = run('summarize', [{'rows': rows, 'metadata': {}}], {})
    assert result['rows'][0]['mean'] == 42 and result['rows'][0]['count'] == 1
    from epri_national_dispatch_bus.source import ModelReader
    def fake(request, timeout):
        return {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': 1, 'values': [
            {'ID': {'value': 'g1'}, 'NAME': {'value': 'Fixture'}}]}})}
    response = ModelReader(fake).query('dcloud.model.common.ConModel', 'SG_CON_PLANT_B', ['ID', 'NAME'])
    assert response['rows'][0]['ID'] == 'g1'
    for name in ('data_gateway', 'grid_database', 'epri_service_bus', 'epri_national_dispatch_bus'):
        origin = Path(importlib.import_module(name).__file__).resolve()
        assert Path(sys.prefix).resolve() in origin.parents, (name, origin)
    return {'mcp': 'stdio', 'monitor': 'verified', 'providers': ['grid_database', 'epri_service_bus', 'epri_national_dispatch_bus']}


def probe_service(root, kind):
    name = 'epri_' + kind
    assert importlib.util.find_spec('data_gateway') is None
    assert importlib.util.find_spec('epri_' + ('query' if kind == 'catalog' else 'catalog')) is None
    path = root / 'fixture.sqlite'
    with sqlite3.connect(path) as db:
        db.executescript("CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT);"
                         "INSERT INTO SG_CON_PWRGRID_B VALUES('g1','Fixture grid',NULL);")
    module = importlib.import_module(name + '.server')
    config = {'driver': 'sqlite', 'data_path': str(path), 'source_id': 'synthetic', 'schemas': ['main'],
              'allowed_tables': ['main.SG_CON_PWRGRID_B']}
    if kind == 'catalog': config['catalog_schema'] = 'main'
    app, server = module.create_app(config, 'a' * 32)
    async def check():
        import httpx
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url='http://127.0.0.1') as client:
            assert (await client.get('/health')).status_code == 200
            assert (await client.post('/mcp', json={})).status_code == 401
        if kind == 'catalog':
            response = await server.call_tool('find_business_objects', {'object_type': 'grid', 'name': 'Fixture grid'})
            assert response[1]['status'] == 'ok' and response[1]['data']['objects'][0]['object_ref']['object_id'] == 'g1'
        else:
            response = await server.call_tool('execute_data_query', {'request': {'table': 'main.SG_CON_PWRGRID_B',
                                              'columns': ['t.ID'], 'limit': 10}})
            assert response[1]['status'] == 'ok' and response[1]['data']['rows'] == [{'t.ID': 'g1'}]
    asyncio.run(check())
    assert Path(sys.prefix).resolve() in Path(importlib.import_module(name).__file__).resolve().parents
    return {'auth': 'verified', 'fixture_query': 'verified', 'gateway_dependency': False}


def run(cmd, *, cwd, env, stdout=None):
    subprocess.run(cmd, cwd=cwd, env=env, check=True, stdout=stdout, timeout=300)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--probe', choices=list(PROJECTS), help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe:
        with tempfile.TemporaryDirectory(prefix='wheel-fixture-') as directory:
            result = probe_gateway(Path(directory)) if args.probe == 'gateway' else probe_service(Path(directory), args.probe)
        print(json.dumps({'project': args.probe, 'version': importlib.metadata.version(DISTRIBUTIONS[args.probe]), **result}))
        return
    clean = {k: v for k, v in os.environ.items() if k not in {'PYTHONPATH', 'PYTHONHOME', 'PYTHONOPTIMIZE', 'VIRTUAL_ENV', 'UV_PROJECT_ENVIRONMENT'}
             and not k.startswith(('DATA_GATEWAY_', 'GRID_AGENT_', 'MCP_AUTH_'))}
    clean['UV_OFFLINE'] = '1'
    clean['PYTHONNOUSERSITE'] = '1'
    with tempfile.TemporaryDirectory(prefix='gateway-wheel-verify-') as tmp:
        temporary = Path(tmp)
        for kind, project in PROJECTS.items():
            wheels = temporary / (kind + '-wheels'); wheels.mkdir()
            requirements = temporary / (kind + '-requirements.txt')
            envdir = temporary / (kind + '-venv')
            run(['uv', 'build', '--offline', '--wheel', '--out-dir', str(wheels), str(project)], cwd=temporary, env=clean)
            run(['uv', 'export', '--locked', '--offline', '--no-dev', '--no-emit-project',
                 '--output-file', str(requirements)], cwd=project, env=clean)
            run(['uv', 'venv', '--offline', '--python', sys.executable, str(envdir)], cwd=temporary, env=clean)
            python = envdir / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
            run(['uv', 'pip', 'sync', '--offline', '--python', str(python), str(requirements)], cwd=temporary, env=clean)
            built = list(wheels.glob('*.whl'))
            if len(built) != 1: raise RuntimeError('Expected exactly one wheel for ' + kind)
            run(['uv', 'pip', 'install', '--offline', '--no-deps', '--python', str(python), str(built[0])], cwd=temporary, env=clean)
            run([str(python), '-I', str(Path(__file__).resolve()), '--probe', kind], cwd=temporary, env=clean)
    print('Fresh locked wheel checks passed for all three distributions.')


if __name__ == '__main__':
    main()
