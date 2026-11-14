"""Isolated, real-MCP season-report workflow acceptance over synthetic source data.

This deterministic client verifies protocol/composition, not autonomous reasoning,
Capstone integration, real business coverage, or source performance.
"""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime,timedelta
import json
import math
import os
from pathlib import Path
import sys
import time

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(Path(__file__).resolve().parent))


async def verify(output,runtime_python=None):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    from progressive_mcp_client import ProgressiveClient
    from fixtures.season_report_bus import build,configuration,block_network
    output=output.resolve();output.mkdir(parents=True,exist_ok=True)
    state=output/'state'
    if state.exists():raise ValueError('Use a new output directory; do not overwrite prior evidence')
    work=output/'fixture';build(work)
    config=work/'gateway.json';config.write_text(json.dumps(configuration(work),ensure_ascii=False,indent=2)+'\n')
    env={k:v for k,v in os.environ.items() if not k.startswith('DATA_GATEWAY_') and k!='PYTHONPATH'}
    env.update(DATA_GATEWAY_STATE_DIR=str(state),DATA_GATEWAY_AGGREGATE_AUTOSTART='0',DATA_GATEWAY_ENVIRONMENT='synthetic_validation',
        PYTHONPATH=os.pathsep.join(str(ROOT/p) for p in ['src','providers/epri-service-bus/src','providers/grid-database/src']))
    if runtime_python:env.pop('PYTHONPATH',None)
    calls=[];methods=[];revisions=[]
    class Counted(ClientSession):
        async def send_request(self,request,*args,**kwargs):
            methods.append(request.root.method)
            return await super().send_request(request,*args,**kwargs)
    @asynccontextmanager
    async def connect():
        params=StdioServerParameters(command=runtime_python or sys.executable,args=(['-I'] if runtime_python else [])+[str(Path(__file__).resolve()),'--child',str(config)],env=env,cwd=str(work))
        async with stdio_client(params) as (r,w):
            async with Counted(r,w) as session:
                init=await session.initialize();client=ProgressiveClient(session,init);revisions.append(client.revision)
                entries={};cursor=None
                while True:
                    listing=await client.catalog(view='tools',limit=50,**({'cursor':cursor} if cursor else {}))
                    for item in listing['items']:
                        if item['provider_id'] in ('epri-service-bus',None):entries[item['id']]=item
                    cursor=listing['next_cursor']
                    if not cursor:break
                async def call(name,args,expect_error=False):
                    assert name in entries,(name,list(entries))
                    entry=entries[name];began=time.monotonic()
                    result=await client.call(entry,args);body=result.structuredContent
                    if not isinstance(body,dict):raise AssertionError((name,'missing structured result'))
                    status=body.get('status')
                    if expect_error:assert result.isError or status in {'error','unavailable'},(name,body)
                    else:assert not result.isError and status in {'ok','partial'},(name,body)
                    data=body.get('data') or {};provenance=body.get('provenance') or {}
                    record={'tool':entry['name'],'tool_id':entry['id'],'tool_contract_revision':entry['tool_contract_revision'],
                        'request_id':provenance.get('request_id'),'arguments':args,'status':status,'is_error':result.isError,
                        'state':data.get('state'),'refs':{k:data[k] for k in ('query_ref','query_refs','dataset_ref','result_ref','plan_ref','job_ref','outputs') if data.get(k) is not None},
                        'elapsed_ms':round((time.monotonic()-began)*1000,2)}
                    calls.append(record)
                    with (output/'calls.jsonl').open('a') as f:f.write(json.dumps(record,ensure_ascii=False)+'\n')
                    return data,body
                yield call
    task={'object_hint':'验收电网','metric_hint':'合成负荷','start_time':'2020-06-01T00:00:00+08:00','end_time':'2020-09-01T00:00:00+08:00'}
    checkpoints={}
    # Only the transport fixture knows IDs/tables/formula. Client values come from MCP.
    with block_network():
        async with connect() as call:
            models,_=await call('discover_bus_models',{});source=next(iter(models['sources']))
            assert models['sources'][source]['data_environment']=='test'
            objects,_=await call('search_bus_catalog',{'source':source,'query':task['object_hint'],'limit':5})
            assert objects['total']==1;obj=objects['objects'][0];oid=obj['object_id'];base=obj['table']
            metrics,_=await call('search_bus_directory',{'source':source,'kind':'metrics','query':task['metric_hint'],'table':base,'limit':5})
            metric=metrics['objects'][0]['attributes']['MEAS_ID']
            model,_=await call('query_bus_model_records',{'source':source,'table':base,'filters':[{'field':'ID','op':'eq','value':oid}]})
            discovered,_=await call('discover_production_measurements',{})
            route_id,route=next((k,v) for k,v in discovered['routes'].items() if v['source_id']==source and metric in v.get('metric_units',{}))
            unit=route['metric_units'][metric]
            found,_=await call('discover_production_measurement_keys',{'route_id':route_id,'object_id':oid,'metric_id':metric,'start_time':task['start_time'],'end_time':'2020-06-01T01:00:00+08:00'})
            assert found['keys'] and found['value_coverage_verified'] is False
            data_source=found['keys'][0]['data_source_id']
            identity={'route_id':route_id,'object_id':oid,'metric_id':metric,'data_source_id':data_source,'key_ref':found['result_ref']}
            prepared,_=await call('prepare_production_measurement_query',{**identity,'start_time':task['start_time'],'end_time':task['end_time'],'split_long_range':True})
            queries=prepared['query_refs'];assert len(queries)==14 and prepared['estimated_points']==132480
            exploration,_=await call('plan_production_measurement_exploration',{'query_refs':queries,'budget':{'page_size':120,'max_source_attempts':27,'max_estimated_points':150000}})
            assert exploration['estimated_source_requests']==27
            prefix=None
            while True:
                args={'query_ref':queries[0],'exploration_ref':exploration['plan_ref'],'page_size':120}
                if prefix:args['dataset_ref']=prefix
                page,_=await call('fetch_production_measurements',args);prefix=page['dataset_ref']
                if page['next_page'] is None:break
            quality,_=await call('assess_measurement_quality',{'dataset_ref':prefix})
            quality_rows,_=await call('read_measurement_result',{'result_ref':quality['result_ref'],'limit':5})
            assert quality_rows['rows'][0]['coverage']==1
            coverage,_=await call('read_production_measurement_coverage',{'plan_ref':exploration['plan_ref']})
            assert coverage['queries'][0]['status']=='completed'
            assert all(q['status']=='not_requested_in_plan' for q in coverage['queries'][1:])
            options={'group_map':{oid:'selected_grid'},'mapping_evidence':'Same discovered synthetic grid identity; no member summation','bucket_seconds':86400,'bucket_origin':task['start_time']}
            _,refused=await call('prepare_measurement_aggregation',{'query_refs':queries,'options':options,'max_source_requests':14},expect_error=True)
            assert refused.get('gaps')
            plan,_=await call('prepare_measurement_aggregation',{'query_refs':queries,'options':options,'max_source_requests':92,'max_total_rows':150000})
            assert plan['source_chunks']==92
            job,_=await call('start_measurement_analysis',{'plan_ref':plan['plan_ref']})
            job,_=await call('advance_measurement_analysis',{'job_ref':job['job_ref'],'max_steps':4})
            observed,_=await call('get_measurement_analysis_job',{'job_ref':job['job_ref']})
            assert observed['next_step']==job['next_step']==4
            checkpoints.update(job_ref=job['job_ref'],next_step=4,source=source,object_id=oid,metric_id=metric,data_source_id=data_source,
                route_id=route_id,route=route,unit=unit,query_refs=queries,exploration_ref=exploration['plan_ref'])
            (output/'client-checkpoint.json').write_text(json.dumps(checkpoints,ensure_ascii=False,indent=2)+'\n')
        # New process, new MCP session, same isolated state. No direct store access.
        async with connect() as call:
            job,_=await call('get_measurement_analysis_job',{'job_ref':checkpoints['job_ref']});assert job['next_step']==4
            async def finish(job):
                for _ in range(128):
                    if job['state']=='succeeded':return job
                    assert job['state'] not in {'failed','cancelled'},job.get('error')
                    job,_=await call('advance_measurement_analysis',{'job_ref':job['job_ref'],'max_steps':4})
                raise AssertionError('Checkpoint step ceiling reached')
            job=await finish(job);assert job['processed_rows']==132480
            daily,_=await call('read_measurement_result',{'result_ref':job['outputs']['aggregate'],'limit':100})
            assert len(daily['rows'])==92 and all(row['count']==1440 for row in daily['rows'])
            count=sum(row['count'] for row in daily['rows']);total=sum(row['sum'] for row in daily['rows'])
            # Independent closed-form expectation, not fixture/provider calculation.
            expected_mean=100+1439/120
            assert math.isclose(total/count,expected_mean,rel_tol=1e-12)
            assert all(math.isclose(row['max'],100+1439/60) and row['max_time'].endswith('15:59:00+00:00') for row in daily['rows'])
            datasets=[page['dataset_ref'] for page in job['source_pages']];assert len(datasets)==92
            feature_summaries={};feature_refs={}
            for feature in [{'mode':'duration','operator':'gt','threshold':0.0,'sample_semantics':'left_hold'}, {'mode':'integral','method':'left_hold'}]:
                plan,_=await call('prepare_measurement_features',{'dataset_refs':datasets,'options':feature,'max_total_rows':150000})
                taskjob,_=await call('start_measurement_analysis',{'plan_ref':plan['plan_ref']});taskjob=await finish(taskjob)
                summary,_=await call('read_measurement_result',{'result_ref':taskjob['outputs']['summary'],'limit':5})
                assert summary['metadata']['data_environment']=='test'
                feature_summaries[feature['mode']]=summary['rows'][0];feature_refs[feature['mode']]=taskjob['outputs']['summary']
            assert feature_summaries['duration']['longest_run_seconds']==92*86400
            assert feature_summaries['duration']['unknown_seconds']==0
            assert math.isclose(feature_summaries['integral']['integral'],expected_mean*92*24,rel_tol=1e-10)
            # A generic source records path, then explicit conversion, independently of route fetch.
            fields,_=await call('search_bus_directory',{'source':source,'kind':'fields','table':route['table'],'limit':100})
            columns=[item['attributes']['PROPERTY_NAME_ENG'] for item in fields['objects']]
            start=task['start_time'];end='2020-06-01T01:00:00+08:00'
            conditions=[{'column':'m.'+f,'op':'eq','value':v} for f,v in [('ID',oid),('MEAS_TYPE',metric),('DATASOURCE_ID',data_source)]]
            conditions += [{'column':'m.CREATE_TIME','op':'gte','value':start},{'column':'m.CREATE_TIME','op':'lt','value':end}]
            query,_=await call('prepare_bus_query',{'source':source,'tables':{'m':route['table']},'query':{'from':'m','select':['m.'+c for c in columns],'where':conditions,'order_by':[{'column':'m.CREATE_TIME'}]},'max_rows':100})
            records,_=await call('execute_bus_query',{'query_ref':query['query_ref'],'page_size':100})
            def returned_field(source_field):
                matches=[column for column in records['columns'] if column.casefold()==source_field.casefold()]
                assert len(matches)==1,(source_field,records['columns'])
                return matches[0]
            mapping={'source':source,'object_field':returned_field('ID'),'metric_field':returned_field('MEAS_TYPE'),'data_source_field':returned_field('DATASOURCE_ID'),'time_field':returned_field('CREATE_TIME'),
                'value_fields':{returned_field(field):index*route['step_seconds'] for index,field in enumerate(route['slots'])},'timezone':route['timezone'],
                'object_ids':[oid],'metric_id':metric,'data_source_id':data_source,'unit':unit['unit'],'unit_basis':unit['unit_basis'],
                'unit_evidence':unit['unit_evidence'],'mapping_evidence':route['semantics_evidence'],'step_seconds':route['step_seconds'],'start_time':start,'end_time':end}
            converted,_=await call('convert_bus_records_to_measurements',{'result_refs':[records['result_ref']],'mapping':mapping})
            assert converted['row_count']==60 and converted['metadata']['complete'] is True
            stats,_=await call('summarize_measurements',{'dataset_ref':converted['dataset_ref']})
            stats_rows,_=await call('read_measurement_result',{'result_ref':stats['result_ref'],'limit':5})
            assert math.isclose(stats_rows['rows'][0]['mean'],100+59/120)
            failed_objects,_=await call('search_bus_catalog',{'source':source,'query':'失败对象','limit':5})
            failure,_=await call('prepare_production_measurement_query',{**{k:v for k,v in identity.items() if k!='key_ref'},'object_id':failed_objects['objects'][0]['object_id'],'start_time':start,'end_time':end})
            failure_plan,_=await call('plan_production_measurement_exploration',{'query_refs':[failure['query_ref']],'budget':{'page_size':24,'max_source_attempts':1,'max_estimated_points':1000}})
            args={'query_ref':failure['query_ref'],'exploration_ref':failure_plan['plan_ref'],'page_size':24}
            await call('fetch_production_measurements',args,expect_error=True)
            _,repeated=await call('fetch_production_measurements',args,expect_error=True)
            assert any(g['reason']=='exploration_page_already_attempted' for g in repeated.get('gaps',[])),repeated
            failed_coverage,_=await call('read_production_measurement_coverage',{'plan_ref':failure_plan['plan_ref']})
            assert failed_coverage['queries'][0]['status']=='failed'
    assert methods.count('tools/list')==0
    assert all(call['request_id'] for call in calls)
    source_calls=[json.loads(line) for line in (work/'source-requests.jsonl').read_text().splitlines()]
    assert sum(c['failed'] for c in source_calls)==1
    summary={'status':'passed','validation_kind':'deterministic_real_mcp_over_synthetic_transport','synthetic':True,
        'real_business_data_used':False,'external_network_allowed':False,'autonomous_model_validated':False,'capstone_adapter_validated':False,
        'installed_runtime_verified':bool(runtime_python),'mcp_calls':len(calls),'tools_list_calls':methods.count('tools/list'),'mcp_sessions':len(revisions),'contract_revisions':revisions,
        'range_days':92,'query_references':len(queries),'source_aggregation_chunks':92,'samples':count,
        'sample_mean':total/count,'daily_max':daily['rows'][0]['max'],'duration_seconds':feature_summaries['duration']['longest_run_seconds'],
        'integral_mwh':feature_summaries['integral']['integral'],'conversion_samples':converted['row_count'],
        'checkpoint_resume_verified':True,'coverage_not_requested_preserved':True,'failure_no_source_retry_verified':True,
        'source_requests_including_fixture_metadata':len(source_calls),
        'evidence_refs':{'aggregate':job['outputs']['aggregate'],**feature_refs,'conversion':converted['dataset_ref'],'converted_statistics':stats['result_ref'],'failure_coverage':failure_plan['plan_ref']},
        'limits':['No real business coverage or source performance claim','No autonomous model or Capstone adapter execution','Other report chapters remain unvalidated']}
    (output/'report.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    (output/'report.md').write_text('# 合成迎峰度夏流程验收报告\n\n本报告仅含虚构夹具结果，不是真实电网分析。\n\n'
        f"- 范围：{task['start_time']}至{task['end_time']}，92天、单个合成电网负荷。\n"
        f"- 样本：{count}；均值{total/count:.9f} MW；每日最大值{summary['daily_max']:.9f} MW。\n"
        f"- 明确left_hold假设下，大于0的最长已观测持续时长{summary['duration_seconds']}秒；积分{summary['integral_mwh']:.6f} MWh。\n"
        '- 来源：合成传输夹具，源环境test；未接触真实业务。峰时、单位、覆盖及输入引用可从保存结果回查。\n'
        '- 电源、备用、气象、通道、预测、跨年和保供政策未在本夹具验收，不据此判断真实源不存在。\n\n'
        '## 证据引用\n\n'+''.join(f'- {key}: `{value}`\n' for key,value in summary['evidence_refs'].items())+
        '\n调用版本、request_id、参数、引用和耗时见calls.jsonl。临时夹具及状态保存在本目录。\n')
    return summary


def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output',type=Path);parser.add_argument('--child',type=Path);parser.add_argument('--runtime-python');args=parser.parse_args()
    if args.child:
        from fixtures.season_report_bus import child
        child(args.child);return
    if not args.output:parser.error('--output is required')
    report=asyncio.run(verify(args.output,args.runtime_python));print(json.dumps({k:report[k] for k in ('status','mcp_calls','range_days','samples','tools_list_calls','synthetic')}))
if __name__=='__main__':main()
