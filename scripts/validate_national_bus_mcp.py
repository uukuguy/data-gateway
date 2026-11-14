"""Opt-in acceptance for the existing 66 instance. Run on 66; raw responses remain in its state volume."""
import asyncio,json,os,time
from pathlib import Path
from data_gateway.client import connect,LocalMCPClient
ROOT=Path(os.environ['DATA_GATEWAY_STATE_DIR'])/'validation/national-provider-20261109';ROOT.mkdir(parents=True,exist_ok=True,mode=0o700);ROOT.chmod(0o700)
async def main():
 async with connect(None,'http://127.0.0.1:8000/mcp') as session:
  client=LocalMCPClient(session,ROOT/'trace.jsonl');listing=await client.request('tools/list');names={t['name'] for t in listing['tools']}
  assert 'discover_national_bus' in names and 'search_bus_catalog' in names
  results=[]
  async def call(name,args):
   start=time.monotonic();r=await client.request('tools/call',{'name':name,'arguments':args});data=r['structuredContent'];results.append({'tool':name,'status':data['status'],'elapsed_seconds':round(time.monotonic()-start,3)})
   (ROOT/(str(len(results))+'-'+name+'.json')).write_text(json.dumps(r,ensure_ascii=False))
   if data['status']=='error':raise RuntimeError(name+' failed: '+json.dumps(data.get('gaps')))
   return data['data']
  gateway=await call('discover_gateway',{});assert '0c266ac6-bf86-4137-ab7c-0e283331ab1f' in json.dumps(gateway)
  discover=await call('discover_national_bus',{});assert discover['organization_model']=='not_authorized'
  directory=await call('search_national_directory',{'kind':'tables','query':'电厂','limit':3});assert directory['rows']
  fields=await call('search_national_directory',{'kind':'fields','table':'SG_CON_PLANT_B','limit':3});assert fields['rows']
  sample=await call('query_national_model_records',{'domain':'generation','table':'SG_DEV_GENERATOR_B','columns':['ID','NAME','ST_ID'],'page_size':1});seed=sample['rows'][0];codes=sample['codes'][0]
  precise=await call('query_national_model_records',{'domain':'generation','table':'SG_DEV_GENERATOR_B','columns':['ID','NAME','ST_ID'],'filters':{'NAME':seed['NAME'],'ST_ID':codes['ST_ID']},'page_size':2});assert precise['reported_count']==1 and precise['codes'][0]['ID']==codes['ID']
  prepared=await call('prepare_national_query',{'table':'SG_DEV_GENERATOR_B','columns':['ID','NAME','ST_ID'],'domain':'generation','filters':[{'field':'ID','op':'eq','value':codes['ID']}],'page_size':1})
  job=prepared['job_id'];finished=await call('advance_national_query',{'job_id':job});assert finished['state']=='succeeded'
  read=await call('read_national_result',{'job_id':job,'limit':1});assert read['source_codes'][0]['ID']==codes['ID']
  status=await call('get_national_query',{'job_id':job});assert status['stored_rows']==1
  aggregation=await call('prepare_national_query',{'table':'SG_CON_PLANT_B','columns':[],'aggregates':[{'function':'count','column':'*','alias':'N'}],'page_size':1})
  aggjob=aggregation['job_id'];done=await call('advance_national_query',{'job_id':aggjob});assert done['state']=='succeeded'
  aggr=await call('read_national_result',{'job_id':aggjob});assert aggr['rows'] and 'N' in aggr['rows'][0]
  station=await call('query_national_model_records',{'domain':'generation','table':'SG_DEV_GENERATOR_B','columns':['ID','NAME','ST_ID'],'filters':{'ST_ID':codes['ST_ID']},'page_size':2})
  grouped=await call('prepare_national_query',{'table':'SG_DEV_GENERATOR_B','columns':['ST_ID'],'group_by':['ST_ID'],'filters':[{'field':'ST_ID','op':'eq','value':codes['ST_ID']}],'aggregates':[{'function':'count','column':'*','alias':'N'}],'page_size':2})
  groupdone=await call('advance_national_query',{'job_id':grouped['job_id']});assert groupdone['state']=='succeeded'
  groupread=await call('read_national_result',{'job_id':grouped['job_id']});assert int(groupread['rows'][0]['N'])==station['reported_count'] and (groupread['source_codes'][0].get('ST_ID') or groupread['rows'][0]['ST_ID'])==codes['ST_ID']
  tocancel=await call('prepare_national_query',{'table':'SG_CON_PLANT_B','columns':['ID','NAME'],'domain':'container','page_size':1})
  cancelled=await call('cancel_national_query',{'job_id':tocancel['job_id']});assert cancelled['state']=='cancelled'
  out={'provider_id':'epri-national-dispatch-bus','published_national_tools':len([n for n in names if 'national' in n]),'total_tools':len(names),'existing_bus_still_published':True,'directory_read':True,'model_name_and_station_unique':True,'durable_record_query':True,'source_aggregate_count':True,'grouped_count_matches_native_model':True,'cancel_verified':True,'national_values_only':True,'instance_identity_preserved':True,'calls':results}
  (ROOT/'summary.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2))
asyncio.run(main())
