"""Provider-generated diagnostics and concrete corrections, separate from source text."""
from data_gateway.contracts import result,gap

def failure(tool_name,error,arguments=None,stage=None):
    arguments=arguments or {};scope=dict(getattr(error,'scope',{}));reason=getattr(error,'reason','invalid_arguments')
    phase=scope.get('stage',stage or ('prepare' if 'prepare' in tool_name else 'execute'))
    message=str(error)[:1500];recommendations=[]
    if scope.get('transport_phase')=='connect':
        recommendations=[{'change':'check_network_and_provider','instruction':'连接尚未建立、请求未发送。核对source_endpoint、网络路由/VPN和服务监听；恢复连接后再显式规划调用。修改对象、指标或缩小时间窗不能修复连接失败，不要轮流猜业务参数。'}];retry='after_connection_restored'
    elif reason=='exploration_plan_over_budget':
        recommendations=[{'change':'inspect_estimates','instruction':'比较estimated_source_requests/max_source_attempts和estimated_source_slot_reads/max_estimated_points。减少准确对象/时间窗；page_size在1..120内增大只能减少分页请求，不会减少分钟点数或保证少扫描，不要凭采样分辨率判断超限。'}];retry='after_scope_correction'
    elif reason in {'exploration_page_already_attempted','exploration_branch_mismatch','exploration_budget_exhausted','exploration_checkpoint_failed'}:
        recommendations=[{'change':'inspect_exploration_ledger','instruction':'读取read_production_measurement_coverage和available_result_refs；复用已存结果或最新累计分支。失败/未知不会返还额度，同页不原样重试；范围有变时显式准备更小查询和新计划。'}];retry='reuse_saved_result_or_new_scope'
    elif reason in {'source_timeout','query_timeout'}:
        recommendations=[{'change':'reduce_scope','instruction':'缩短时间窗口或减少对象/字段，按返回预算分片；不要原样重复同一请求。'},
                         {'change':'reuse_gateway_artifacts','instruction':'已有结果可绑定 artifact:<result_ref> 在网关执行聚合/关联/窗口，先核对输入规模。'}]
        retry='after_scope_reduction'
    elif reason in {'source_response_limit'}:
        recommendations=[{'change':'reduce_projection_or_page','instruction':'减少字段或单页行数；单字段过大时明确截取范围。已有制品无需重新取源。'}];retry='after_correction'
    elif 'CTE' in message or 'WITH' in message:
        recommendations=[{'change':'nested_select','instruction':'总线接口拒绝WITH；将CTE改为嵌套SELECT。'},
                         {'change':'gateway_execution','instruction':'或先保存有界源投影，再绑定其结果引用，在网关执行WITH查询。'}];retry='after_correction'
    elif reason=='source_business_error':
        recommendations=[{'change':'inspect_source_error','instruction':'核对source_code/source_message、准备计划的表字段和执行位置；源返回失败不代表无数据。'},
                         {'change':'narrow_or_use_artifact','instruction':'对聚合/关联/排序先缩小条件；已有有界制品可改在网关计算。缺少明确故障依据时不要轮流猜表名或参数。'}];retry='after_diagnosis'
    elif reason in {'source_connection_error','source_not_connected','internal_error'}:
        recommendations=[{'change':'check_connection_or_operator','instruction':'保留request_id并核对提供方连接与诊断记录；不要将连接或内部失败解释为空结果。'}];retry='operator_required'
    elif reason in {'source_protocol_error'}:
        recommendations=[{'change':'inspect_response_contract','instruction':'保留request_id，核对源响应形状、分页计数与字段类型；不要靠修改业务过滤条件掩盖协议错误。'}];retry='operator_required'
    else:
        recommendations=[{'change':'inspect_contract_and_scope','instruction':'按message修正参数/表字段/引用或预算；读取当前工具契约与目录后重新准备。'}];retry='after_correction'
    source_accessed=scope.get('source_accessed',False if phase in {'prepare','gateway_prepare','adapter_validation'} else None)
    diagnostics={'reason':reason,'message':message,'stage':phase,
                 'result_state':scope.get('result_state','not_produced' if source_accessed is False else 'unknown'),
                 'remote_cancellation_confirmed':False,'source_accessed':source_accessed,'source_outcome':scope.get('source_outcome','not_attempted' if source_accessed is False else 'unknown'),
                 'automatic_retry':False,'retry_policy':retry,'recommendations':recommendations,
                 **{k:v for k,v in scope.items() if k!='diagnostics'}}
    if arguments.get('query_ref'):diagnostics['query_ref']=arguments['query_ref']
    return result('error',gaps=[gap(reason,message,diagnostics=diagnostics)],
                  provenance={'execution_diagnostics':diagnostics,'automatic_fallback':False})
