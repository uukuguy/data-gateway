"""Deterministic result navigation; gateway resolves and validates published names."""
def attach(name,arguments,response):
    data=response.get('data');actions=[]
    def add(tool,args,purpose):actions.append({'tool':tool,'arguments':args,'purpose':purpose})
    if response.get('status') in {'ok','partial'} and isinstance(data,dict):
        from .exploration_guidance import navigate
        exploration_actions,guide=navigate(name,arguments,data)
        actions.extend(exploration_actions)
        if guide:response.setdefault('provenance',{})['exploration_guidance']=guide
        if name in {'plan_production_measurement_exploration','read_production_measurement_coverage'}:
            if name=='plan_production_measurement_exploration':add('read_production_measurement_coverage',{'plan_ref':data['plan_ref']},'读取无源访问的预算与覆盖账本')
            if data.get('attempts_remaining',1)>0:
                for query in data.get('queries',[])[:3]:
                    status=query.get('status','not_requested_in_plan')
                    if status in {'not_requested_in_plan','partial'} and query.get('mapping_current',True) and not query.get('blocked_by_recorded_connection_failure',False):
                        args={'query_ref':query['query_ref'],'exploration_ref':data['plan_ref'],'page_size':data['budget']['page_size']}
                        if query.get('dataset_ref'):args['dataset_ref']=query['dataset_ref']
                        add('fetch_production_measurements',args,'在计划共享额度内显式取得下一生产切片')
        if name=='discover_production_measurement_keys':
            for key in data.get('keys',[])[:3]:add('prepare_production_measurement_query',{**key['prepare_arguments'],'key_ref':data['result_ref']},'核对单位及范围后准备准确源组合；键存在不证明有效值覆盖')
        if name=='prepare_production_measurement_query':
            if data.get('query_refs'):add('plan_production_measurement_exploration',{'query_refs':data['query_refs']},'先核对长时段各片预算与覆盖，单次七天不是报告跨度上限')
            elif data.get('query_ref'):add('fetch_production_measurements',{'query_ref':data['query_ref']},'读取已准备生产切片')
        if name in {'prepare_bus_query','prepare_bus_readonly_sql'}:add('execute_bus_query' if name=='prepare_bus_query' else 'execute_bus_readonly_sql',{'query_ref':data['query_ref']},'核对计划及预算后执行')
        if name=='fetch_production_measurements' and data.get('exploration_ref'):add('read_production_measurement_coverage',{'plan_ref':data['exploration_ref']},'核对关联尝试预算和覆盖，失败或未知不重试同页')
        if name=='fetch_production_measurements' and data.get('next_page') is not None and data.get('attempts_remaining',1)>0:
            add(name,{**arguments,'dataset_ref':data['dataset_ref']},'续取同一累计分支，保持page_size')
        elif name in {'execute_bus_query','execute_bus_readonly_sql','query_bus_model_records'} and data.get('next_page') is not None:
            add(name,{**arguments,'page_index':data['next_page']},'保持范围及page_size读取下一源页')
        elif name.startswith('search_bus_') or name=='find_bus_organizations':
            if data.get('next_offset') is not None:add(name,{**arguments,'offset':data['next_offset']},'保持目录条件翻页')
        if name=='read_measurement_result' and data.get('next_offset') is not None:add(name,{**arguments,'offset':data['next_offset']},'读取保存结果下一页，不重新取源')
        elif data.get('result_ref') or data.get('dataset_ref'):
            add('read_measurement_result',{'result_ref':data.get('result_ref') or data['dataset_ref'],'limit':20},'按需检查结果和质量，后续计算直接传引用')
        if data.get('plan_ref') and name in {'prepare_measurement_analysis','prepare_measurement_aggregation','prepare_measurement_features'}:
            add('start_measurement_analysis',{'plan_ref':data['plan_ref']},'创建显式推进任务')
        if data.get('job_ref'):
            if data.get('state') in {'queued','interrupted'}:add('advance_measurement_analysis',{'job_ref':data['job_ref'],'max_steps':1},'按剩余预算推进一个检查点步骤')
            if data.get('state')=='running':add('get_measurement_analysis_job',{'job_ref':data['job_ref']},'读取正在执行的任务状态')
            for ref in list((data.get('outputs') or {}).values())[:4]:add('read_measurement_result',{'result_ref':ref,'limit':20},'检查已提交输出，不重新执行步骤')
    response.setdefault('provenance',{}).update(next_actions=actions,next_action_scope='provider')
    return response
