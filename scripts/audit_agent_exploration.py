#!/usr/bin/env python3
"""Capture agent-visible MCP discovery and bounded table exploration, without credentials."""
import asyncio
from datetime import timedelta
import json
from pathlib import Path
import time
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client

OUT=Path('docs/validation/agent-exploration-audit-2026-10-25')

async def main():
 OUT.mkdir(parents=True,exist_ok=True)
 connection=json.loads(Path('runtime/network-gateway/connection.json').read_text())
 async with httpx.AsyncClient(trust_env=False,headers=connection['headers'],timeout=120) as client:
  async with streamable_http_client(connection['url'],http_client=client) as (reader,writer,_):
   async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=120)) as session:
    init=await session.initialize();listing=await session.list_tools()
    report={'transport':'http','tool_count':len(listing.tools),'instructions':init.instructions,'calls':[]}
    (OUT/'tools-before.json').write_text(json.dumps([t.model_dump(mode='json') for t in listing.tools],ensure_ascii=False,indent=2)+'\n')
    async def call(tool_name,**args):
     start=time.monotonic();result=await session.call_tool(tool_name,args)
     response=result.structuredContent or {'raw_text':[c.text for c in result.content if c.type=='text']}
     report['calls'].append({'tool':tool_name,'arguments':args,'seconds':round(time.monotonic()-start,3),
       'is_error':result.isError,'response':response})
     (OUT/'mcp-before.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
     print(tool_name,str(args)[:140],response.get('status'),round(time.monotonic()-start,3),flush=True)
     return response.get('data')
    capabilities=await call('discover_data_capabilities')
    business=await call('discover_business_services')
    for q in ['短路阻抗','SG_DEV_ACLINE_P','断面','气象站','储能','电网基本']:
     await call('search_data_catalog',query=q,limit=10)
    stations=await call('search_data_catalog',query='气象站基本',limit=5)
    if not stations['tables']:
     stations=await call('search_data_catalog',query='SG_COM_WEATHERSTATION_B',limit=5)
    if stations['tables']:
     table=stations['tables'][0]['table_ref']
     description=await call('describe_data_table',table=table)
     columns=[c['name'] for c in description['columns'] if c['name'] in ['ID','NAME','NEAR_STATION']]
     await call('profile_data_table',table=table,columns=columns,sample_rows=3)
     request={'table':table,'columns':['t.'+c for c in columns],'limit':3}
     plan=await call('prepare_data_query',request=request)
     await call('execute_data_query',request=request,expected_query_ref=plan['query_ref'])
     link=next((c for c in description['columns'] if c.get('gateway_relations')),None)
     if link:
      target=link['gateway_relations'][0]['target_tables'][0]
      await call('describe_data_table',table=target)
      await call('check_data_relation',left_table=table,left_field=link['name'],right_table=target,right_field='ID',sample_rows=3)
      request={'table':table,'joins':[{'table':target,'alias':'s','left':'t.'+link['name'],'right':'s.ID','kind':'left'}],
        'columns':['t.ID','t.NAME','s.ID','s.NAME'],'limit':3}
      plan=await call('prepare_data_query',request=request)
      await call('execute_data_query',request=request,expected_query_ref=plan['query_ref'])
    objects=await call('find_business_objects',object_type='grid',name='北京电网',limit=5)
    print('object_keys',list((objects or {}).keys()),flush=True)
    if objects and objects.get('objects'):
     ref=objects['objects'][0]['object_ref']
     detail=await call('get_business_object',object_ref=ref)
     metrics=await call('list_object_metrics',object_ref=ref,limit=5)
    # The annual table identifier comes from the discovered mapping, not an invented physical name.
    if capabilities.get('database_series'):
     mapping=capabilities['database_series'][0]
     table=mapping['table_pattern'].format(year=2024)
     description=await call('describe_data_table',table=table)
     fields={c['name'] for c in description['columns']}
     cols=[x for x in [mapping.get('object_column','ID'),mapping.get('measurement_column','MEAS_ID'),mapping.get('time_column','OCCUR_TIME'),mapping.get('source_column','DATASOURCE'),'V00'] if x in fields]
     await call('profile_data_table',table=table,columns=cols,sample_rows=2)
     request={'table':table,'columns':['t.'+c for c in cols],'limit':2}
     await call('prepare_data_query',request=request)
    report['status']='audit_capture_complete'
    (OUT/'mcp-before.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')

if __name__=='__main__':asyncio.run(main())
