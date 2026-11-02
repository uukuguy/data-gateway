#!/usr/bin/env python3
"""Check business-task support for candidate provincial test scopes over MCP."""
import argparse
import asyncio
import json
from pathlib import Path
import time

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(args):
    connection = json.loads(args.connection.read_text())
    args.output.mkdir(parents=True, exist_ok=True)
    candidates = [('北京电网','north'), ('天津电网','north'), ('上海电网','east'),
                  ('安徽电网','east'), ('湖北电网','central'), ('江苏电网','east'),
                  ('山东电网','north'), ('浙江电网','east')]
    report = {'status': 'running', 'window': {'start_time':'2025-06-01T00:00:00+08:00',
              'end_time':'2025-06-02T00:00:00+08:00'}, 'candidates': [], 'calls': []}
    def save():
        (args.output/'report.json').write_text(json.dumps(report, ensure_ascii=False, indent=2)+'\n')
    async with httpx.AsyncClient(headers=connection.get('headers'), trust_env=False, timeout=30) as client:
        async with streamable_http_client(connection['url'], http_client=client) as (reader, writer, _):
            async with ClientSession(reader, writer) as session:
                await session.initialize()
                async def call(name, arguments):
                    start = time.monotonic()
                    result = await session.call_tool(name, arguments)
                    payload = result.structuredContent
                    record = {'tool': name, 'arguments': arguments, 'seconds': time.monotonic()-start,
                              'isError': result.isError, 'response': payload}
                    report['calls'].append(record); save()
                    assert payload is not None, result
                    return payload
                roots = {}
                for name, region in candidates:
                    item = {'name': name, 'root_scope': region}
                    report['candidates'].append(item)
                    found = await call('find_business_objects', {'object_type':'grid', 'name':name, 'limit':5})
                    objects = (found.get('data') or {}).get('objects', [])
                    if len(objects) != 1:
                        item['identity_status'] = 'not_unique'; save(); continue
                    ref = item['object_ref'] = objects[0]['object_ref']
                    item['resource_summary'] = await call('summarize_region_resources', {'scope':ref})
                    metrics = await call('list_object_metrics', {'object_ref':ref, 'query':'发电有功', 'limit':20})
                    options = [q for m in (metrics.get('data') or {}).get('metrics', []) for q in m.get('query_options', [])]
                    if options:
                        metric = options[0]['metric_ref']
                        sources = await call('discover_metric_sources', {'metric_ref':metric, **report['window']})
                        item['metric_sources'] = sources
                        available = (sources.get('data') or {}).get('sources', [])
                        if available:
                            item['statistics'] = await call('query_object_series', {'metric_ref':metric,
                                'source_id':available[0]['source_id'], **report['window'],
                                'statistics':['min','max','mean','count'], 'resolution':'period'})
                    item['weather'] = await call('query_grid_weather', {'object_ref':ref, **report['window']})
                    if region not in roots:
                        opened = await call('open_network_model_view', {'model_ref':'grid:'+region, 'view_schema':'gateway-electrical-view/2'})
                        assert opened['data']['state']=='ready', opened
                        root = opened['data']; nodes = []; cursor = None
                        while True:
                            page = await call('read_network_model_view', {'view_ref':root['view_ref'], 'stream':'summary_nodes', 'limit':1000, 'cursor':cursor})
                            nodes.extend(page['data']['records']); cursor = page['data']['next_cursor']
                            if cursor is None: break
                        roots[region] = (root, nodes)
                    root, nodes = roots[region]
                    matches = [node for node in nodes if node.get('source_ref') ==
                               {'source_instance':ref['source_instance'],'table':'SG_CON_PWRGRID_B','object_id':ref['object_id']}]
                    item['grid_target_count'] = len(matches)
                    if len(matches) == 1:
                        arguments = {'model_ref':root['model_ref'], 'parent_view_ref':root['view_ref'],
                                     'expected_model_revision':root['model_revision'], 'target':matches[0]['expand_target']}
                        item['first_open'] = await call('open_network_model_view', arguments)
                        item['warm_open'] = await call('open_network_model_view', arguments)
                        child = item['warm_open']['data']
                        assert child['model_revision']==root['model_revision'] and child['selection_ref']==root['selection_ref']
                        item['overview'] = await call('read_network_model_view', {'view_ref':child['view_ref'], 'stream':'summary_nodes','limit':1000})
                        item['device_sample'] = await call('read_network_model_view', {'view_ref':child['view_ref'], 'stream':'devices','limit':5})
                        item['connection_sample'] = await call('read_network_model_view', {'view_ref':child['view_ref'], 'stream':'connections','limit':5})
                        stations = [n for n in item['overview']['data']['records'] if n.get('group_kind')=='station']
                        if stations:
                            station = await call('open_network_model_view', {'model_ref':root['model_ref'],
                                'parent_view_ref':child['view_ref'], 'expected_model_revision':root['model_revision'],
                                'target':stations[0]['expand_target']})
                            item['station_view'] = station
                            item['station_connections'] = await call('read_network_model_view', {'view_ref':station['data']['view_ref'],'stream':'connections','limit':5})
                    save()
                    print(name, 'tasks checked', flush=True)
                report['status']='completed';save()


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    asyncio.run(run(parser.parse_args()))
