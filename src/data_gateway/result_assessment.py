"""Separate completed tool execution from source findings; preserve the data envelope."""
FINDINGS = {
 'section_members_not_resolved': ('scope','成员清单不属于本工具返回范围','本工具读取断面定义；声明成员数和描述不作为设备成员清单。'),
 'relation_not_provided': ('data_gap','关联字段未提供','记录中的关联字段为空或未提供有效引用。'),
 'relation_field_missing': ('data_gap','关联字段缺失','返回的来源记录不包含该关联字段。'),
 'relation_unresolved': ('data_quality','关联引用未匹配','已完成引用查找，未找到对应对象。'),
 'relation_ambiguous': ('data_quality','关联引用不唯一','已完成引用查找，匹配多个对象。'),
 'section_calculation_not_verified': ('scope','计算不属于本工具范围','本工具读取断面定义，不执行公式或核验输送能力。'),
 'model_scope_partial': ('scope','返回范围说明','本工具返回厂站关联线路连接，不提供完整区域电气模型。'),
 'path_members_missing': ('data_gap','路径成员记录缺失','已查询路径成员表，未找到成员记录。'),
 'path_member_name_missing': ('data_gap','路径成员名称缺失','来源记录未提供有效名称。'),
 'path_member_unresolved': ('data_quality','路径成员引用待核查','成员身份或方向字典未唯一解析。'),
 'line_terminal_count_not_two': ('data_quality','线路端点数量待核查','查询到的端点数量不为两个。'),
 'line_station_endpoint_mismatch': ('data_quality','线路厂站引用待核查','线路记录与端点记录的厂站引用不一致。'),
 'terminal_topology_missing_or_ambiguous': ('data_quality','端点拓扑引用待核查','端点拓扑记录缺失或不唯一。'),
 'terminal_connection_count_not_one': ('data_quality','端点连接数量待核查','端点未唯一对应连接节点。'),
 'connection_node_missing': ('data_gap','连接节点记录缺失','引用的连接节点不存在。'),
 'connection_node_ambiguous': ('data_quality','连接节点不唯一','引用匹配多个连接节点。'),
}
TOOLS={'get_section_definition','get_transfer_route_paths','get_network_connectivity'}

def assess(tool, response):
    if tool not in TOOLS:
        return
    gaps=response.get('gaps') or []
    findings=[];unclassified=[]
    for gap in gaps:
        reason=gap.get('reason')
        if reason in FINDINGS:
            kind,title,message=FINDINGS[reason]
            findings.append({'category':kind,'title':title,'message':message,'reason':reason,'source_detail':gap.get('message')})
        else:
            unclassified.append(reason)
    complete=response.get('status') in {'ok','partial'} and response.get('data') is not None and not unclassified
    response.setdefault('provenance',{})['result_assessment']={
        'execution_status':'succeeded' if complete else 'not_confirmed',
        'data_status':response.get('status'), 'findings':findings,
        'unclassified_reasons':unclassified,
        'source_cause_verified':False}
