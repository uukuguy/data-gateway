"""Opt-in live measurement acceptance. Run on 66; records remain in its state volume."""
import asyncio,json,os,time
from pathlib import Path
from data_gateway.client import connect,LocalMCPClient
ROOT=Path(os.environ['DATA_GATEWAY_STATE_DIR'])/'validation/national-measurement-20261109/mcp'
async def main():
 ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
 async with connect(None,'http://127.0.0.1:8000/mcp') as session:
  client=LocalMCPClient(session,ROOT/'trace.jsonl');listing=await client.request('tools/list');calls=[]
  async def call(name,args,error=False):
   r=await client.request('tools/call',{'name':name,'arguments':args});data=r['structuredContent'];calls.append(name)
   (ROOT/(str(len(calls))+'-'+name+'.json')).write_text(json.dumps(r,ensure_ascii=False))
   assert (data['status']=='error')==error,(name,data.get('gaps'))
   return data if error else data['data']
  await call('discover_national_measurements',{})
  model=await call('query_national_model_records',{'domain':'generation','table':'SG_DEV_GENERATOR_B','columns':['ID','NAME'],'page_size':1})
  generator=model['codes'][0]['ID'] or model['rows'][0]['ID']
  cases=[('grid','PwrgridConMeasure','0101110000','11012001','2021-01-05T00:00:00+08:00','2021-01-05T01:00:00+08:00',60),('generator','GeneratorDevMeasure',generator,'00002001','2021-01-05T00:00:00+08:00','2021-01-05T00:10:00+08:00',10),('cross_year','PwrgridConMeasure','0101110000','11012001','2020-12-31T23:59:00+08:00','2021-01-01T00:02:00+08:00',3)]
  summaries=[]
  for label,method,obj,metric,start,end,count in cases:
   args={'method':method,'object_ids':[obj],'metric_id':metric,'data_source_id':'0021110000','start_time':start,'end_time':end}
   prepared=await call('prepare_national_measurement_query',args);job=prepared['job_id'];began=time.monotonic()
   status=await call('fetch_national_measurements',{'job_id':job,'background':True,'max_calls':1})
   for _ in range(120):
    if status['state'] in ('succeeded','failed','cancelled','budget_exhausted'):break
    await asyncio.sleep(.25);status=await call('get_national_measurement_query',{'job_id':job})
   assert status['state']=='succeeded',status
   assert status['point_count']==count and status['business_quality']=='unknown' and status['unit'] is None
   points=await call('read_national_measurements',{'job_id':job,'limit':100})
   (ROOT/(label+'-status.json')).write_text(json.dumps(status,ensure_ascii=False))
   assert points['points'] and all(p['source_metadata']['source_flag']==1 for p in points['points'])
   assert all(str(p['value'])==str(p['source_metadata']['raw_value']) for p in points['points'])
   summaries.append({'case':label,'points':count,'raw_values_match':True,'elapsed_seconds':round(time.monotonic()-began,3),'state':status['state'],'unit':None,'business_quality':'unknown'})
  bad=dict(args,method='GeneratorDevMeasure',object_ids=[generator],metric_id='11012001')
  failure=await call('prepare_national_measurement_query',bad,error=True)
  assert 'metric_not_declared_for_object_type' in json.dumps(failure)
  pending=await call('prepare_national_measurement_query',args)
  cancelled=await call('cancel_national_measurement_query',{'job_id':pending['job_id']});assert cancelled['state']=='cancelled' and cancelled['source_calls']==0
  summary={'total_tools':len(listing['tools']),'national_tools':len([t for t in listing['tools'] if 'national' in t['name']]),'cases':summaries,'wrong_metric_rejected':True,'cancel_without_source_call':True,'calls':len(calls)}
  (ROOT/'summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))
asyncio.run(main())
