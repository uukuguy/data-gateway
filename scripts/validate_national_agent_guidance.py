"""Opt-in 66 MCP acceptance: agent-visible guidance to original Beijing query.

Run on 66. Raw records stay in its state volume; stdout is a sanitized summary.
This exercises the tool chain, not an LLM's autonomous tool selection.
"""
import asyncio,json,os,time
from pathlib import Path
from data_gateway.client import connect,LocalMCPClient
ROOT=Path(os.environ['DATA_GATEWAY_STATE_DIR'])/'validation/national-agent-guidance-20261109'

async def main():
 ROOT.mkdir(parents=True,exist_ok=True,mode=0o700)
 async with connect(None,'http://127.0.0.1:8000/mcp') as session:
  client=LocalMCPClient(session,ROOT/'trace.jsonl');listing=await client.request('tools/list');tools={t['name']:t for t in listing['tools']}
  while listing.get('nextCursor'):
   listing=await client.request('tools/list',{'cursor':listing['nextCursor']});tools.update({t['name']:t for t in listing['tools']})
  for field in ('object_ids','metric_id','data_source_id'):assert tools['prepare_national_measurement_query']['inputSchema']['properties'][field]['description']
  calls=[]
  async def call(name,args,error=False):
   returned=await client.request('tools/call',{'name':name,'arguments':args,'meta':{'task_id':'national-guidance-acceptance','run_id':'attempt-guidance-20261109','trace_id':'national-guidance-20261109'}})
   packet=returned['structuredContent'];calls.append(name);(ROOT/(str(len(calls))+'-'+name+'.json')).write_text(json.dumps(returned,ensure_ascii=False))
   assert (packet['status']=='error')==error,(name,packet.get('gaps'))
   return packet
  gateway=await call('discover_gateway',{});provider=next(p for p in gateway['data']['providers'] if p['id']=='epri-national-dispatch-bus')
  assert 'business_step_3' in provider['self_description']['runtime_rules']
  guidance=(await call('discover_national_bus',{}))['data']['agent_guidance'];assert guidance==provider['self_description']
  definitions=await call('discover_national_measurements',{});grid=definitions['data']['object_models']['电网']
  model=await call('query_national_model_records',{'domain':grid['domain'],'table':grid['table'],'columns':grid['columns'],'filters':{'NAME':'北京电网'},'page_size':10})
  assert model['data']['reported_count']==1
  obj=model['data']['codes'][0]['ID'] or model['data']['rows'][0]['ID']
  metric_page=await call('search_national_directory',{'kind':'metrics','table':grid['table'],'query':'发电有功','limit':20})
  rows=metric_page['data']['rows'];metrics=[r for r in rows if r['NAME_CHN']=='电网发电有功' or r.get('DESCR')=='发电有功'];assert len(metrics)==1
  metric=metrics[0]['MEAS_ID']
  start='2021-01-05T00:00:00+08:00';end='2021-01-05T01:00:00+08:00'
  binding=await call('discover_national_measurements',{'method':grid['method'],'object_ids':[obj],'metric_id':metric,'start_time':start,'end_time':end,'sample_minutes':1})
  assert binding['data']['binding_status']=='unique_observed',binding['data']['binding_status']
  assert binding['provenance']['next_action_scope']=='published';next_call=binding['provenance']['next_actions'][0]
  args=next_call['arguments'];assert args['start_time']==start and args['end_time']==end and args['sample_minutes']==1
  prepared=await call(next_call['tool'],args);job=prepared['data']['job_id'];action=prepared['provenance']['next_actions'][0]
  await call(action['tool'],action['arguments']);status=None
  for _ in range(120):
   status=await call('get_national_measurement_query',{'job_id':job})
   if status['data']['state'] in ('succeeded','failed','cancelled','budget_exhausted'):break
   await asyncio.sleep(.25)
  assert status['data']['state']=='succeeded' and status['data']['point_count']==60 and status['data']['expected_point_count']==60,status['data']
  read=await call('read_national_measurements',{'job_id':job,'limit':10});assert len(read['data']['points'])==10
  assert read['data']['points'][0]['source_metadata']['object_id']==obj
  old=await call('get_national_measurement_query',{'job_id':'c9a482ba74bf42e4b8460cbbc7565a62'})
  assert old['status']=='partial' and old['data']['state']=='succeeded' and old['data']['point_count']==0
  assert old['gaps'][0]['reason']=='empty_measurement_result'
  bad=await call('prepare_national_measurement_query',dict(args,data_source_id='national-sg'),error=True)
  assert bad['gaps'][0]['reason']=='data_source_is_provider_label'
  evidence=Path('/var/lib/data-gateway/national-bus/measurements/source-pages')/job/'0.json';page=json.loads(evidence.read_text());correlation=page['correlation'];assert correlation['request_id'] and correlation['job_id']==job
  diagnostic_rows=[json.loads(l) for l in (Path('/var/lib/data-gateway/diagnostics/calls.jsonl')).read_text().splitlines()]
  source_spans=[r for r in diagnostic_rows if r.get('job_id')==job and r.get('stage')=='source.read' and r.get('event')=='finished'];assert source_spans
  summary={'national_tools':len([n for n in tools if 'national' in n]),'provider_description_visible':True,'tool_parameter_origins_visible':True,'business_name_resolved_in_national_model':True,'metric_resolved_in_object_dictionary':True,'binding_from_source_evidence':True,'data_source_id':args['data_source_id'],'original_window_preserved':True,'sample_minutes':1,'point_count':60,'displayed_points':10,'old_empty_job_preserved':True,'old_empty_job_returns_gap':True,'provider_label_rejected':True,'background_source_span_linked':True,'job_id':job,'source_request_id':correlation['request_id'],'source_span_id':source_spans[0]['span_id'],'calls':len(calls),'llm_autonomous_acceptance':False}
  (ROOT/'summary.json').write_text(json.dumps(summary,indent=2));print(json.dumps(summary,indent=2))
asyncio.run(main())
