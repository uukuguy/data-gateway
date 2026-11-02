#!/usr/bin/env python3
"""Provincial source-model acceptance over MCP (Beijing by default)."""
import argparse
import asyncio
import json
import hashlib
from pathlib import Path
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(args):
    connection = json.loads(args.connection.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    report = {'status': 'running', 'calls': [], 'checks': {}, 'calculation_verified': False}
    def save():
        (args.output / 'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    try:
        async with httpx.AsyncClient(headers=connection.get('headers'), trust_env=False, timeout=30) as client:
            async with streamable_http_client(connection['url'], http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer) as session:
                    await session.initialize()
                    async def call(tool, **arguments):
                        start = time.monotonic()
                        result = await session.call_tool(tool, arguments)
                        payload = result.structuredContent
                        assert payload is not None
                        evidence = payload
                        if tool == 'read_network_model_view' and isinstance(payload.get('data'), dict):
                            data = payload['data']
                            records = data.get('records', [])
                            evidence = {**payload, 'data': {**data, 'records': records[:3],
                                'records_evidence': {'sample_only':True, 'actual_count':len(records),
                                    'sha256':hashlib.sha256(json.dumps(records, sort_keys=True).encode()).hexdigest()}}}
                        report['calls'].append({'tool':tool, 'arguments':arguments, 'seconds':time.monotonic()-start,
                                                'isError':result.isError, 'response':evidence})
                        save()
                        assert not result.isError, payload
                        return payload['data']
                    found = await call('find_business_objects', object_type='grid', name=args.grid_name, limit=5)
                    assert len(found['objects']) == 1
                    scope = report['scope'] = found['objects'][0]['object_ref']
                    report['resources'] = await call('summarize_region_resources', scope=scope)
                    arguments = {'scope':scope, 'selection_profile':args.selection_profile}
                    if args.refresh_source:
                        await call('open_network_model_view', **arguments, refresh_source=True)
                    opened = await call('open_network_model_view', **arguments)
                    deadline = time.monotonic() + 900
                    while opened['state'] in {'preparing', 'queued', 'running'}:
                        assert time.monotonic() < deadline, opened
                        await asyncio.sleep(2)
                        opened = await call('get_network_model_job', job_ref=opened.get('job_ref') or opened['preparation_ref'])
                    assert opened['state'] in {'succeeded', 'ready'}, opened
                    root = report['view'] = await call('open_network_model_view', **arguments)
                    assert root['state'] == 'ready'
                    warm = await call('open_network_model_view', model_ref=root['model_ref'], selection_profile=args.selection_profile)
                    assert warm['view_ref'] == root['view_ref']
                    report['checks']['warm_same_version'] = True
                    totals, examples = {}, {}
                    # Exhaust independent streams; page size is bounded and every revision checked.
                    for stream in root['streams']:
                        cursor, count, ids = None, 0, set()
                        while True:
                            page = await call('read_network_model_view', view_ref=root['view_ref'], stream=stream, limit=1000, cursor=cursor)
                            assert page['model_revision'] == root['model_revision']
                            count += len(page['records']); ids.update(r['id'] for r in page['records'])
                            if page['records'] and stream not in examples:
                                examples[stream] = page['records'][0]
                            cursor = page['next_cursor']
                            if args.smoke:
                                assert page['total_count'] == root['streams'][stream]['total_count']
                                count = page['total_count']
                                break
                            if cursor is None:
                                assert count == page['total_count'] == len(ids)
                                break
                        totals[stream] = count
                        print(stream, count, flush=True)
                    report['stream_totals'] = totals
                    assert totals['devices'] and totals['connections'] and totals['groups']
                    device = examples['devices']
                    located = await call('locate_network_model_objects', view_ref=root['view_ref'],
                                         objects=[device['source_ref']], expected_model_revision=root['model_revision'])
                    match = located['results'][0]['matches'][0]
                    assert match['element_id'] == device['id']
                    local = await call(match['read_action']['tool'], **match['read_action']['arguments'])
                    assert device['id'] in {r['id'] for r in local['records']}
                    station = {'id': device['station_refs'][0]} if device.get('station_refs') else examples['groups']
                    child = await call('open_network_model_view', model_ref=root['model_ref'], parent_view_ref=root['view_ref'],
                                       target=station['id'], expected_model_revision=root['model_revision'])
                    assert child['model_revision'] == root['model_revision']
                    assert child['streams']['devices']['total_count'] > 0, 'Selected station has no loaded devices'
                    report['station_view'] = child
                    await call('read_network_model_view', view_ref=child['view_ref'], stream='connections', limit=1000)
                    report['checks'].update(exhaustive_paging=not args.smoke, exact_object_locate=True, station_same_version=True)
                    report['status'] = 'passed'
                    save()
    except Exception as exc:
        report['status'] = 'failed'; report['error'] = str(exc); save()
        raise


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--grid-name', default='北京电网');parser.add_argument('--connection', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--selection-profile', default='station', choices=['station','provincial','regional','national','district'])
    parser.add_argument('--refresh-source', action='store_true')
    parser.add_argument('--smoke', action='store_true', help='Verify first pages and manifests against an already validated seeded capture')
    asyncio.run(run(parser.parse_args()))
