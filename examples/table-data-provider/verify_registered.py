"""Verify a registered provider using a plain MCP client, without workbench code."""
import argparse
import asyncio
from datetime import timedelta
import json
from pathlib import Path

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def verify(connection_path, require_live_change=False):
    connection=json.loads(Path(connection_path).read_text())
    observed=[]
    async with httpx.AsyncClient(headers=connection['headers'],trust_env=False,timeout=30) as http:
        async with streamable_http_client(connection['url'],http_client=http) as (reader,writer,_):
            async with ClientSession(reader,writer,read_timeout_seconds=timedelta(seconds=30)) as client:
                await client.initialize()
                names={t.name for t in (await client.list_tools()).tools}
                required={'catalog_list_tables','catalog_describe_table','catalog_read_rows'}
                assert required<=names, 'Registered data tools missing'
                async def call(name,arguments):
                    response=await client.call_tool(name,arguments)
                    assert not response.isError, name
                    observed.append(name)
                    return response.structuredContent
                tables=await call('catalog_list_tables',{})
                assert any(t['table']=='SYN_GRID' for t in tables['data']['tables'])
                definition=await call('catalog_describe_table',{'table':'main.SYN_GRID'})
                assert definition['data']['primary_key']==['ID']
                rows=await call('catalog_read_rows',{'table':'main.SYN_LOAD','filters':{'GRID_ID':'SYN-1'},'limit':4})
                assert len(rows['data']['rows'])==4
                assert all(row['GRID_ID']=='SYN-1' for row in rows['data']['rows'])
                live=await call('catalog_read_rows',{'table':'main.SYN_GRID','filters':{'ID':'SYN-REGISTERED' if require_live_change else 'SYN-1'}})
                assert live['data']['rows']
                if require_live_change:
                    assert live['data']['rows'][0]['NAME']=='注册后新增合成电网'
                return {'status':'passed','transport':'streamable-http','client':'standard MCP SDK',
                        'registered_tools':sorted(required),'calls':observed,'filtered_rows':4,
                        'post_registration_database_change_visible':require_live_change,
                        'source_instance':rows['provenance']['source_instance']}


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--connection',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--require-live-change',action='store_true',help='Require the post-registration synthetic test record')
    args=parser.parse_args()
    result=asyncio.run(verify(args.connection,args.require_live_change))
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print('Registered provider verified: table discovery, schema and filtered records.' + (' Post-registration data change verified.' if args.require_live_change else ''))
