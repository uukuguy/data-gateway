"""Real MCP stdio acceptance with a deterministic synthetic bus; no intranet calls."""
import argparse
import asyncio
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace

SERVICE='dcloud.bigdata.measure.ConMeasureHis';METHOD='PwrgridConMeasure'
class SyntheticBus:
    def discover(self,timeout=None):return {SERVICE:{METHOD:'dcloud.bigdata.measure.MeasDataRequest'}}
    def invoke(self,service,method,request,timeout=None):
        from data_gateway.source_errors import SourceError
        output={}
        for obj in request['ids']:
            if obj['sgDevId']=='FAIL':raise SourceError('source_timeout','Synthetic failure, not a real service')
            rows=[]
            for stamp in range(request['startTime'],request['endTime']+1,60000):
                date=datetime.fromtimestamp(stamp/1000,timezone.utc);n=date.minute
                target=date.day==2
                values={'A':n+(3 if target else 0),'B':2*n+(4 if target else 0),'P':3*n+5+(10 if target else 0)}
                rows.append({'time':stamp,'value':values.get(obj['sgDevId'],0),'isNull':1})
            output[json.dumps(obj)]=rows
        return json.dumps({'code':200,'result':output}).encode()+b'\ndubbo>'

async def verify(config,state,python,installed):
    from mcp import ClientSession,StdioServerParameters
    from mcp.client.stdio import stdio_client
    from jsonschema import Draft202012Validator
    root=Path(__file__).resolve().parents[1]
    env={k:v for k,v in os.environ.items() if not k.startswith('DATA_GATEWAY_') and k!='PYTHONPATH'}
    env.update(DATA_GATEWAY_STATE_DIR=str(state),DATA_GATEWAY_AGGREGATE_AUTOSTART='0',DATA_GATEWAY_ENVIRONMENT='synthetic_validation')
    if not installed:env['PYTHONPATH']=os.pathsep.join(str(root/p) for p in ['src','providers/epri-service-bus/src','providers/grid-database/src'])
    args=(['-I'] if installed else [])+[str(Path(__file__).resolve()),'--child',str(config)]
    params=StdioServerParameters(command=python,args=args,env=env,cwd=str(state.parent))
    checks=[]
    async with stdio_client(params) as (reader,writer):
        async with ClientSession(reader,writer) as session:
            await session.initialize();definitions={t.name:t for t in (await session.list_tools()).tools}
            assert 'find_operation_data' not in definitions
            async def call(name,args):
                Draft202012Validator(definitions[name].inputSchema).validate(args)
                r=await session.call_tool(name,args);v=r.structuredContent
                assert not r.isError and v['status'] in {'ok','partial'},(name,v)
                Draft202012Validator(definitions[name].outputSchema).validate(v)
                checks.append({'tool':name,'status':v['status']});return v['data']
            await call('discover_measurement_services',{})
            prepared_queries=[]
            async def fetch(day,objects):
                req={'ids':[{'sgDevId':x} for x in objects],'measType':'P','dataSourceId':'synthetic',
                     'startTime':f'2026-01-0{day}T00:00:00+00:00','endTime':f'2026-01-0{day}T00:05:00+00:00',
                     'dataType':0,'interval':1,'timeSpace':1}
                q=await call('prepare_measurement_query',{'service':SERVICE,'method':METHOD,'request':req,'unit':'MW','unit_evidence':'synthetic fixture definition'})
                prepared_queries.append(q['query_ref'])
                dataset=None
                while True:
                    d=await call('fetch_measurements',{'query_ref':q['query_ref'],'max_chunks':1,'dataset_ref':dataset})
                    dataset=d['dataset_ref']
                    if d['next_offset'] is None:return dataset
            baseline=await fetch(1,['P','A','B']);target=await fetch(2,['P','A','B'])
            exploration=await call('plan_measurement_exploration',{'query_refs':prepared_queries,'max_requests':128})
            coverage=await call('read_measurement_exploration_coverage',{'plan_ref':exploration['plan_ref'],'dataset_refs':[baseline,target]})
            assert all(q['complete'] for q in coverage['queries'])
            overview=await call('overview_measurements',{'dataset_ref':target,'bucket_seconds':120})
            overview_rows=await call('read_measurement_result',{'result_ref':overview['result_ref']})
            assert sum(r['count'] for r in overview_rows['rows'])==15
            patterns=await call('profile_measurement_patterns',{'dataset_ref':target,'window_points':3,'max_candidates':32})
            pattern_rows=await call('read_measurement_result',{'result_ref':patterns['result_ref']})
            assert pattern_rows['rows']
            quality=await call('assess_measurement_quality',{'dataset_ref':target})
            qrows=await call('read_measurement_result',{'result_ref':quality['result_ref']})
            assert all(r['coverage']==1 for r in qrows['rows'])
            await call('align_measurements',{'dataset_refs':[target,target]})
            comparison=await call('compare_measurements',{'dataset_ref':target,'baseline_ref':baseline})
            chosen=await call('select_measurement_results',{'result_ref':comparison['result_ref'],'options':{'sort':'delta','descending':True,'top_k':1}})
            crows=await call('read_measurement_result',{'result_ref':chosen['result_ref']});assert crows['rows'][0]['object_id']=='P'
            decomposition=await call('decompose_measurement_change',{'dataset_ref':target,'baseline_ref':baseline,'options':{'parent':'P','children':['A','B'],'additive':True,'disjoint':True,'relationship_evidence':'Synthetic disjoint membership'}})
            rows=await call('read_measurement_result',{'result_ref':decomposition['result_ref']});assert rows['rows'][0]['residual']==3
            one=await fetch(2,['A']);history=await fetch(1,['A'])
            events=await call('detect_measurement_events',{'dataset_ref':one,'options':{'type':'threshold','threshold':5,'min_points':2}})
            window=await call('extract_measurement_windows',{'dataset_ref':one,'event_ref':events['result_ref']})
            matched=await call('find_similar_windows',{'dataset_ref':window['result_ref'],'candidate_ref':history,'options':{'window_points':3,'mode':'shape','top_k':1}})
            matches=await call('read_measurement_result',{'result_ref':matched['result_ref']});assert matches['rows'][0]['distance']<1e-12
            derived=await call('derive_measurements',{'dataset_refs':[one,one],'options':{
                'operation':'ratio','object_map':[{'object_id':'A','inputs':['A','A']}],
                'mapping_evidence':'same synthetic object and metric'}})
            dr=await call('read_measurement_result',{'result_ref':derived['result_ref']})
            assert all(r['value']==1 for r in dr['rows'])
            grouped=await call('aggregate_measurements',{'dataset_refs':[target],'options':{
                'group_map':{'A':'region','B':'region','P':'region'},'mapping_evidence':'fixture membership','bucket_seconds':86400}})
            gr=await call('read_measurement_result',{'result_ref':grouped['result_ref']})
            assert gr['rows'][0]['count']==15
            period=await call('compare_measurement_periods',{'dataset_ref':target,'baseline_ref':baseline,
                'options':{'baseline_offset_seconds':86400,'timezone':'Asia/Shanghai'}})
            pr=await call('read_measurement_result',{'result_ref':period['result_ref']})
            assert len(pr['rows'])==15 and all(r['valid'] for r in pr['rows'])
            aggregate_plan=await call('prepare_measurement_aggregation',{'dataset_refs':[baseline,target],
                'options':{'group_map':{'A':'region','B':'region','P':'region'},'mapping_evidence':'fixture membership','bucket_seconds':86400}})
            aggregate_job=await call('start_measurement_analysis',{'plan_ref':aggregate_plan['plan_ref']})
            aggregate_job=await call('advance_measurement_analysis',{'job_ref':aggregate_job['job_ref'],'max_steps':2})
            assert aggregate_job['state']=='succeeded'
            sr=await call('read_measurement_result',{'result_ref':aggregate_job['outputs']['aggregate']})
            assert sum(r['count'] for r in sr['rows'])==30
            for feature_options in [
                {'mode':'rolling','window_seconds':120},
                {'mode':'duration','operator':'gt','threshold':5,'sample_semantics':'left_hold'},
                {'mode':'integral','method':'left_hold'}]:
                feature=await call('calculate_measurement_features',{'dataset_refs':[target],'options':feature_options})
                feature_rows=await call('read_measurement_result',{'result_ref':feature['result_ref']})
                assert feature_rows['rows']
            ramp=await call('calculate_measurement_features',{'dataset_refs':[target],
                'options':{'mode':'ramp','rate_period_seconds':60}})
            ramp_rows=await call('read_measurement_result',{'result_ref':ramp['result_ref']})
            assert ramp_rows['metadata']['unit']=='MW/min'
            ramp_events=await call('detect_measurement_events',{'dataset_ref':ramp['result_ref'],
                'options':{'type':'threshold','threshold':1.5,'min_points':2}})
            assert ramp_events['row_count']==2
            ramp_rolling=await call('calculate_measurement_features',{'dataset_refs':[ramp['result_ref']],
                'options':{'mode':'rolling','window_seconds':120}})
            assert ramp_rolling['row_count']==15
            ramp_plan=await call('prepare_measurement_features',{'dataset_refs':[baseline,target],
                'options':{'mode':'ramp','rate_period_seconds':60},'max_total_rows':30})
            ramp_job=await call('start_measurement_analysis',{'plan_ref':ramp_plan['plan_ref']})
            ramp_job=await call('advance_measurement_analysis',{'job_ref':ramp_job['job_ref'],'max_steps':2})
            assert ramp_job['state']=='succeeded'
            ramp_summary=await call('read_measurement_result',{'result_ref':ramp_job['outputs']['summary']})
            assert all(row['valid_rates']==8 for row in ramp_summary['rows'])
            feature_plan=await call('prepare_measurement_features',{'dataset_refs':[baseline,target],
                'options':{'mode':'integral','method':'left_hold'},'max_total_rows':30})
            feature_job=await call('start_measurement_analysis',{'plan_ref':feature_plan['plan_ref']})
            feature_job=await call('advance_measurement_analysis',{'job_ref':feature_job['job_ref'],'max_steps':2})
            assert feature_job['state']=='succeeded' and feature_job['processed_rows']==30
            feature_summary=await call('read_measurement_result',{'result_ref':feature_job['outputs']['summary']})
            assert all(row['unknown_seconds']==0 for row in feature_summary['rows'])
            source_plan=await call('prepare_measurement_aggregation',{'query_refs':prepared_queries[:2],
                'options':{'group_map':{'A':'region','B':'region','P':'region'},'mapping_evidence':'fixture membership','bucket_seconds':86400},
                'max_source_requests':6,'max_total_rows':30})
            assert source_plan['source_chunks']==6
            source_job=await call('start_measurement_analysis',{'plan_ref':source_plan['plan_ref']})
            for _ in range(2):
                source_job=await call('advance_measurement_analysis',{'job_ref':source_job['job_ref'],'max_steps':4})
            assert source_job['state']=='succeeded' and source_job['processed_rows']==30
            assert source_job['source_access']['attempted_requests']==6
            source_result=await call('read_measurement_result',{'result_ref':source_job['outputs']['aggregate']})
            assert sum(row['count'] for row in source_result['rows'])==30
            plan=await call('prepare_measurement_analysis',{'steps':[{'id':'stats','operation':'summarize','inputs':[target]},
                {'id':'top','operation':'select','inputs':['$stats'],'options':{'sort':'mean','descending':True,'top_k':1}}]})
            job=await call('start_measurement_analysis',{'plan_ref':plan['plan_ref']})
            job=await call('advance_measurement_analysis',{'job_ref':job['job_ref']});assert job['state']=='queued'
            job=await call('advance_measurement_analysis',{'job_ref':job['job_ref']});assert job['state']=='succeeded'
            read=await call('get_measurement_analysis_job',{'job_ref':job['job_ref']});assert read['outputs']==job['outputs']
            cancel=await call('start_measurement_analysis',{'plan_ref':plan['plan_ref']})
            cancel=await call('cancel_measurement_analysis',{'job_ref':cancel['job_ref']});assert cancel['state']=='cancelled'
            return {'status':'passed','transport':'real MCP stdio','source':'synthetic bus transport; no real service contact',
                    'checks':checks,'bus_tools':len(set(definitions) & set(__import__('epri_service_bus.implementation',fromlist=['INVESTIGATION_NAMES']).INVESTIGATION_NAMES)),'source_queries_require_no_database':True,
                    'assertions':['complete coverage','parent contribution residual 3','historical shape match','checkpoint resume','cancel','source chunk acquisition and aggregation'],
                    'live_bus_verified':False}

def main():
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--child',type=Path)
    parser.add_argument('--output',type=Path);parser.add_argument('--runtime-python',type=str)
    args=parser.parse_args()
    if args.child:
        from data_gateway.instance_context import InstanceContext
        from data_gateway.server import create_server
        host=InstanceContext.from_file(args.child);host._measurement=SimpleNamespace(transport=SyntheticBus())
        create_server(host).run(transport='stdio');return
    if not args.output:parser.error('--output required')
    with tempfile.TemporaryDirectory(prefix='bus-investigation-') as folder:
        root=Path(folder);path=root/'gateway.json'
        groups=['epri_test_measurements','epri_service_discovery','epri_measurement_data','epri_measurement_statistics','epri_measurement_events','epri_measurement_similarity','epri_measurement_quality']
        path.write_text(json.dumps({'measurement':{'mode':'dubbo_diagnostic','host':'127.0.0.1','port':1},
            'data_environment':'synthetic','tool_selection':{'toolsets':{g:True for g in groups}},
            'limits':{'cache_path':None,'max_output_points':6,'max_scan_points':1000,'max_query_seconds':20}}))
        summary=asyncio.run(verify(path,root/'state',args.runtime_python or sys.executable,bool(args.runtime_python)))
    args.output.parent.mkdir(parents=True,exist_ok=True);args.output.write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'status':summary['status'],'calls':len(summary['checks'])}))
if __name__=='__main__':main()
