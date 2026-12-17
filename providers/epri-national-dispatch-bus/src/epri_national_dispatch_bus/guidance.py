"""Provider-owned instructions and schema-valid optional next operations."""
import json
from pathlib import Path

SELF_DESCRIPTION=json.loads(Path(__file__).with_name('self_description.json').read_text())

WORKFLOW=[v for k,v in sorted(SELF_DESCRIPTION['runtime_rules'].items()) if k.startswith('business_step_')]
OBJECT_MODELS=json.loads(SELF_DESCRIPTION['runtime_rules']['object_models'])

def actions(operation,arguments,data,available_tools=None):
    result=list(data.pop('next_actions',[]))
    def add(tool,args,purpose):result.append({'tool':tool,'arguments':args,'purpose':purpose})
    job=data.get('job_id')
    if operation=='discover_national_bus' and data.get('environment')=='offline_snapshot':
        if not arguments.get('business_goal') and not arguments.get('business_goals'):
            add('discover_national_measurements',{},'查看离线量测方法和适用对象类型，不确认对象或来源绑定')
    elif operation=='discover_national_bus' and not arguments.get('business_goal') and not arguments.get('business_goals'):add('discover_national_measurements',{},'查看原始量测方法及名称到取数的指导')
    if operation=='query_national_model_records':
        from .measurements import ROUTES
        if any(table==arguments['table'] for _,table in ROUTES.values()):
            add('search_national_directory',{'kind':'metrics','table':arguments['table'],'limit':20},'按已定位对象表查适用指标；对象编码使用codes[].ID')
    if arguments.get('wait_seconds') and operation in {'prepare_national_query', 'prepare_national_measurement_query'}:
        operation = ('advance_national_query' if operation == 'prepare_national_query'
                     else 'fetch_national_measurements')
    inline = arguments.get('inline_limit', 0)
    if job and operation=='prepare_national_measurement_query':
        shards=data.get('source_shards',0)
        if isinstance(shards,int) and 0<shards<=10:
            add('fetch_national_measurements',{'job_id':job,'max_calls':shards,'inline_limit':20},'同步取完短窗分片并内联首页样本')
        else:
            add('fetch_national_measurements',{'job_id':job,'background':True},'执行原时间范围，不改日期或采样')
    if job and operation=='prepare_national_query':add('advance_national_query',{'job_id':job,**({'background':True} if data.get('plan',{}).get('execution_policy',{}).get('recommended_execution')=='background' else {})},'按计划预算推进，长聚合使用后台任务')
    if job and operation in ('advance_national_query','get_national_query'):
        if data.get('background_running'):add('get_national_query',{'job_id':job,**({'wait_seconds':20,'inline_limit':inline} if inline else {})},'只查后台进度，不重复启动或取源')
        elif data.get('replan_required') and data.get('plan',{}).get('request'):
            request={**data['plan']['request'],'page_size':data['paging_profile']['recommended_page_size']}
            add('prepare_national_query',request,'按同一业务范围新建高吞吐源分页计划；原任务结果保留，不自动重复取源')
        elif data.get('state') in ('queued','paused'):add('advance_national_query',{'job_id':job,**({'background':True} if data.get('execution_policy',{}).get('recommended_execution')=='background' else {})},'按原任务游标继续，保持条件')
        if 'rows' in data:
            if data.get('next_cursor'):
                add('read_national_result',{'job_id':job,'cursor':data['next_cursor'],'limit':inline},'从内联结果末尾继续读取')
        elif data.get('stored_rows',0)>0:
            add('read_national_result',{'job_id':job,'limit':20},'读取已保存结果；未完成不作为总体')
    if job and operation in ('fetch_national_measurements','get_national_measurement_query'):
        if data.get('background_running') or data['state']=='running':add('get_national_measurement_query',{'job_id':job,'wait_seconds':15,'inline_limit':inline or 20},'查看当前任务，后台执行时不重复启动')
        elif data['state'] in ('queued','paused'):add('fetch_national_measurements',{'job_id':job,'background':True},'继续原任务和预算，不改时间范围或采样')
        if 'points' in data:
            if data.get('next_cursor'):
                add('read_national_measurements',{'job_id':job,'cursor':data['next_cursor'],'limit':inline},'从内联结果末尾继续读取')
        elif data.get('point_count',0)>0:
            add('read_national_measurements',{'job_id':job,'limit':10},'从已保存结果读取前10点，统计使用完整任务结果')
    if job and operation=='read_national_measurements' and data.get('next_cursor'):
        add('read_national_measurements',{'job_id':job,'cursor':data['next_cursor'],'limit':arguments.get('limit',100)},'使用本任务游标继续读取，不重新取源')
    from .delivery_guidance import delivery_actions
    result.extend(delivery_actions(operation,arguments,data))
    return result if available_tools is None else [item for item in result if item.get('tool') in available_tools]
