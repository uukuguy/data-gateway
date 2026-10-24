import asyncio,json,time,math
from pathlib import Path
from datetime import datetime
from data_gateway.client import connect,LocalMCPClient
OUT=Path('docs/validation/real-source-matrix-2026-10-23')
async def main():
 rows=[]; checks=[]
 async with connect(Path('config/gateway.epri.json'),'http://127.0.0.1:8000/mcp') as s:
  c=LocalMCPClient(s,OUT/'mcp-trace.jsonl')
  async def call(label,tool,args):
   t=time.monotonic();r=await c.request('tools/call',dict(name=tool,arguments=args));(OUT/(label+'.json')).write_text(json.dumps(r,ensure_ascii=False,indent=2)+'\n');return r['structuredContent'],round(time.monotonic()-t,3)
  windows=[('historical','2021-01-05','2021-01-06'),('summer2021','2021-07-01','2021-07-02'),('summer2025','2025-07-01','2025-07-02'),('summer2026','2026-07-01','2026-07-02')]
  for oid in ['0101110000','0101990000']:
   for mid in ['11012001','11022001','11032001']:
    for window,start,end in windows:
     a=dict(table='sg_con_pwrgrid_b',object_id=oid,measurement_obj_id='0101',measurement_id=mid,start_time=start+'T00:00:00+08:00',end_time=end+'T00:00:00+08:00',cache_mode='bypass')
     label=f'{oid}-{mid}-{window}';d,elapsed=await call(label,'query_source_statistics',a);r=d['data'][0]['result'] if d.get('data') else d
     row=dict(id=label,object=oid,indicator=mid,window=window,status=r['status'],count=(r.get('data') or {}).get('count',0),gaps=[g['reason'] for g in r.get('gaps',[])],source=d.get('provenance',{}).get('source_access'),seconds=elapsed);rows.append(row);print(json.dumps(row,ensure_ascii=False),flush=True)
  for oid in ['0101110000','0101990000']:
   for label,start,end in [('crossday','2021-01-05T23:00:00+08:00','2021-01-06T01:00:00+08:00'),('crossmonth','2021-01-31T23:00:00+08:00','2021-02-01T01:00:00+08:00')]:
    base=dict(table='sg_con_pwrgrid_b',object_id=oid,measurement_obj_id='0101',measurement_id='11012001',start_time=start,end_time=end)
    raw,_=await call(oid+'-'+label+'-raw','query_source_series',dict(base,step_minutes=1));points=(raw.get('data') or {}).get('points',[]);valid=[p for p in points if p['valid'] and p['value'] is not None]
    for res in ['period','hour','day','month']:
     d,_=await call(oid+'-'+label+'-'+res,'query_source_statistics',dict(base,resolution=res,cache_mode='bypass',statistics=['min','max','mean','count','above_days','above_count'],threshold=7500))
     r=d['data'][0]['result'] if d.get('data') else d
     checks.append(dict(id=oid+'-'+label+'-'+res,raw_valid=len(valid),status=r['status'],data=r.get('data'),calculation=r.get('calculation')))
  (OUT/'matrix.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n');(OUT/'comparison-inputs.json').write_text(json.dumps(checks,ensure_ascii=False,indent=2)+'\n')
asyncio.run(main())
