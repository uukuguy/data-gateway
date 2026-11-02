#!/usr/bin/env python3
"""Verify optional display hierarchy over the actual HTTP MCP service."""
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    connection=json.loads(Path('runtime/network-gateway/connection.json').read_text())
    async with httpx.AsyncClient(headers=connection['headers'],trust_env=False,timeout=180) as client:
        async with streamable_http_client(connection['url'],http_client=client) as (r,w,_):
            async with ClientSession(r,w,read_timeout_seconds=timedelta(seconds=180)) as session:
                await session.initialize()
                async def call(**args):
                    reply=await session.call_tool('get_network_topology_view',args)
                    assert not reply.isError,reply
                    assert reply.structuredContent['status']=='ok',reply
                    return reply.structuredContent['data']
                nodes=[];edges=[];no=eo=0;ref=None;pages=0
                while True:
                    page=await call(scope_id='north',level='region',node_offset=no,edge_offset=eo,limit=200,expected_view_ref=ref)
                    ref=page['view_ref'];pages+=1
                    nodes.extend(page['nodes']);edges.extend(page['edges'])
                    if page['next_node_offset'] is None and page['next_edge_offset'] is None:break
                    no=page['next_node_offset'] if page['next_node_offset'] is not None else page['total_nodes']
                    eo=page['next_edge_offset'] if page['next_edge_offset'] is not None else page['total_edges']
                assert len(nodes)==page['total_nodes'] and len(edges)==page['total_edges']
                assert len({n['id'] for n in nodes})==len(nodes)
                assert len({e['id'] for e in edges})==len(edges)
                ids={n['id'] for n in nodes}
                assert all(e['source'] in ids and e['target'] in ids for e in edges)
                station=next(n for n in nodes if not n.get('boundary') and n.get('expand'))
                grouped=await call(scope_id='north',**station['expand'],limit=1000)
                detail=await call(scope_id='north',level='equipment',selected_object_id=station['id'],limit=1000)
                default=await call(scope_id='north',selected_object_id=station['id'],limit=1000)
                assert default['level'] is None and not default['display_grouping_only']
                assert grouped['level']=='station' and detail['level']=='equipment'
                assert not any(p['electrical_equivalence_performed'] for p in [page,grouped,detail,default])
                report={'status':'passed','scope':'north','region_total_nodes':len(nodes),'region_total_edges':len(edges),
                    'pages_verified':pages,'all_region_edges_have_endpoints':True,'selected_station':station,
                    'station_view':grouped,'equipment_view':detail,'default_unlayered':default,
                    'display_groups_are_not_electrical_equivalents':True,'other_physical_machine_tested':False}
                output=Path('docs/validation/topology-views-2026-10-25');output.mkdir(parents=True,exist_ok=True)
                (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
                print(f'Optional views passed: {len(nodes)} stations, {len(edges)} source lines, {pages} pages; station/detail/default checked')


if __name__=='__main__':asyncio.run(main())
