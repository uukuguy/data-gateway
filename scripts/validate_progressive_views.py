#!/usr/bin/env python3
"""Verify overview-first transfer using existing MCP tools; no UI rendering is asserted."""
import argparse
import asyncio
import json
from pathlib import Path
import time
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def run(args):
    connection=json.loads(args.connection.read_text())
    report={'status':'running','native_tasks_extension_used':False,'ui_rendering_verified':False,'models':[]}
    async with httpx.AsyncClient(headers=connection.get('headers'),trust_env=False,timeout=30) as client:
        async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                async def call(tool, **arguments):
                    result=await session.call_tool(tool,arguments)
                    assert not result.isError,result.structuredContent
                    return result.structuredContent['data']
                for model_ref in args.model_refs:
                    started=time.monotonic()
                    root=await call('open_network_model_view',model_ref=model_ref)
                    assert root['state']=='ready' and root['schema']=='gateway-electrical-view/2'
                    async def stream(name):
                        records=[];cursor=None
                        while True:
                            page=await call('read_network_model_view',view_ref=root['view_ref'],stream=name,limit=1000,cursor=cursor)
                            assert page['model_revision']==root['model_revision']
                            records.extend(page['records']);cursor=page['next_cursor']
                            if cursor is None:
                                assert len(records)==page['total_count']==len({r['id'] for r in records})
                                return records
                    nodes,edges=await asyncio.gather(stream('summary_nodes'),stream('summary_edges'))
                    item={'model_ref':model_ref,'model_revision':root['model_revision'],'overview_seconds':time.monotonic()-started,
                          'overview_nodes':len(nodes),'overview_edges':len(edges),'overview_streams_complete':True,
                          'overview_payload_bytes':len(json.dumps([nodes,edges],ensure_ascii=False).encode()),
                          'detail_records_downloaded_before_overview':0}
                    # Only after complete overview do we request detail pages.
                    details=await call('read_network_model_view',view_ref=root['view_ref'],stream='devices',limit=100)
                    assert details['model_revision']==root['model_revision']
                    item['detail_progress']={'received':details['returned_count'],'total':details['total_count'],
                                             'complete':details['complete'],'resume_cursor_available':bool(details['next_cursor'])}
                    report['models'].append(item)
                report['status']='passed'
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False))

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--model-refs',nargs='+',required=True)
    asyncio.run(run(parser.parse_args()))
