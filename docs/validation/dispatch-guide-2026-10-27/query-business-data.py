import asyncio,json
from pathlib import Path
import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
async def main():
 c=json.loads(Path('runtime/connections/local-integration.json').read_text());out={}
 async with httpx.AsyncClient(headers=c.get('headers'),trust_env=False,timeout=120) as http:
  async with streamable_http_client(c['url'],http_client=http) as (reader,writer,_):
   async with ClientSession(reader,writer) as s:
    await s.initialize()
    async def call(key,n,a):
     r=await s.call_tool(n,a);v=r.structuredContent;out[key]={'tool':n,'arguments':a,'response':v}
     Path('docs/validation/dispatch-guide-2026-10-27/business-data.json').write_text(json.dumps(out,ensure_ascii=False,indent=2))
     print(key, v['status'] if v else 'no_response',flush=True)
     return v['data'] if v else {}
    old=json.loads(Path('docs/validation/dispatch-guide-2026-10-27/live-check.json').read_text())
    grid=old['find_business_objects'][0]['data']['objects'][0]['object_ref']
    metric=old['list_object_metrics'][0]['data']['metrics'][0]['query_options'][0]['metric_ref']
    window={'start_time':'2025-06-01T00:00:00+08:00','end_time':'2025-06-02T00:00:00+08:00'}
    await call('beijing_sources','discover_metric_sources',{'metric_ref':metric,**window})
    for source in ['0021110000','0021990100']:
     await call('beijing_series_'+source,'query_object_series',{'metric_ref':metric,'source_id':source,**window})
    await call('beijing_stats','query_object_series',{'metric_ref':metric,'source_id':'0021110000',**window,'statistics':['min','max','mean','count'],'resolution':'hour'})
    await call('beijing_weather','query_grid_weather',{'object_ref':grid,**window,'source_id':'0021990100'})
    await call('beijing_weather_aligned','align_grid_weather_with_metric',{'metric_ref':metric,**window,'measurement_source_id':'0021110000','weather_source_id':'0021990100'})
    await call('beijing_members','get_region_members',{'scope':grid,'limit':50})
    await call('beijing_resources','summarize_region_resources',{'scope':grid})
    await call('beijing_stations','list_region_objects',{'scope':grid,'object_type':'substation','limit':5})
    storage=await call('north_storage','list_power_resources',{'resource_type':'storage','scope':'华北','limit':5})
    for i,item in enumerate(storage['resources'][:2]):
     await call('storage_'+str(i),'get_power_resource',{'object_ref':item['object']['object_ref']})
    lines=await call('wutang','find_business_objects',{'object_type':'line','object_id':'120199010200000001'})
    line=await call('wutang_detail','get_business_object',{'object_ref':lines['objects'][0]['object_ref']})
    stations=[r['targets'][0]['object_ref'] for r in line['relations'] if r['relation'] in ['start_station','end_station'] and r['status']=='resolved']
    await call('wutang_connections','get_network_connectivity',{'station_refs':stations,'max_lines':100})
    for key,rid in [('plan_route','043099010003000765'),('path_route','043099010003000135')]:
     route=await call(key,'find_transfer_routes',{'route_type':'corridor','route_id':rid})
     if key=='plan_route':await call('plans','query_transfer_plans',{'route_ref':route['routes'][0]['route_ref'],'trading_date':'2024-08-05','plan_type':'day_ahead'})
     else:await call('paths','get_transfer_route_paths',{'route_ref':route['routes'][0]['route_ref'],'path_id':'043199010004072858'})
    w={'start_time':'2026-01-11T09:00:00+08:00','end_time':'2026-01-11T10:00:00+08:00','device_id':'170335010000157906'}
    await call('outage_records','query_distribution_events',{'event_type':'transformer_outage',**w,'time_selection':'overlap'})
    await call('outage_summary','summarize_distribution_outages',w)
    print('complete',len(out),flush=True)
asyncio.run(main())
