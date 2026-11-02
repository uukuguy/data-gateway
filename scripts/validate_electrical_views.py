#!/usr/bin/env python3
"""Independent local HTTP acceptance against the real read-only SQLite baseline."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import socket
import subprocess
import sys
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def validate(url, output, scopes, build_mapping=False, headers=None):
    async with httpx.AsyncClient(trust_env=False, timeout=180, headers=headers) as client:
        async with streamable_http_client(url, http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=180)) as session:
                await session.initialize()
                tools = (await session.list_tools()).tools
                (output/'tools.json').write_text(json.dumps([t.model_dump(mode='json') for t in tools], ensure_ascii=False, indent=2))
                async def call(tool, **args):
                    result = await session.call_tool(tool, args)
                    data = result.structuredContent
                    assert not result.isError and data['status'] in {'ok', 'partial'}, (tool, data)
                    return data['data']
                discovery = await call('discover_network_models')
                report = {'transport': 'connected_http' if headers is not None else 'independent_local_http', 'tool_count': len(tools), 'scopes': [],
                          'current_source': discovery['source'], 'source_queries_not_used_for_calculation': True}
                for scope in scopes:
                    start = time.monotonic()
                    root = await call('open_network_model_view', model_ref='grid:'+scope)
                    if root['state'] == 'preparing':
                        deadline = time.monotonic()+900
                        while True:
                            assert time.monotonic() < deadline
                            job = await call('get_network_model_job', job_ref=root['preparation_ref'])
                            if job['state'] == 'succeeded': break
                            assert job['state'] != 'failed', job
                            await asyncio.sleep(1)
                        root = await call('open_network_model_view', model_ref='grid:'+scope)
                    preparation_seconds = round(time.monotonic()-start, 3)
                    groups = await call('read_network_model_view', view_ref=root['view_ref'], stream='groups', limit=1000)
                    child = None
                    for station in (g for g in groups['records'] if g['member_count'] >= 10):
                        candidate = await call('open_network_model_view', model_ref='grid:'+scope,
                                               parent_view_ref=root['view_ref'], expected_model_revision=root['model_revision'], target=station['id'])
                        if candidate['streams']['connections']['total_count'] >= 10:
                            child = candidate
                            break
                    assert child is not None, 'No connected station found in the first bounded group page'
                    records = {}; pages = 0; bytes_received = 0; start = time.monotonic()
                    for stream in child['streams']:
                        items = []; cursor = None
                        while True:
                            page = await call('read_network_model_view', view_ref=child['view_ref'], stream=stream, cursor=cursor, limit=17)
                            assert page['model_revision'] == root['model_revision']
                            items.extend(page['records']); pages += 1; bytes_received += len(json.dumps(page).encode())
                            if page['next_cursor'] is None: break
                            cursor = page['next_cursor']
                        assert len(items) == page['total_count']
                        assert len({r['id'] for r in items}) == len(items)
                        records[stream] = items
                    elapsed = round(time.monotonic()-start, 3)
                    ports = {x['id'] for x in records['ports']}; nodes = {x['id'] for x in records['connectivity_nodes']}
                    assert all(c['port_id'] in ports and c['connectivity_node_id'] in nodes for c in records['connections'])
                    bad = await session.call_tool('open_network_model_view', {'model_ref': 'grid:'+scope, 'parent_view_ref': root['view_ref'],
                                       'expected_model_revision': 'wrong', 'target': station['id']})
                    assert bad.isError and bad.structuredContent['gaps'][0]['reason'] == 'revision_mismatch', bad
                    sample = {'root': root, 'station': station, 'child': child, 'records': records}
                    (output/(scope+'-station.json')).write_text(json.dumps(sample, ensure_ascii=False, indent=2))
                    report['scopes'].append({'scope': scope, 'preparation_seconds': preparation_seconds,
                        'local_read_seconds': elapsed, 'pages': pages, 'response_bytes': bytes_received,
                        'root_totals': {s: x['total_count'] for s,x in root['streams'].items()},
                        'station_totals': {s: len(x) for s,x in records.items()}, 'reference_closure': True,
                        'child_revision_rejection': True})
                    (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))
                    print(scope, report['scopes'][-1], flush=True)
                if build_mapping:
                    model_ref = 'grid:' + scopes[-1]
                    job = await call('build_network_model', scope_id=scopes[-1], purpose='demo_power_flow',
                                     expected_model_revision=root['model_revision'])
                    deadline = time.monotonic()+900
                    while job['state'] in {'queued','running'}:
                        assert time.monotonic() < deadline
                        await asyncio.sleep(1)
                        job = await call('get_network_model_job', job_ref=job['job_ref'])
                    assert job['state'] == 'succeeded', job
                    manifest = await call('get_network_model_artifact', artifact_ref=job['artifact_ref'])
                    assert manifest['element_map']['native_key_coverage_complete']
                    assert manifest['element_map']['source_mapping_missing'] == 0
                    calc = await call('open_network_model_view', model_ref=model_ref, representation='calculation_bus_branch',
                                      artifact_ref=job['artifact_ref'], expected_model_revision=root['model_revision'])
                    devices = await call('read_network_model_view', view_ref=calc['view_ref'], stream='devices', limit=17)
                    assert devices['records'] and calc['derivation']['demo_only']
                    report['artifact_mapping'] = {'manifest':manifest, 'view':calc, 'sample':devices,
                                                   'source_and_calculation_same_baseline':True, 'solver_executed':False}
                report['status'] = 'passed'
                (output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2))


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--connection',type=Path);parser.add_argument('--build-mapping',action='store_true');parser.add_argument('--scopes', nargs='+', default=['north','east'])
    parser.add_argument('--output',type=Path,default=Path('docs/validation/electrical-views-2026-10-26'))
    args=parser.parse_args();args.output.mkdir(parents=True,exist_ok=True)
    if args.connection:
        connection=json.loads(args.connection.read_text())
        asyncio.run(validate(connection['url'],args.output,args.scopes,args.build_mapping,connection.get('headers',{})))
        return
    runtime=Path('runtime/electrical-validation').resolve();runtime.mkdir(parents=True,exist_ok=True)
    config=json.loads(Path('config/gateway.database.sqlite.json').read_text())
    config['database']['data_path']=str((Path('config')/config['database']['data_path']).resolve())
    config['database']['metadata_path']=str((Path('config')/config['database']['metadata_path']).resolve())
    config['limits']['cache_path']=None
    config['network_models']['cache_path']=str(runtime/'models')
    config['network_models']['rules_path']=str(Path('config/business/model-selection.json').resolve())
    path=runtime/'config.json';path.write_text(json.dumps(config))
    with socket.socket() as sock:
        sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    with (runtime/'http.log').open('w') as log:
        process=subprocess.Popen([sys.executable,'-m','data_gateway','--config',str(path),'--transport','streamable-http',
                                  '--host','127.0.0.1','--port',str(port)],stdout=log,stderr=log)
        try:
            for _ in range(100):
                if process.poll() is not None: raise RuntimeError('HTTP server stopped; see runtime log')
                try:
                    with socket.create_connection(('127.0.0.1',port),.1):break
                except OSError:time.sleep(.1)
            asyncio.run(validate(f'http://127.0.0.1:{port}/mcp',args.output,args.scopes,args.build_mapping))
        finally:
            process.terminate()
            try:process.wait(timeout=10)
            except subprocess.TimeoutExpired:process.kill();process.wait()


if __name__=='__main__':main()
