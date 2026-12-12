"""数据表发现与查询数据工具实现。"""
from ..shared import (ANNOTATIONS, Result, anyio, bind_implementations, current_context, tool_definition)
from ...toolset_runtime import as_result, response_value

@tool_definition(annotations=ANNOTATIONS)
async def discover_data_inventory() -> Result:
    """发现本工具集所用数据的表、量测映射和数据访问约束；不代表实际覆盖已验证。"""
    context = current_context()
    from ...contracts import result
    response = await anyio.to_thread.run_sync(context.gateway.discover_data_capabilities, limiter=context.limiter)
    data = dict(response['data'])
    if getattr(context.gateway, 'synthetic_context', None):
        data['synthetic_context'] = context.gateway.synthetic_context
    for key in ('toolsets', 'platform_tools', 'published_tools', 'unpublished_tools', 'configured_tools', 'tool_availability', 'agent_discovery', 'agent_contract', 'publication_basis'):
        data.pop(key, None)
    return await context.wrap_response('discover_data_inventory', {}, result('ok', data))

@tool_definition(annotations=ANNOTATIONS)
async def check_data_relation(left_table: str, left_field: str, right_table: str, right_field: str, sample_rows: int=50) -> Result:
    """结合两侧业务字段定义验证等值关联样本：最多100左侧行，统计NULL、0/1/多匹配键。防止错误连接与重复计数；只核对样本，不证明全表完整性、业务关系或历史有效性。"""
    context = current_context()
    return await context.execute('check_data_relation', left_table=left_table, left_field=left_field, right_table=right_table, right_field=right_field, sample_rows=sample_rows)

@tool_definition(annotations=ANNOTATIONS)
async def describe_data_table(table: str, include_column_details: bool=False, columns: list[str] | None=None) -> Result:
    """默认返回全列紧凑摘要 columns_digest，包含字段名、类型、主键、已知中文标签和关系引用。同模式引用相对 table_ref 解析。设置 include_column_details=true 可获取完整字段元数据、索引和约束，传 columns 可按列查看详情。"""
    context = current_context()
    response = await context.execute('describe_data_table', table=table)
    packet = response_value(response)
    if not isinstance(packet, dict) or not isinstance(packet.get('data'), dict):
        return response
    data = packet['data']
    if not isinstance(data.get('columns'), list):
        return response
    if include_column_details or columns is not None:
        if columns is not None:
            data = {**data, 'columns': [c for c in data['columns'] if c.get('name') in columns]}
        return as_result({**packet, 'data': data})
    digest = []
    for column in data['columns']:
        definitions = column.get('business_definitions') or []
        named = next((d for d in definitions if d.get('EFFECT_FLAG') == 'Y' and d.get('PROPERTY_NAME_CHN')), None)
        named = named or next((d for d in definitions if d.get('PROPERTY_NAME_CHN')), {})
        entry = {'name': column.get('name'), 'type': column.get('data_type') or '', 'pk': column.get('name') in (data.get('primary_key') or [])}
        if named.get('PROPERTY_NAME_CHN'):
            entry['label'] = named['PROPERTY_NAME_CHN']
        links = column.get('declared_links') or []
        if links and links[0].get('target_table') and links[0].get('target_key'):
            entry['ref'] = links[0]['target_table'] + '.' + links[0]['target_key']
        elif column.get('gateway_relations'):
            relation = next((r for r in column['gateway_relations'] if r.get('target_object_types') == ['grid']), None)
            targets = relation.get('target_tables') or [] if relation else []
            if targets:
                entry['ref'] = targets[0] + '.ID'
        # References within the same schema are relative to table_ref.
        schema, separator, _ = data.get('table_ref', table).rpartition('.')
        if separator and 'ref' in entry:
            entry['ref'] = entry['ref'].removeprefix(schema + '.')
        digest.append(entry)
    compact = {'table_ref': data.get('table_ref', table), 'columns_digest': digest}
    if packet['status'] != 'ok' or packet.get('gaps'):
        return as_result({**packet, 'data': compact})
    provenance = packet.get('provenance', {})
    keys = ('request_id', 'source_instance', 'metadata_snapshot')
    return as_result({**packet, 'data': compact, 'calculation': None,
                      'provenance': {key: provenance[key] for key in keys if key in provenance}})

@tool_definition(annotations=ANNOTATIONS)
async def describe_source_table(table: str) -> Result:
    """获取已连接物理表 schema.table 的原字段、类型和复合主键；保留源结构，不推断单位或时间粒度。只接受 readable 为 true 且 physical_registered 为 true 的表。仅声明、physical_registered 为 false 或 readable 为 false 的项没有可读物理表，不能用本工具，应改调用 describe_data_table。目录存在不表示已有业务记录。写错的表名不会被改写后执行。"""
    context = current_context()
    return await context.execute('describe_source_table', table=table)

@tool_definition(annotations=ANNOTATIONS)
async def execute_data_query(request: dict, expected_query_ref: str | None=None) -> Result:
    """执行与prepare_data_query同结构的自主只读查询，可绑定预检query_ref防请求/快照变化。返回语义上下文、来源、最多1000行/2MB以及截断标记。聚合单位/可加性由应用核实，连接可能放大记录；数据库算术可能舍入。不自动把探索结果认定为已核准业务事实。request仅接受table、columns、filters、joins、group_by、aggregates、join_key_check、limit、cache_policy、purpose，不支持order_by。按 join_review.composite_key_projections 选一项核查完整复合主键，保留关联和过滤条件，清空列、分组及聚合，重新预检。cache_policy=use默认使用预处理缓存，bypass强制直接查询数据库。精确对账设置purpose=exact_reconciliation将强制绕过缓存，仍不保证多次查询的跨请求事务快照。未知属性、不可读表和聚合投影冲突在查询执行前拒绝，gaps.scope给出字段路径、拒绝值及合法值来源；仅声明表按next_action查看结构，不能通过改年份或limit变为可读。扫描超过时间预算时 reason 为 query_timeout：scope.executed 为 true 表示语句已提交并在扫描中被取消，scope.fields 是可用索引列，scope.time_column 与 scope.time_slice 给出时间切分，scope.suggested_request 是换用这些键的一条请求。不要原样重试，也不要只提高时间预算。无筛选、无分组的全表 count、min、max，若行数来自导入核对且 min、max 能取索引起止，则由表聚合预处理缓存返回，data.aggregate_cache.data_scan 为 false。只有一个时间列范围时可按已预处理的自然月桶汇总。SQLite月中两端只扫时间索引；达梦月中边界回源查询。达梦预处理最长使用自构建起24小时，时间上界不变不能证明历史行没有变化，返回构建时间及源新鲜度未验证标识。"""
    context = current_context()
    return await context.execute('execute_data_query', request=request, expected_query_ref=expected_query_ref)

@tool_definition(annotations=ANNOTATIONS)
async def prepare_data_query(request: dict) -> Result:
    """自主查询预检，不执行数据查询。request={table,columns:['t.ID'],filters:[{field:'t.ID',op:'eq',value:'...'}],joins:[{table,alias:'r',left:'t.ID',right:'r.ID',kind:'left'|'inner'}],group_by:[],aggregates:[{op:'count'|'count_distinct'|'min'|'max'|'sum'|'avg',field:'t.ID'或count用'*',as:'n'}],limit:100}。基础别名t，最多2连接/30条件/40输出，limit最多1000。条件eq/ne/gt/gte/lt/lte/range，range左闭右开；聚合columns必须等于group_by。返回语义上下文、指纹、SQLite实际执行计划、execution_allowed及next_actions；大表扫描风险仅作信息提示，取数/编程策略由智能体自行决定；预检不保证耗时；输出上限不等于扫描上限，不接受任意SQL。计划里的 aggregate_cache.available 为 true 时，对应的 execute_data_query 走表聚合预处理，不扫全表。约定见 discover_data_inventory 的 autonomous_exploration.query_contract.table_aggregate_cache。request仅接受table、columns、filters、joins、group_by、aggregates、join_key_check、limit、cache_policy、purpose，不支持order_by。按 join_review.composite_key_projections 选一项核查完整复合主键，保留关联和过滤条件，清空列、分组及聚合，重新预检。cache_policy=use默认使用预处理缓存，bypass强制直接查询数据库。精确对账设置purpose=exact_reconciliation将强制绕过缓存，仍不保证多次查询的跨请求事务快照。未知属性、不可读表和聚合投影冲突在查询执行前拒绝，gaps.scope给出字段路径、拒绝值及合法值来源；仅声明表按next_action查看结构，不能通过改年份或limit变为可读。"""
    context = current_context()
    return await context.execute('prepare_data_query', request=request)

@tool_definition(annotations=ANNOTATIONS)
async def profile_data_table(table: str, columns: list[str], filters: dict | None=None, sample_rows: int=100) -> Result:
    """带字段业务定义的有界样本剖析：最多20字段/500行，空值数、样本不同值数及5个原值例子。filters沿用query_source_records；不做全局排序的物理前缀不是稳定、随机或代表性样本，不把结果外推全表；有筛选时仍可能扫描。"""
    context = current_context()
    return await context.execute('profile_data_table', table=table, columns=columns, filters=filters, sample_rows=sample_rows)

@tool_definition(annotations=ANNOTATIONS)
async def query_source_records(table: str, columns: list[str] | None=None, filters: dict | None=None, query: str='', order_by: list[str] | None=None, limit: int=20, offset: int=0) -> Result:
    """读取已发现数据库表的原始业务记录。columns、filters、order_by 的字段名取自该物理表 describe_source_table 或 describe_data_table 的 columns[].name；一次搜索不完整时不是全量名单。order_by 只接受这些原字段名并按升序排列，不接受前导“-”，也不表示倒序。filters值为标量/NULL或{op:eq|ne|gt|gte|lt|lte|range,value:标量或range的[start,end]}，全部参数绑定。精确小数保留字符串；query为字面子串。按主键稳定分页；无唯一键时明确限制。total默认不扫描整表，通过next_offset继续；不接受任意SQL。写错的表名、字段名或参数不会被改写后执行。未声明的顶层参数名在执行前拒绝，不丢弃后继续。"""
    context = current_context()
    arguments = dict(table=table, columns=columns, filters=filters, query=query,
                     order_by=order_by, limit=limit, offset=offset)
    response = await context.execute('query_source_records', **arguments)
    packet = response_value(response) or {}
    data = packet.get('data')
    if not isinstance(data, dict) or data.get('stable_ordering') is not True:
        return response
    next_offset = data.get('next_offset')
    if packet.get('status') not in {'ok', 'partial'} or type(next_offset) is not int or next_offset <= offset:
        return response
    continuation = {**arguments, 'offset': next_offset}
    if not query:
        continuation.pop('query')
    return as_result({**packet, 'data': {**data, 'next_page': {
        'tool': 'query_source_records', 'arguments': continuation}}})

@tool_definition(annotations=ANNOTATIONS)
async def search_data_catalog(query: str='', limit: int=20, offset: int=0, readable_only: bool=False) -> Result:
    """按表/字段中文业务名、说明或物理标识搜索目录；返回可读表及仅有元数据声明的表。readable_only=true仅找已连接记录；declared_only表示尚未导入/连接，不能当有数。按next_offset继续分页，next_actions指向详细字段和后续调用。"""
    context = current_context()
    return await context.execute('search_data_catalog', query=query, limit=limit, offset=offset, readable_only=readable_only)

def load(gateway, contract):
    return bind_implementations(gateway, [discover_data_inventory, check_data_relation, describe_data_table, describe_source_table, execute_data_query, prepare_data_query, profile_data_table, query_source_records, search_data_catalog], contract)
