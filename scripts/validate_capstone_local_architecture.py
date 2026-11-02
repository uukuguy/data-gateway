"""Run the current Capstone MCP client against isolated synthetic gateway instances.

No model call or Capstone service/configuration change is performed. The extension
case temporarily updates one registration in the explicitly selected test lab.
"""
import argparse
import asyncio
from copy import deepcopy
import csv
from datetime import datetime, timedelta
import hashlib
import importlib.util
import ipaddress
import json
import math
from pathlib import Path
import sys
import time
from urllib.parse import urlsplit

import httpx


POLICY = {'schema': 'capstone-data-gateway/2', 'resource_id': 'data-gateway',
          'namespace': 'data_gateway_', 'admission': 'trusted-service-safe-effects'}


def loopback(url):
    address = urlsplit(url)
    if address.scheme != 'http' or not ipaddress.ip_address(address.hostname).is_loopback:
        raise ValueError('Acceptance requires an explicit HTTP loopback instance')


def save(folder, name, value):
    (folder / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n')


def client_class(args):
    connection = json.loads(args.connection.read_text())
    loopback(connection['url'])
    source = args.capstone_root / 'packages/capstone-agent/src'
    sys.path.insert(0, str(source.resolve()))
    from capstone_agent.data_gateway_mcp import DataGatewayMcp
    return DataGatewayMcp


async def consumer(args):
    client = client_class(args)(args.connection, POLICY)
    catalog = await client.prepare()
    timings = []
    save(args.output, 'catalog.json', catalog)

    async def call(label, name, arguments, *, admitted=None):
        start = time.monotonic()
        result = await client.call('data_gateway_' + name, arguments, admitted or catalog)
        save(args.output, label + '.json', result)
        timings.append({'case': label, 'tool': name, 'seconds': round(time.monotonic() - start, 4),
                        'response_bytes': len(json.dumps(result, ensure_ascii=False).encode())})
        if result.get('isError'):
            raise AssertionError('Tool returned error: ' + label)
        return result['structuredContent']

    discovered = await call('gateway', 'discover_gateway', {})
    if args.case == 'zero':
        assert not discovered['data']['toolsets'] and not discovered['data']['data_sources']
        assert len(catalog['tools']) == 4
        contract = await call('diagnostics_contract', 'describe_gateway_contract', {'concept': 'diagnostics'})
        assert contract['data']['scope'] == 'platform'
        result = await platform_trace(args, contract['data']['available_tools'])
    elif discovered['data']['data_environment'] != 'synthetic':
        raise ValueError('This acceptance must not use a real-data environment')
    elif args.case == 'research':
        result = await research(args, call)
    else:
        result = await extensions(args, client, catalog, call)
    result.update(status='passed', case=args.case, client='Capstone current-source DataGatewayMcp',
                  tools_admitted=len(catalog['tools']), model_called=False,
                  full_agent_task_verified=False, timings=timings,
                  client_source_sha256=hashlib.sha256(
                      Path(sys.modules[client.__class__.__module__].__file__).read_bytes()).hexdigest())
    save(args.output, 'acceptance.json', result)
    print(json.dumps({'status': result['status'], 'case': args.case, 'calls': len(timings),
                      'output': str(args.output)}, ensure_ascii=False))


async def platform_trace(args, tools):
    """Check the application's metadata contract independently of its client adapter."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client
    connection = json.loads(args.connection.read_text())
    context = {'task_id': 'architecture-local-study', 'run_id': 'local-revision-1',
               'trace_id': 'architecture-local-trace', 'parent_span_id': 'application-step-1'}
    responses = []
    async with httpx.AsyncClient(headers=connection['headers'], trust_env=False, timeout=30) as http:
        async with streamable_http_client(connection['url'], http_client=http) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                for name in tools:
                    arguments = {'concept': 'diagnostics'} if name == 'describe_gateway_contract' else {}
                    response = await session.call_tool(name, arguments, meta={'gateway/diagnostics': context})
                    assert not response.isError
                    provenance = response.structuredContent['provenance']
                    assert all(provenance.get(key) == value for key, value in context.items())
                    assert provenance['chain_scope'] == 'task_correlated'
                    responses.append({'tool': name, 'provenance': provenance})
    save(args.output, 'platform-trace.json', responses)
    return {'zero_registered_toolsets': True, 'platform_diagnostics_available': True,
            'application_metadata_echo_verified': True, 'platform_trace_calls': len(responses)}


def assert_day_statistics(series, statistics):
    points = series['data']['points']
    valid = [p['value'] for p in points if p.get('valid') and p.get('value') is not None]
    data = statistics['data']
    assert valid and data['count'] == len(valid)
    for key, value in [('min', min(valid)), ('max', max(valid)), ('mean', sum(valid) / len(valid))]:
        actual = data[key]['value'] if isinstance(data[key], dict) else data[key]
        assert math.isclose(value, actual, rel_tol=1e-10), key
    assert statistics['provenance']['unit'] == series['data']['unit']
    return points


async def research(args, call):
    await call('objects', 'discover_object_catalog', {})
    await call('inventory', 'discover_data_inventory', {})
    broad = await call('load_discovery', 'find_operation_data', {'query': '负荷'})
    matches = await call('object_indicators', 'find_operation_data', {'query': args.object_name})
    descriptor = next(d for d in matches['data'] if d['data_ref'] == args.data_ref)
    assert descriptor['origin'] == 'synthetic' and descriptor['semantics_confirmed']
    objects = await call('grid_objects', 'find_business_objects',
                         {'object_type': 'grid', 'name': descriptor['object_name'], 'limit': 5})
    assert len(objects['data']['objects']) == 1
    object_ref = objects['data']['objects'][0]['object_ref']
    left = datetime.fromisoformat(args.start)
    right = datetime.fromisoformat(args.end)
    assert left.tzinfo and right.tzinfo and right > left
    day_end = (left + timedelta(days=1)).isoformat()
    series = await call('load_day', 'get_operation_series',
                        {'data_ref': args.data_ref, 'start_time': args.start, 'end_time': day_end})
    assert series['status'] == 'ok' and series['provenance']['origin'] == 'synthetic'
    queries = [{'data_ref': args.data_ref, 'start_time': left.replace(year=year).isoformat(),
                'end_time': right.replace(year=year).isoformat(),
                'statistics': ['min', 'max', 'mean', 'count']} for year in [left.year, left.year - 1, left.year - 2]]
    queries.append({'data_ref': args.data_ref, 'start_time': args.start, 'end_time': day_end,
                    'statistics': ['min', 'max', 'mean', 'count']})
    batch = await call('annual_statistics', 'get_operation_statistics', {'queries': queries})
    items = batch['data']
    assert len(items) == 4 and items[0]['result']['status'] == 'ok'
    points = assert_day_statistics(series, items[3]['result'])
    assert all(left <= datetime.fromisoformat(p['time']) < left + timedelta(days=1) for p in points)
    sources = {p['source_id'] for p in points}
    assert len(sources) == 1, 'Do not merge synthetic scenarios'
    weather = await call('weather_day', 'query_grid_weather',
                         {'object_ref': object_ref, 'source_id': next(iter(sources)),
                          'start_time': args.start, 'end_time': day_end, 'max_records': 100})
    observations = weather['data']['observations']
    assert observations and all(o['source_id'] in sources for o in observations)
    assert all(o['timezone'] == 'Asia/Shanghai' for o in observations)
    columns = ['object_name', 'indicator', 'data_ref', 'unit', 'year', 'start', 'end',
               'status', 'min', 'max', 'mean', 'count', 'gap_reasons', 'origin']
    with (args.output / 'core-indicators.csv').open('w', newline='') as output:
        writer = csv.DictWriter(output, fieldnames=columns)
        writer.writeheader()
        for item in items[:3]:
            query, result = item['query'], item['result']
            data = result['data'] or {}
            writer.writerow({**{k: descriptor[k] for k in ['object_name', 'indicator', 'data_ref', 'unit']},
                             'year': datetime.fromisoformat(query['start_time']).year,
                             'start': query['start_time'], 'end': query['end_time'], 'status': result['status'],
                             **{k: data.get(k, {}).get('value', '') if isinstance(data.get(k), dict)
                                else data.get(k, '') for k in ['min', 'max', 'mean', 'count']},
                             'gap_reasons': '|'.join(g['reason'] for g in result['gaps']), 'origin': 'synthetic'})
    with (args.output / 'load-day.csv').open('w', newline='') as output:
        writer = csv.writer(output)
        writer.writerow(['time', 'value', 'valid', 'unit', 'source_id', 'source_table'])
        for point in points:
            writer.writerow([point['time'], point['value'], point['valid'], series['data']['unit'],
                             point['source_id'], point['source_table']])
    return {'object_ref': object_ref, 'data_ref': args.data_ref, 'unit': series['data']['unit'],
            'day_points_checked': len(points), 'weather_observations': len(observations),
            'annual_states': [item['result']['status'] for item in items[:3]],
            'discovery_entries': len(broad['data']),
            'caller_task_context_transmitted': bool(series['provenance'].get('task_id') and series['provenance'].get('run_id')),
            'diagnostic_chain_scope': series['provenance'].get('chain_scope'),
            'scope': 'One explicitly selected synthetic grid and scenario; no causal claims or real-grid conclusions'}


async def extensions(args, client, catalog, call):
    loopback(args.workbench_url)
    source = json.loads(args.provider_config.read_text())
    assert source['database']['origin'] == 'synthetic'
    spec = importlib.util.spec_from_file_location('table_provider_export',
        Path(__file__).resolve().parents[1] / 'examples/table-data-provider/export_contract.py')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    identity = 'table-data-provider:table_catalog'
    async with httpx.AsyncClient(base_url=args.workbench_url, trust_env=False, timeout=60,
                                  headers={'Origin': args.workbench_url}) as http:
        async def manage(payload):
            response = await http.post('/api/toolsets/manage', json=payload)
            response.raise_for_status()
            return response.json()

        original = await manage({'action': 'export_contract', 'registration_id': identity})
        original = original.get('document', original)
        rows = []
        revisions = []
        try:
            for mode, url, auth in [('mcp', 'http://127.0.0.1:18009/mcp', 'TABLE_MCP_AUTH'),
                                     ('http', 'http://127.0.0.1:18019', 'TABLE_API_AUTH'),
                                     ('local', '', '')]:
                document = await module.export(args.provider_config, url, auth, mode)
                preview = await manage({'action': 'validate_contract', 'document': document})
                await manage({'action': 'import_contract', 'document': preview['document'],
                              'generation': preview['preview']['generation']})
                admitted = await client.prepare()
                revisions.append(admitted['revision'])
                value = await call(mode + '_rows', 'catalog_read_rows',
                                   {'table': 'main.SYN_LOAD', 'filters': {'GRID_ID': 'SYN-1'}, 'limit': 4},
                                   admitted=admitted)
                assert len(value['data']['rows']) == 4
                rows.append(value['data']['rows'])
            assert rows[0] == rows[1] == rows[2]
            assert len(set(revisions)) == 1, 'Execution binding must not change the public tool contract'
            changed = deepcopy(document)
            for tool in changed['tools']:
                if tool['name'] == 'catalog_read_rows':
                    tool['name'] = 'renamed_catalog_read_rows'
            preview = await manage({'action': 'validate_contract', 'document': changed})
            await manage({'action': 'import_contract', 'document': preview['document'],
                          'generation': preview['preview']['generation']})
            try:
                await client.call('data_gateway_catalog_read_rows', {'table':'main.SYN_LOAD','limit':1}, admitted)
            except Exception as error:
                assert str(error) == 'gateway_publication_changed', str(error)
            else:
                raise AssertionError('Stale public name was still admitted')
            refreshed = await client.prepare()
            assert 'data_gateway_catalog_read_rows' not in refreshed['tools']
            await call('renamed_rows', 'renamed_catalog_read_rows', {'table': 'main.SYN_LOAD', 'limit': 1},
                       admitted=refreshed)
        finally:
            preview = await manage({'action': 'validate_contract', 'document': original})
            await manage({'action': 'import_contract', 'document': preview['document'],
                          'generation': preview['preview']['generation'], 'allow_removals': True})
    return {'execution_modes_verified': ['mcp', 'http', 'local'], 'equal_rows': True,
            'public_contract_unchanged_across_bindings': True, 'stale_name_rejected': True,
            'refreshed_name_callable': True, 'original_registration_restored': True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--case', choices=['zero', 'research', 'extensions'], required=True)
    parser.add_argument('--capstone-root', type=Path, required=True)
    parser.add_argument('--connection', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--object-name')
    parser.add_argument('--data-ref')
    parser.add_argument('--start', default='2026-06-15T00:00:00+08:00')
    parser.add_argument('--end', default='2026-08-16T00:00:00+08:00')
    parser.add_argument('--workbench-url', default='http://127.0.0.1:18793')
    parser.add_argument('--provider-config', type=Path)
    args = parser.parse_args()
    if args.case == 'research' and not (args.object_name and args.data_ref):
        parser.error('Research requires an object name and data_ref selected from actual discovery')
    if args.case == 'extensions' and not args.provider_config:
        parser.error('Extensions requires the explicitly generated synthetic provider configuration')
    args.output.mkdir(parents=True, exist_ok=False)
    asyncio.run(consumer(args))


if __name__ == '__main__':
    main()
