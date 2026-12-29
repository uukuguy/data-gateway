"""Offline import gate for bundled gateway/provider distributions."""
import importlib
import importlib.metadata
import json
from pathlib import Path

MODULES = ('data_gateway.monitor_routes', 'data_gateway.monitor_store', 'data_gateway.runtime_monitor',
           'data_gateway.series_analysis', 'data_gateway.series_months', 'data_gateway.series_store', 'data_gateway.series_tools',
           'grid_database.binding_migration', 'grid_database.directory_projection', 'grid_database.navigation_policy', 'grid_database.access_guard', 'data_gateway.task_contract', 'data_gateway.artifact_contract', 'data_gateway.file_artifacts',
           'data_gateway.data_maintenance', 'epri_national_dispatch_bus.exports', 'epri_national_dispatch_bus.hourly_mean',
           'epri_national_dispatch_bus.hourly_export_source', 'epri_national_dispatch_bus.series_alignment',
           'epri_national_dispatch_bus.offline_snapshot', 'epri_national_dispatch_bus.data_atlas', 'epri_national_dispatch_bus.binding_atlas', 'epri_national_dispatch_bus.history_records',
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
    for relative in ('assets/toolsets/registration.schema.json', 'assets/toolsets/manifest.schema.json', 'assets/database-catalog.html',
                     'assets/monitor.html', 'assets/monitor.js', 'assets/workbench.html', 'assets/workbench-layout.js',
                     'assets/mark.svg', 'assets/sgai-tokens.css', 'assets/sgai-shell.css', 'assets/sgai-shell.js'):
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


async def check_series_runtime(root, parameters):
    """Exercise opt-in discovery and frozen replay in a separate installed process."""
    import asyncio
    from mcp import ClientSession
    from mcp.client.stdio import stdio_client
    start, end = "2024-07-01T00:00:00+08:00", "2024-07-01T00:30:00+08:00"
    catalog = root / "analysis.json"
    catalog.write_text(json.dumps({"schema": "gateway-series/1", "series": [{
        "id": "release", "provider": "synthetic-example", "tool": "get_operation_series",
        "arguments": {"data_ref": "release.load"}, "object_id": "release.load",
        "canonical_id": "grid", "metric": "load", "scope": "synthetic", "direction": "in",
        "revision": "fixture-v1", "approved": True, "evidence": "synthetic-release",
        "unit": "MW", "sampling": "interval_mean", "seconds": 900,
        "valid_from": "2024-06-01T00:00:00+08:00", "valid_to": "2024-08-01T00:00:00+08:00",
    }]}))
    env = {**parameters.env, "DATA_GATEWAY_SERIES_CATALOG": str(catalog)}
    async with asyncio.timeout(30):
        async with stdio_client(parameters.model_copy(update={"env": env})) as (reader, writer):
            async with ClientSession(reader, writer) as session:
                await session.initialize()

                async def invoke(name, **arguments):
                    response = await session.call_tool(name, arguments)
                    packet = response.structuredContent
                    if response.isError or not packet or packet.get("status") != "ok":
                        raise RuntimeError("Installed analysis failed: " + name)
                    return packet

                found = await invoke("discover_series_sources", query="grid")
                if [row["id"] for row in found["data"]["candidates"]] != ["release"]:
                    raise RuntimeError("Installed series catalog did not resolve the synthetic grid")
                monthly = await invoke("prepare_monthly_comparison", power_series_id="release",
                                       baseline_month="2024-06", target_month="2024-07", period_hours=6,
                                       expected_catalog_revision=found["data"]["catalog_revision"])
                if (monthly["data"]["source_accessed"] or monthly["data"]["budget"]["expected_points"] != 61 * 96
                        or monthly["data"]["formula"] != "gateway-months/1"):
                    raise RuntimeError("Installed monthly preflight does not match the calendar")
                packet = await invoke("prepare_series_plan", series_ids=["release"], start_time=start,
                                      end_time=end, operation="energy", execute_short=True,
                                      expected_catalog_revision=found["data"]["catalog_revision"])
                ref = packet["data"]["plan_ref"]
                replay = await invoke("run_series_plan", plan_ref=ref, action="replay")
                evidence = await invoke("read_series_evidence", plan_ref=ref, shard=0)
                if (packet["data"]["series"][0]["covered_total"] != "55"
                        or [row[1] for row in evidence["data"]["rows"]] != [100, 120]
                        or packet["provenance"]["analysis"]["result_sha256"] !=
                           replay["provenance"]["analysis"]["result_sha256"]):
                    raise RuntimeError("Installed analysis differs from the retained synthetic inputs")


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
        environment = {key: value for key, value in os.environ.items() if not key.startswith('DATA_GATEWAY_')}
        environment.update(DATA_GATEWAY_AGGREGATE_AUTOSTART='0', DATA_GATEWAY_STATE_DIR=str(root),
                           DATA_GATEWAY_DIAGNOSTICS_PATH=str(root / 'calls.jsonl'))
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
        await check_series_runtime(root, parameters)
        return {'status': 'passed', 'series': 'verified', 'called_tools': called, 'source_checked': False,
                'transport': 'stdio', 'business': {'values': values, 'invalid_arguments_rejected': True,
                    'origin': 'synthetic', 'tool': 'get_operation_series'}}

    with tempfile.TemporaryDirectory(prefix='gateway-release-check-') as directory:
        return asyncio.run(run(Path(directory)))


def main():
    report = check_distribution()
    report['resources'] = check_resources()
    report['runtime'] = check_runtime()
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__ == '__main__':
    main()
