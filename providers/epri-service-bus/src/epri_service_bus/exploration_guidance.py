"""Provider-owned exploration roles and evidence-based next calls; never reads a source."""
import re

ROLES={
 'discover_bus_models':('source_scope','了解连接源、目录进度和已配置名录入口','名录绑定数量不是源全部业务表数量'),
 'discover_production_measurements':('timeseries_adapters','选择已配置的时序快捷适配，或继续查其它表和指标','专用适配数量及年份不等于全源数据范围'),
 'search_bus_catalog':('object_lookup','定位具体电网、厂站、机组等名称与编码','只检索具体对象，不检索指标定义'),
 'search_bus_directory':('definition_lookup','按metrics/tables/fields/types查指标、表、字段及对象类型','定义登记不等于数值覆盖，目录类别不能混用'),
 'discover_production_measurement_samples':('observed_numeric_sample','不知道设备和时间时读取一个路由的小页真实数值样本键','只证明返回小时样本，不代表全表或全年覆盖'),
 'discover_production_measurement_keys':('series_identity','从准确对象及一小时范围取得真实指标和数据源键','键存在不证明有效值或整季覆盖'),
 'prepare_bus_query':('records_prepare','用实际表字段预检投影、条件、分组和关联','准备不执行源查询，records需显式转换才是时序'),
 'prepare_measurement_aggregation':('long_range_aggregation','跨月整季统计：按query_refs源流聚合或已有dataset准备检查点任务','单任务128输入/百万行；92天单对象单指标132480点，按日约92源片，不应自动缩报告月份'),
 'prepare_measurement_features':('long_range_features','对已取得的长时序计算跨片特征','输入是已存dataset，不是生产query_ref；prepare后start再advance/get'),
 'convert_bus_records_to_measurements':('records_to_series','明确身份、时间槽、单位后将原始记录转时序','转换不补齐缺页或猜测单位'),
}

def declaration(name):
    if name not in ROLES:return None
    role,question,scope=ROLES[name]
    return {'role':role,'question':question,'scope':scope}

def navigate(name,arguments,data):
    actions=[];notes=[];missing=[];scope=None
    def add(tool,args,purpose,when='仅当用户目标仍需要此项证据，且尚未从已有结果取得',missing_evidence=None,alternative='task_access'):
        item={'tool':tool,'arguments':args,'purpose':purpose,'applicable_when':when,'addresses_missing_inputs':missing_evidence or ['task_required_evidence'],'alternative_group':alternative}
        if item not in actions:actions.append(item)
    source=arguments.get('source') or data.get('source_id')
    if name=='discover_bus_models':
        scope='仅返回配置源、对象表绑定及目录状态；不是要求遍历全部目录。'
        notes+=['先复用用户已指定的对象、指标与时间，仅查询尚缺的证据。',
                '量测任务尚未知可用适配时，读取discover_production_measurements；它与通用表查询是按条件选择的入口，不要求依次试遍。',
                '缺对象身份时，用实际对象名称及所属关系限定search_bus_catalog；不要空条件枚举对象，不把对象名称转成指标关键词。',
                '只有指标含义、源表或字段尚未确认且影响当前目标时，按对应类型精确检索；查全表目录不是准确取数前置步骤。']
        add('discover_production_measurements',{},'核对任务对象和时段是否有匹配时序适配',when='用户要量测且尚未发现适用路由；若任务并非量测或已知路由则跳过',missing_evidence=['applicable_timeseries_route'],alternative='measurement_access')
    elif name=='discover_production_measurements':
        scope='仅列已配置时序适配及口径，不是默认样本或全目录扫描清单；适配集合不等于全源覆盖。'
        notes+=['已知对象与时间：复用准确对象及用户窗口；指标/数据源键不足时用discover_production_measurement_keys，键已确认则直接准备和取数。不改成任意样本。',
                '未知对象或实际时点，且用户允许寻找任意有数值样本：才选择匹配路由的discover_production_measurement_samples；它是另一种任务分支，不是准确设备查询的前置步骤。',
                '缺少适配或适配语义不满足任务时，才按已知指标/表族限定目录与通用查询；通用SQL保留，不要求先失败再换路线。',
                '本调用不接收用户目标/对象/窗口，无法判定当前分支，因此不自动发行样本或完整目录动作。',
                'metric_units是口径登记，不是指标白名单；表分区、记录时间、单位和覆盖分别核实，未知保持未知。']
    else:sources=[]
    if name=='discover_production_measurement_samples':
        scope='第一页有界数值样本；不是完整覆盖或最新数据保证。'
        for key in data.get('keys',[])[:3]:
            add('prepare_production_measurement_query',{**key['prepare_arguments'],'key_ref':data['result_ref']},'复用真实键和小时证据准备取数，不重新猜设备/数据源/时间')
        if not data.get('keys'):notes.append('本页没有符合条件的数值样本；装载状态未知，不自动扩表/扩年/重试。')
    if name=='search_bus_catalog' and source:
        scope='当前搜索的是具体对象名称和编码，不是指标字典；零条不证明没有指标或时序。'
        notes.append('本query属于对象名称/编码语义，不自动用于指标检索。保留对象及所属关系；只有任务指标含义未知时，才由调用方用用户的指标词及对象表上下文另查定义。')
    if name=='search_bus_directory' and source:
        kind=arguments.get('kind');objects=data.get('objects') or [];incomplete=any(t.get('complete') is False for t in data.get('tables',[]))
        if incomplete:
            notes.append('本地索引未完整不阻塞源端检索；查看read_from/source_accessed。不要为了当前查询先全量刷新或创建索引；维护是独立任务。')
        scope='当前结果属于'+str(kind)+'目录；关键词零匹配与源端无数据不是同一结论。'
        if not objects and arguments.get('query'):
            notes.append('零匹配仅限当前语义范围；核对用户指标词与对象上下文，不自动移除条件遍历完整目录。')
        if kind=='metrics' and objects:
            add('discover_production_measurements',{},'先核对已有时序适配能否满足本次量测，不先查完整表目录',when='用户要时序量测且尚未知适用路由；已知路由时跳过',missing_evidence=['applicable_timeseries_route'],alternative='measurement_access')
        for item in objects[:2]:
            a=item.get('attributes') or {};table=a.get('TABLE_NAME_ENG');table=table if isinstance(table,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}',table) else None
            if kind=='metrics':
                if table:
                    add(name,{'source':source,'kind':'tables','query':table.removesuffix('_B'),'limit':20},'依据指标表族补齐所需表信息；不是完整目录遍历',when='缺少适用时序路由，或任务明确需要原始表/字段；已有满足目标的业务入口时跳过',missing_evidence=['required_source_table'],alternative='measurement_access')
                elif a.get('OBJ_ID'):
                    add(name,{'source':source,'kind':'tables','object_code':a['OBJ_ID'],'limit':20},'按指标适用对象类型补齐所需表信息，不猜表名',when='任务需要源表且缺少适用业务入口和表绑定',missing_evidence=['required_source_table'],alternative='measurement_access')
                notes+=['指标身份需同时保留对象类型和关联表；同一编码可能用于不同对象类型。','实际值、单位和覆盖须有界取数核验；定义存在不是完整数据，未验证也不是不可分析。']
            if kind=='tables' and table:
                add(name,{'source':source,'kind':'fields','table':table,'limit':100},'仅补齐当前目标所需源字段',when='用户需要原始表查询且字段尚未知；已有合法业务工具参数时跳过',missing_evidence=['required_source_columns'],alternative='measurement_access')
        if kind=='fields' and arguments.get('table'):
            columns=[o.get('attributes',{}).get('PROPERTY_NAME_ENG') for o in objects]
            columns=[c for c in columns if isinstance(c,str) and re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]{0,127}',c)]
            table=arguments['table']
            if re.search(r'_H\d+_MEA_20\d\d$',table) or {'MEAS_TYPE','DATASOURCE_ID','CREATE_TIME'}<=set(columns):
                missing=['object_id','metric_id','data_source_id','start_time','end_time','unit_evidence']
                notes+=['历史时序查询须准确对象、指标、数据源和时间边界；不把未知参数填成占位值调用。','对象编码来自对象目录，指标来自metrics字典，年份来自表目录；匹配的已配置路由可用discover_production_measurement_keys取得数据源键。','未配置年表且缺准确键时，应标明缺少的发现/映射证据，不能直接判源没有该指标或年份。']
                add('discover_production_measurements',{},'核对是否有匹配此源、对象类型及年表的适配，再选择真实键发现或已有准确键的通用查询')
            elif columns and not incomplete:
                add('prepare_bus_query',{'source':source,'tables':{'t':table},'query':{'from':'t','select':['t.'+c for c in columns[:8]],'limit':5},'max_rows':5,'execution':'source'},'以实际字段准备小样本计划，尚不访问业务数据；执行前按任务收窄对象/时间，LIMIT不保证扫描成本')
            if {'MAX_OUTPUT','MVA_RATE','POWER_RATE'}&set(columns):notes+=['字段名和样本大小不确认单位或业务定义；装机、额定、可调出力、MW与MVA不能直接等同汇总。']
    if scope:
        return actions,{'scope':scope,'evidence_rule':'先按正确目录和有界取数继续核验，再判定已验证/待验证/缺工具或数据；样本空不证明全源无数据。','notes':list(dict.fromkeys(notes)),'missing_inputs':missing,'parameter_sources':{'source':'discover_bus_models.sources返回的源键','object_id':'search_bus_catalog返回的具体对象编码','metric_id':'search_bus_directory(kind=metrics)返回的编码及对象上下文','table_and_year':'search_bus_directory(kind=tables)返回的表及年分区','columns':'search_bus_directory(kind=fields)返回的实际字段','data_source_id':'匹配路由的键发现或已取得的真实源记录；不猜','unit':'源定义或显式确认的单位依据，未知时保留未知','start_time/end_time':'任务研究窗口；不要把路由年或单次窗口上限自动当成报告跨度'}}
    return [],None
