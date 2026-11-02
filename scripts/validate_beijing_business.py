#!/usr/bin/env python3
"""Exercise provincial resource membership and bounded operational queries over MCP."""
import argparse
import asyncio
import json
from pathlib import Path
import time
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

async def run(args):
    config=json.loads(args.connection.read_text()); args.output.mkdir(parents=True,exist_ok=True)
    report={'status':'running','calls':[]}
    def save(): (args.output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    try:
        async with httpx.AsyncClient(headers=config.get('headers'),trust_env=False,timeout=30) as client:
            async with streamable_http_client(config['url'],http_client=client) as (reader,writer,_):
                async with ClientSession(reader,writer) as session:
                    await session.initialize()
                    async def call(tool, **arguments):
                        started=time.monotonic();result=await session.call_tool(tool,arguments);payload=result.structuredContent
                        report['calls'].append({'tool':tool,'arguments':arguments,'seconds':time.monotonic()-started,'response':payload});save()
                        assert payload and not result.isError,payload
                        return payload['data']
                    found=await call('find_business_objects',object_type='grid',name=args.grid_name,limit=5)
                    assert len(found['objects'])==1
                    ref=found['objects'][0]['object_ref']
                    summary=await call('summarize_region_resources',scope=ref)
                    total=0;identities=set()
                    for group in summary['groups']:
                        offset=0;count=0
                        while True:
                            page=await call('summarize_region_resources',scope=ref,member_group_ref=group['group_ref'],expected_summary_ref=summary['summary_ref'],limit=100,offset=offset)
                            assert page['total_members']==group['plant_count']
                            count+=len(page['members']);identities.update(x['object_ref']['object_id'] for x in page['members'])
                            offset=page['next_offset']
                            if offset is None:break
                        assert count==group['plant_count'];total+=count
                    assert total==len(identities)==summary['total_plants']
                    report['resource_members_verified']=total
                    metrics=await call('list_object_metrics',object_ref=ref,query='发电有功',limit=20)
                    options=[q for m in metrics['metrics'] for q in m.get('query_options',[]) if q['sample_seconds']==60]
                    assert options
                    window={'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:15:00+08:00'}
                    sources=await call('discover_metric_sources',metric_ref=options[0]['metric_ref'],**window)
                    assert sources['sources']
                    report['source_count']=len(sources['sources'])
                    report['statistics_verified'] = []
                    for source in sources['sources']:
                        statistics=await call('query_object_series',metric_ref=options[0]['metric_ref'],source_id=source['source_id'],statistics=['min','max','mean','count'],resolution='period',**window)
                        assert isinstance(statistics, list) and statistics
                        for item in statistics:
                            result=item['result'];values=result['data']
                            assert result['status'] in {'ok','partial'} and values['count'] > 0
                            assert result['provenance']['source_id'] == source['source_id']
                            assert values['min']['value'] <= values['mean'] <= values['max']['value']
                            if source.get('coverage',{}).get('complete'):
                                assert values['count'] == source['coverage']['valid_points']
                            report['statistics_verified'].append({'source_id':source['source_id'],'count':values['count']})
                    report['weather']=await call('query_grid_weather',object_ref=ref,**window)
                    report['weather_observations']=len(report['weather'].get('observations',[]))
                    report['status']='passed';save()
    except Exception as exc:
        report['status']='failed';report['error']=str(exc);save()
        raise

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--grid-name', default='北京电网');parser.add_argument('--connection',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    asyncio.run(run(parser.parse_args()))
