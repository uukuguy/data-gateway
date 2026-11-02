import asyncio,json
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
async def main():
 c=json.loads(Path('runtime/connections/local-integration.json').read_text());evidence={}
 async with httpx.AsyncClient(headers=c.get('headers'),trust_env=False,timeout=60) as http:
  async with streamable_http_client(c['url'],http_client=http) as (reader,writer,_):
   async with ClientSession(reader,writer) as s:
    await s.initialize()
    async def call(n,a={}):
     r=await s.call_tool(n,a);v=r.structuredContent
     evidence.setdefault(n,[]).append(v)
     return v
    await call('discover_network_models')
    r=await call('find_business_objects',{'object_type':'grid','name':'北京电网','limit':5})
    objects=(r.get('data') or {}).get('objects',[])
    if len(objects)==1:
     ref=objects[0]['object_ref']
     m=await call('list_object_metrics',{'object_ref':ref,'query':'发电有功','limit':20})
     options=[q for x in (m.get('data') or {}).get('metrics',[]) for q in x.get('query_options',[])]
     if options:
      r=await call('discover_metric_sources',{'metric_ref':options[0]['metric_ref'],'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-01T00:05:00+08:00'})
      print('Beijing source discovery:',r['status'])
    Path('docs/validation/dispatch-guide-2026-10-27/live-check.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2))
    print('Evidence saved; model and object lists checked over fixed integration MCP.')
asyncio.run(main())
