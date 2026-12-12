"""Machine-readable routes for agents; discovery does not assert source completeness."""


def guidance(backend, published_tools=(), aggregate_cache=False):
    inventory_status='available' if backend.driver.name=='sqlite' else 'not_scanned'
    tables=backend._catalog() if backend.driver.name=='sqlite' else []
    categories={}
    for t in tables:
        item=categories.setdefault(t.category,{'tables':0,'readable_tables':0,'catalog_row_estimate_total':0})
        item['tables']+=1;item['readable_tables']+=int(t.available)
        item['catalog_row_estimate_total']+=t.row_count or 0
    native=backend.driver.name=='sqlite' and 'execute_readonly_sql' in published_tools
    return {
        'inventory':{'status':inventory_status,'catalog_tool':'search_data_catalog',
            'registered_tables':len(tables) if inventory_status=='available' else None,
            'readable_tables':sum(t.available for t in tables) if inventory_status=='available' else None,
            'catalog_empty_tables':sum(t.row_count==0 for t in tables) if inventory_status=='available' else None,'categories':categories,
            'count_basis':'Catalog/import metadata; no full-table counts performed',
            'declarations_outside_registered_tables':'search_data_catalog also exposes exact source metadata declarations as declared_only'},
        'sql_execution':{'current_mode':'published_tools_compose_queries' if not native else 'published_tools_plus_advanced_exploration',
            'primary_path':'Compose published MCP tools. The gateway writes and optimizes those queries.',
            'advanced_exploration':'prepare_readonly_sql and execute_readonly_sql' if native else None,
            'sql_text_supported':native,'dialect':'sqlite' if native else None,
            'prepare_tool':'prepare_readonly_sql' if native else None,'sql_text_tool':'execute_readonly_sql' if native else None,
            'programmatic_mcp_clients_supported':True,'direct_database_connection_provided':False,'llm_required':False,
            'table_binding_contract':{'sql_local_name':'discovered schema.table'},
            'example':{'sql':'WITH selected AS (SELECT * FROM g WHERE ID=:id) SELECT * FROM selected',
                'tables':{'g':'<discovered table_ref>'},'parameters':{'id':'<observed object id>'},'max_rows':20},
            'example_placeholders_require_discovery':True,
            'parameters':'Named object for :name or positional list for ?; values are bound, not interpolated',
            'result_format':'columns and array rows, including duplicate column names',
            'supported_shapes':['SELECT','WITH/CTE','subqueries','window functions','UNION','native joins'] if native else [],
            'agent_responsibility':'Use published tools for business access. Write SQL only in the advanced exploration entry when no published tool expresses the request. Do not reimplement tool queries or take over their performance.',
            'backend_scope':'SQLite native adapter implemented; Dameng native SQL adapter is not yet implemented',
            'note':'Source files remain read-only; each advanced-exploration request can only read its explicitly bound sources'},
        'routes':[
            {'goal':'Known business objects and operational curves',
             'steps':['discover_object_catalog','find_business_objects','get_business_object','list_object_metrics',
                      'get_metric_availability','discover_metric_sources','query_object_series'],
             'selection_rules':['Keep exact object_ref and metric_ref; names are search candidates',
                'Use actual returned historical times with timezone-aware [start,end); do not assume today has records',
                'Choose an explicit source_id; do not silently merge providers']},
            {'goal':'Tables or fields outside preset business adapters',
             'steps':['search_data_catalog','describe_data_table','profile_data_table','check_data_relation',
                      'prepare_data_query','execute_data_query'],
             'selection_rules':['Search literal Chinese table/field names or source identifiers; readable_only=true selects connected records',
                'declared_only means schema evidence exists but records are absent; request import/connection, not arbitrary queries',
                'Read exact unit notes, dictionary bindings, identity ambiguity and registered relation evidence',
                'Check sample key multiplicity before joining; samples do not prove full referential integrity',
                'Prefer the published tool for this table. Inspect indexes only when using the advanced exploration entry',
                'For whole-table or time-range count/min/max, read table_aggregate_cache and use that request shape',
                'Pass expected_query_ref from preflight; retain truncation, snapshot and semantic uncertainty']}
        ],
        'query_contract':{
            'base_alias':'t','field_reference':'alias.FIELD','max_joins':2,'max_filters':30,'max_outputs':40,
            'max_output_rows':1000,'max_output_bytes':2000000,
            'filter_operators':['eq','ne','gt','gte','lt','lte','range'],
            'range_semantics':'[inclusive_start,exclusive_end]',
            'join':{'table':'discovered schema.table','alias':'r','left':'t.FIELD','right':'r.FIELD','kind':['left','inner']},
            'aggregates':['count','count_distinct','min','max','sum','avg'],
            'aggregate_projection_rule':'columns must equal group_by; count(*) counts stored rows, not decoded samples',
            'table_aggregate_cache':{
                'configured': bool(aggregate_cache) and backend.driver.name in {'sqlite', 'dameng'},
                'freshness': '达梦缓存最长保留自构建起24小时，时间上界不变不能证明历史记录未修改。精确对账设置cache_policy=bypass直接查询，仍不保证跨请求事务快照。built_at为构建时间。达梦月中边界走源查询。SQLite为固定快照。',
                'tools': ['prepare_data_query', 'execute_data_query'],
                'result_field': 'data.aggregate_cache',
                'plan_field': 'aggregate_cache',
                'whole_table': {
                    'when': '没有 filters、joins、group_by',
                    'aggregates': ['count', 'min', 'max'],
                    'count': ('达梦源库精确COUNT预处理；count(*)计存储行，count(列)仅缓存已核对无空值的列。' if backend.driver.name == 'dameng' else '导入时核对过的行数。count(*) 计存储行；count(列) 仅当该列没有空值。'),
                    'min_max': ('达梦预处理时间列的原生MIN/MAX；返回固定六位小数时间文本。数值列的min/max不走缓存。' if backend.driver.name == 'dameng' else '该列必须是某条索引的第一列。时间列须是同一种固定文本。数值列的 min/max 不走缓存。')},
                'time_range': {
                    'when': 'filters只有一个range，字段为已预处理的时间列；SQLite要求它是索引首列',
                    'bound_shape': '与该列已存储的文本同形，例如 2024-01-01 00:00:00.000000。不要写时区偏移。',
                    'range_semantics': '[inclusive_start, exclusive_end]',
                    'bucket': '该列的自然月',
                    'whole_month': '整月和连续整月直接取月桶。index_range_reads 为 0。',
                    'partial_month': ('达梦不完整月边界回源执行原查询，继续遵守原查询预算。' if backend.driver.name == 'dameng' else '落在月中间的两端只扫描该月的时间索引。index_range_reads 为 1 或 2。'),
                    'aggregates': ['count', 'min(时间列)', 'max(时间列)'],
                    'not_supported': ['其他筛选', 'group_by', 'joins', 'sum', 'avg', 'count_distinct', '数值列 min/max', '带时区的时间边界']}},
            'record_query_example':{'table':'<discovered table_ref>','columns':['t.<discovered field>'],
                'filters':[{'field':'t.<discovered indexed key>','op':'eq','value':'<observed key>'}],'limit':20},
            'placeholders_are_not_executable':True},
        'stop_or_switch_rules':[
            {'condition':'Known annual wide-bucket series mapping','action':'Use the decoder or program client-side decoding from the returned bucket/sample/timezone layout; V00..V59 are offsets, not independent business metrics'},
            {'condition':'Unit, state code, identity or historical validity unresolved','action':'Report uncertainty; do not infer meaning from a similar name/year/code'},
            {'condition':'No rows or unreadable table','action':'Keep no_matching_records distinct from declared_only/not_connected'},
            {'condition':'Truncated result or nonrepresentative sample','action':'Narrow or partition by observed keys; do not present a prefix as the full population'},
            {'condition':'Large-table scan or costly sort inside a published tool','action':'Keep using that tool. Query performance is handled inside the gateway; do not replace the tool with handwritten SQL.'},
            {'condition':'No published tool expresses the request','action':'Use the advanced exploration entry. Match describe_data_table.index_use and do not repeat an unchanged expensive statement.'}],
        'autonomous_agent_acceptance_verified':False}
