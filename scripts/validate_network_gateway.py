#!/usr/bin/env python3
"""Verify the running LAN gateway through public HTTP, without recording credentials."""
import asyncio
import json
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main():
    connection=json.loads(Path('runtime/network-gateway/connection.json').read_text())
    status=json.loads(Path('runtime/network-gateway/status.json').read_text())
    url=connection['url'];portal=status['workbench_url']
    async with httpx.AsyncClient(trust_env=False,timeout=150) as public:
        unauthorized=await public.post(url,json={})
        assert unauthorized.status_code==401
        config=(await public.get(portal+'/api/config')).json()['gateway']
        assert config['transport']=='streamable-http' and config['url']==url
        assert config['connection_url'].startswith('http://127.0.0.1:')
    async with httpx.AsyncClient(trust_env=False,timeout=150,headers=connection['headers']) as client:
        async with streamable_http_client(url,http_client=client) as (reader,writer,_):
            async with ClientSession(reader,writer) as session:
                await session.initialize();tools=(await session.list_tools()).tools
                names={t.name for t in tools}
                assert not {'discover_measurement_services','query_measurement_history','query_source_series','query_source_statistics'} & names
                async def call(name,args):
                    result=await session.call_tool(name,args)
                    assert not result.isError and result.structuredContent is not None,name
                    return result.structuredContent
                capabilities=await call('discover_data_capabilities',{})
                assert names==set(capabilities['data']['published_tools'])
                objects=await call('find_business_objects',{'object_type':'grid','query':'北京'})
                ref=next(x['object_ref'] for x in objects['data']['objects'] if x['object_ref']['object_id']=='0101110000')
                metrics=await call('list_object_metrics',{'object_ref':ref,'query':'发电有功'})
                metric=next(m for m in metrics['data']['metrics'] if m['measurement_id']=='11012001')
                metric_ref=next(o['metric_ref'] for o in metric['query_options'] if o['sample_seconds']==60)
                args={'metric_ref':metric_ref,'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00','source_id':'0021110000'}
                series=await call('query_object_series',args)
                assert len(series['data']['points'])==5 and series['data']['points'][0]['value']==6061.34
    async with httpx.AsyncClient(trust_env=False,timeout=150) as public:
        discovery=(await public.post(portal+'/api/mcp/discover',json={})).json()
        assert {t['name'] for t in discovery['tools']}==names
        assert discovery['capabilities']['data']['label']=='SQLite 数据库后端'
        proxy=(await public.post(portal+'/api/mcp/call',json={'tool':'query_object_series','arguments':args})).json()
        assert proxy['response']['structuredContent']['data']['points']==series['data']['points']
    report={'status':'passed','mcp_url':url,'workbench_url':portal,'transport':'streamable-http',
            'tool_count':len(tools),'tools':[t.name for t in tools],'capabilities':capabilities['data'],'unauthenticated_status':401,'workbench_connection':config,
            'series':series,'same_http_service_result':True,'tested_via_lan_address':True,
            'separate_remote_machine_tested':False,'remote_dameng_contacted':False}
    output=Path('docs/validation/network-gateway-2026-10-25');output.mkdir(parents=True,exist_ok=True)
    (output/'report.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(f'LAN HTTP MCP passed: {len(tools)} applicable tools, authentication, five real points, workbench HTTP proxy')


if __name__=='__main__':asyncio.run(main())
