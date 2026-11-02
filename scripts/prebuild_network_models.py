#!/usr/bin/env python3
"""Prebuild registered source captures, readiness checks and views over authenticated MCP."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(args):
    connection = json.loads(args.connection.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    report = {'status': 'running', 'items': [], 'calls': [], 'transport': 'streamable-http',
              'calculation_executed': False, 'read_timeout_seconds': 15}
    def save():
        (args.output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    async with httpx.AsyncClient(headers=connection.get('headers'), trust_env=False, timeout=15) as client:
        async with streamable_http_client(connection['url'], http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=15)) as session:
                await session.initialize()
                async def call(name, **arguments):
                    start = time.monotonic()
                    result = await session.call_tool(name, arguments)
                    payload = result.structuredContent
                    assert payload is not None, (name, result)
                    report['calls'].append({'tool': name, 'arguments': arguments,
                                            'seconds': time.monotonic()-start,
                                            'request_id': payload['provenance']['request_id'],
                                            'status': payload['status']})
                    save()
                    assert not result.isError, (name, payload)
                    return payload['data']
                async def wait(job):
                    deadline = time.monotonic()+args.wait_seconds
                    while job['state'] in {'queued', 'running', 'preparing'}:
                        assert time.monotonic() < deadline, ('Client waiting budget exhausted; retain job reference', job)
                        await asyncio.sleep(job.get('poll_after_seconds', 2))
                        job = await call('get_network_model_job', job_ref=job.get('job_ref') or job['preparation_ref'])
                    assert job['state'] in {'succeeded', 'ready'}, job
                    return job
                discovery = await call('discover_network_models')
                report['discovery'] = discovery
                scopes = args.scopes or ['north', 'east', 'central', 'three_hua', 'state_grid']
                for index, scope in enumerate(scopes):
                    item = {'scope_id': scope, 'checks': {}, 'views': {}}
                    report['items'].append(item)
                    for purpose in ['topology', 'power_flow']:
                        submitted = await call('inspect_network_model', scope_id=scope, purpose=purpose,
                                               refresh_source=args.refresh_source and index == 0 and purpose == 'topology')
                        job = await wait(submitted)
                        item['checks'][purpose] = job
                        print(scope, purpose, job['state'], 'source_cache_hit='+str(job['inspection']['source_cache']['hit']), flush=True)
                        # A repeat must reuse the completed job, not schedule an identical scan.
                        cached = await call('inspect_network_model', scope_id=scope, purpose=purpose)
                        assert cached['state']=='succeeded' and cached['cache_hit'] and cached['job_ref']==job['job_ref']
                    baseline = item['checks']['power_flow']['inspection']['model_revision']
                    for schema in ['gateway-electrical-view/1', 'gateway-electrical-view/2']:
                        opened = await call('open_network_model_view', model_ref='grid:'+scope, view_schema=schema)
                        await wait(opened)
                        view = await call('open_network_model_view', model_ref='grid:'+scope, view_schema=schema)
                        assert view['state']=='ready' and view['model_revision']==baseline, view
                        page = await call('read_network_model_view', view_ref=view['view_ref'], stream=view['default_stream'], limit=1)
                        assert page['model_revision']==baseline
                        item['views'][schema] = {'view': view, 'first_page': page}
                    save()
                    print(scope, 'prebuilt checks and both views', flush=True)
                report['status'] = 'passed'
                report['scope_count'] = len(scopes)
                report['max_call_seconds'] = max(row['seconds'] for row in report['calls'])
                save()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--scopes', nargs='+')
    parser.add_argument('--wait-seconds', type=int, default=900)
    parser.add_argument('--refresh-source', action='store_true', help='Start one new source capture generation before rebuilding all selected scopes')
    asyncio.run(run(parser.parse_args()))
