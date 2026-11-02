#!/usr/bin/env python3
"""Replay exact discovered provincial metric references with statistics cache bypassed."""
import argparse
import asyncio
import json
from pathlib import Path
import time
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def run(args):
    connection=json.loads(args.connection.read_text());report={'status':'running','cache_mode':'bypass','checks':[],'calls':[]}
    async with httpx.AsyncClient(headers=connection.get('headers'),trust_env=False,timeout=30) as client:
        async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer) as session:
                await session.initialize()
                async def call(tool,arguments):
                    started=time.monotonic();result=await session.call_tool(tool,arguments)
                    payload=result.structuredContent
                    report['calls'].append({'tool':tool,'arguments':arguments,'seconds':time.monotonic()-started,'response':payload})
                    assert payload and not result.isError,payload
                    return payload['data']
                for path in args.reports:
                    prior=json.loads(path.read_text());assert prior['status']=='passed'
                    request=next(c['arguments'] for c in prior['calls'] if c['tool']=='discover_metric_sources')
                    discovered=await call('discover_metric_sources',request)
                    assert discovered['sources']
                    for source in discovered['sources']:
                        values=await call('query_object_series',{**request,'source_id':source['source_id'],
                            'statistics':['min','max','mean','count'],'resolution':'period','cache_mode':'bypass'})
                        assert values
                        for row in values:
                            result=row['result'];data=result['data'];assert result['status']=='ok'
                            assert result['provenance']['source_id']==source['source_id']
                            assert source['coverage']['complete'] and data['count']==source['coverage']['valid_points']>0
                            assert data['min']['value']<=data['mean']<=data['max']['value']
                            report['checks'].append({'object_ref':request['metric_ref']['object_ref'],
                                'source_id':source['source_id'],'count':data['count'],'unit':result['provenance']['unit'],
                                'served_from_cache':result['provenance'].get('served_from_cache',False)})
    report['status']='passed';args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print('passed',len(report['checks']),'source-specific checks')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection',type=Path,required=True);parser.add_argument('--output',type=Path,required=True);parser.add_argument('--reports',nargs='+',type=Path,required=True)
    asyncio.run(run(parser.parse_args()))
