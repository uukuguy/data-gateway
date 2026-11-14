"""Offline import gate for bundled gateway/provider distributions."""
import importlib
import importlib.metadata
import json
from pathlib import Path

MODULES = ('grid_database.binding_migration', 'data_gateway.task_contract', 'data_gateway.artifact_contract', 'data_gateway.file_artifacts',
           'data_gateway.data_maintenance', 'epri_national_dispatch_bus.exports', 'epri_national_dispatch_bus.hourly_mean',
           'epri_national_dispatch_bus.hourly_export_source',
           'epri_national_dispatch_bus.delivery_runs', 'epri_national_dispatch_bus.record_export_source',
           'epri_national_dispatch_bus.delivery_guidance', 'epri_national_dispatch_bus.contracts', 'epri_national_dispatch_bus', 'epri_national_dispatch_bus.implementation',
           'epri_national_dispatch_bus.execution', 'epri_national_dispatch_bus.operations', 'data_gateway', 'data_gateway.readonly_query', 'grid_database', 'epri_service_bus',
           'grid_database.context', 'grid_database.domain.business',
           'grid_database.registration', 'grid_database.domain.network_model_source',
           'grid_database.domain.model_source_tables', 'grid_database.domain.time_defaults',
           'grid_database.database.exploration', 'epri_service_bus.context',
           'epri_service_bus.measurement_batch', 'epri_service_bus.model_sources', 'epri_service_bus.organizations', 'epri_service_bus.source_directory', 'epri_service_bus.production_measurements', 'epri_service_bus.production_streaming', 'epri_service_bus.production_exploration', 'epri_service_bus.bus_query', 'epri_service_bus.artifact_query', 'data_gateway.server')


def check_distribution():
    distribution = importlib.metadata.distribution('data-gateway')
    recorded = {Path(distribution.locate_file(item)).resolve() for item in distribution.files or []}
    loaded = {}
    for name in MODULES:
        module = importlib.import_module(name)
        origin = Path(module.__file__).resolve()
        if origin not in recorded:
            raise RuntimeError(f'{name} is not owned by the installed data-gateway distribution; install the complete wheel')
        loaded[name] = str(origin)
    for package in ('data_gateway','grid_database','epri_service_bus','epri_national_dispatch_bus'):
        if not any(str(item).startswith(package+'/') for item in distribution.files or []):
            raise RuntimeError(f'Installed wheel omits {package}')
    return {'status':'passed','version':distribution.version,'modules':loaded}


def check_resources(package_root=None):
    from .registration_contract import validate_contract
    root = Path(package_root) if package_root is not None else Path(__file__).parent
    for relative in ('assets/toolsets/registration.schema.json', 'assets/toolsets/manifest.schema.json', 'assets/database-catalog.html'):
        if not (root / relative).is_file():
            raise RuntimeError('Installed resource missing: ' + relative)
    paths = sorted((root / 'assets/toolsets/defaults').glob('*.json'))
    if not paths:
        raise RuntimeError('Installed default contract resources missing')
    names = set()
    for path in paths:
        document = validate_contract(json.loads(path.read_text()))
        for tool in document['tools']:
            if tool['name'] in names:
                raise RuntimeError('Duplicate installed tool: ' + tool['name'])
            names.add(tool['name'])
    from epri_national_dispatch_bus.contracts import contract_directory
    provider = check_provider_resources(contract_directory())
    return {'status': 'passed', 'registrations': len(paths), 'tools': len(names), 'national_provider': provider}


def check_provider_resources(root):
    from .registration_contract import validate_contract
    required = {'national_service_discovery', 'national_model_data', 'national_measurement_data',
                'national_structured_query', 'national_file_delivery', 'national_delivery_runs'}
    root = Path(root)
    names = set()
    for name in sorted(required):
        path = root / (name + '.json')
        if not path.is_file():
            raise RuntimeError('Installed national provider contract missing: ' + name)
        document = validate_contract(json.loads(path.read_text()))
        for tool in document['tools']:
            if tool['name'] in names:
                raise RuntimeError('Duplicate installed national tool: ' + tool['name'])
            names.add(tool['name'])
    return {'status': 'passed', 'registrations': len(required), 'tools': len(names)}


def check_runtime():
    """Offline MCP stdio round trip; no configured data source or listening socket."""
    import asyncio
    import os
    import tempfile
    import sys
    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from .toolset_runtime import PLATFORM_NAMES

    async def run(root):
        config = root / 'gateway.json'
        (root / 'series.json').write_text(json.dumps([
            {'time': '2024-07-01T00:00:00+08:00', 'value': 100, 'valid': True},
            {'time': '2024-07-01T00:15:00+08:00', 'value': 120, 'valid': True}]))
        config.write_text(json.dumps({'data_environment': 'synthetic',
            'toolset_sources': [str(Path(__file__).parent / 'assets/toolsets/examples/series.json')],
            'measurement': {'mode': 'disabled'}, 'limits': {'cache_path': None},
            'datasets': [{'id': 'release.load', 'object_name': '合成验收电网', 'indicator': '负荷',
                'backend': 'local', 'origin': 'synthetic', 'path': 'series.json',
                'unit': 'MW', 'step_minutes': 15, 'semantics_confirmed': True}]}))
        environment = {**os.environ, 'DATA_GATEWAY_AGGREGATE_AUTOSTART': '0'}
        parameters = StdioServerParameters(command=sys.executable,
            args=['-I', '-m', 'data_gateway', '--config', str(config), '--transport', 'stdio'],
            env=environment)
        called = []
        async with asyncio.timeout(30):
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    names = {tool.name for tool in (await session.list_tools()).tools}
                    if names != set(PLATFORM_NAMES) | {'get_operation_series', 'get_operation_statistics'}:
                        raise RuntimeError('Installed platform discovery differs from expected tools')
                    for name in sorted(PLATFORM_NAMES):
                        arguments = {'tool_name': 'discover_gateway'} if name == 'describe_gateway_contract' else {}
                        response = await session.call_tool(name, arguments)
                        value = response.structuredContent
                        if response.isError or not isinstance(value, dict) or value.get('status') != 'ok':
                            raise RuntimeError('Installed platform call failed: ' + name)
                        called.append(name)
                    response = await session.call_tool('get_operation_series', {
                        'data_ref': 'release.load', 'start_time': '2024-07-01T00:00:00+08:00',
                        'end_time': '2024-07-01T00:30:00+08:00'})
                    value = response.structuredContent
                    if response.isError or not value or value.get('status') != 'ok':
                        raise RuntimeError('Installed synthetic series call failed')
                    values = [point['value'] for point in value['data']['points']]
                    if values != [100, 120]:
                        raise RuntimeError('Installed series values differ from fixture')
                    rejected = await session.call_tool('get_operation_series', {'unexpected': True})
                    if not rejected.isError:
                        raise RuntimeError('Invalid business arguments were accepted')
        return {'status': 'passed', 'called_tools': called, 'source_checked': False,
                'transport': 'stdio', 'business': {'values': values, 'invalid_arguments_rejected': True,
                    'origin': 'synthetic', 'tool': 'get_operation_series'}}

    keys = ('DATA_GATEWAY_STATE_DIR', 'DATA_GATEWAY_DIAGNOSTICS_PATH', 'DATA_GATEWAY_INSTANCE_ID')
    previous = {key: os.environ.get(key) for key in keys}
    try:
        with tempfile.TemporaryDirectory(prefix='gateway-release-check-') as directory:
            os.environ['DATA_GATEWAY_STATE_DIR'] = directory
            os.environ['DATA_GATEWAY_DIAGNOSTICS_PATH'] = str(Path(directory) / 'calls.jsonl')
            os.environ.pop('DATA_GATEWAY_INSTANCE_ID', None)
            return asyncio.run(run(Path(directory)))
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def main():
    report = check_distribution()
    report['resources'] = check_resources()
    report['runtime'] = check_runtime()
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
