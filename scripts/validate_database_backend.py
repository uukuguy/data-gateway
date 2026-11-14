#!/usr/bin/env python3
"""Validate one shared backend via real MCP; SQLite-only mode never contacts Dameng."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def probe(config, parameters=None):
    parameters = parameters or StdioServerParameters(command=sys.executable,
        args=['-m', 'data_gateway', '--config', str(config.resolve()), '--transport', 'stdio'], env=dict(os.environ))
    results = {}
    async with stdio_client(parameters) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = await session.list_tools()
            results['tools'] = [t.name for t in tools.tools]
            async def call(name, args):
                response = await session.call_tool(name, args)
                if response.isError or response.structuredContent is None:
                    raise RuntimeError('MCP validation failed: ' + name)
                return response.structuredContent
            results['capabilities'] = await call('discover_data_capabilities', {})
            results['catalog'] = await call('search_data_catalog', {'query': 'SG_SYS_MEAS_B', 'limit': 5})
            results['structure'] = await call('describe_source_table', {'table': 'SG_SYS_MEAS_B'})
            results['dictionary'] = await call('query_source_records', {'table': 'SG_SYS_MEAS_B', 'filters': {'OBJ_ID': '0101', 'MEAS_ID': '00001001'}, 'limit': 5})
            results['unit'] = await call('query_source_records', {'table': 'SG_DIC_MEASTYPE', 'columns': ['CODE', 'NAME_CHN', 'DIMENSION'], 'filters': {'CODE': '1001'}})
            minute = {'mapping': 'grid.minute', 'object_id': '0101110000', 'measurement_id': '11012001',
                      'source_id': '0021110000', 'start_time': '2025-06-01T00:00:00+08:00', 'end_time': '2025-06-01T00:05:00+08:00'}
            results['minute'] = await call('query_database_series', minute)
            results['statistics'] = await call('query_database_series', {**minute, 'statistics': ['min', 'max', 'mean', 'count'], 'cache_mode': 'bypass'})
            results['seconds'] = await call('query_database_series', {'mapping': 'grid.frequency.seconds', 'object_id': '0101110000',
                      'measurement_id': '00001001', 'source_id': '0021110000', 'start_time': '2025-01-01T00:00:00+08:00', 'end_time': '2025-01-01T00:00:05+08:00'})
    assert len(results['minute']['data']['points']) == 5
    assert len(results['seconds']['data']['points']) == 5
    assert results['statistics']['data'][0]['result']['data']['count'] == 5
    assert results['unit']['data']['rows'][0]['DIMENSION'] == 'Hz'
    return results


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--sqlite-config', required=True, type=Path)
    parser.add_argument('--dameng-config', type=Path)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--sqlite-scope', choices=['recorded_subset', 'full_snapshot'], default='recorded_subset')
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    sqlite = await probe(args.sqlite_config)
    (args.output / 'sqlite-mcp.json').write_text(json.dumps(sqlite, ensure_ascii=False, indent=2))
    if args.dameng_config:
        dameng = await probe(args.dameng_config)
        (args.output / 'dameng-mcp.json').write_text(json.dumps(dameng, ensure_ascii=False, indent=2))
        for key in ['minute', 'seconds']:
            assert sqlite[key]['data']['points'] == dameng[key]['data']['points'], key
            assert sqlite[key]['provenance']['unit'] == dameng[key]['provenance']['unit'], key
        assert sqlite['statistics']['data'][0]['result']['data'] == dameng['statistics']['data'][0]['result']['data']
        assert sqlite['structure']['data']['primary_key'] == dameng['structure']['data']['primary_key']
        assert sqlite['dictionary']['data']['rows'] == dameng['dictionary']['data']['rows']
    report = {'status': 'passed', 'sqlite_mcp': True, 'dameng_mcp': bool(args.dameng_config),
              'engine_parity': bool(args.dameng_config), 'native_minute_and_seconds_preserved': True,
              'sqlite_validation_scope': ('full imported snapshot; sampled windows do not prove continuous annual coverage'
                                          if args.sqlite_scope == 'full_snapshot' else
                                          'recorded export subset; not full annual coverage'),
              'checks': ['catalog', 'composite_key', 'dictionary', 'unit', 'minute_points', 'second_points', 'shared_statistics']}
    (args.output / 'summary.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(report, ensure_ascii=False))


if __name__ == '__main__':
    asyncio.run(main())
