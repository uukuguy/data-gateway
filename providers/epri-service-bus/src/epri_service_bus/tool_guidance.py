"""Published usage contracts for existing bus tools; no source access."""
from copy import deepcopy
from .exploration_guidance import declaration as exploration_declaration

GROUPS = {
 'epri_service_discovery': ('定位生产源、机构、对象、表、字段和指标', '仅定位任务缺少的对象、路由或定义，不遍历完整目录；对象与指标词分开，缓存未建不要求先刷新。目录存在不证明有数。'),
 'epri_measurement_data': ('有界取数、结果复用和检查点任务控制', '生产量测先准备再取数；结果保留网关，分析直接传引用。任务须start后显式advance，不会自行后台完成。'),
 'epri_measurement_statistics': ('有业务口径的时序统计、比较与特征', '选择语义匹配的专用计算；核对源、指标、单位、采样粒度及对象映射。通用表聚合或关联可选结构化查询，不能强行改造成量测。'),
 'epri_measurement_events': ('按明确规则定位异常片段并提取上下文', '事件为规则命中，非事故或因果判断；先检查采样与缺测，再对原始时序和事件引用提取窗口。'),
 'epri_measurement_similarity': ('在明确候选范围寻找相似和代表模式', '先限定候选、窗口长度与计算预算；shape比较标准化形态，absolute保留绝对量级。候选样本的相似不代表全网规律或原因相同。'),
 'epri_measurement_quality': ('核验已有时序证据的有效性与覆盖', '取数后、比较前和形成结论前均可调用；缺源质量标记、未知采样周期与实际缺测分开判断，不能把数值有效当作业务质量认证。'),
 'epri_structured_query': ('显式表字段、条件、关联与聚合', '先查源表字段，准备后核对执行位置和运行预算再执行（无表级黑白名单）；可绑定源表或已有制品，不能混合两种执行位置。'),
 'epri_advanced_exploration': ('只读SQL的自主组合探索', '与专用业务工具互补；先准备再执行，源端不支持WITH，网关可对已保存有界制品执行WITH。LIMIT不保证扫描成本。'),
 'epri_test_measurements': ('显式启用的旧研发测试源', '缺省停用，仅测试环境使用；不得作为生产数据补齐、连通证据或自动回退。'),
}

# Each entry explains semantics absent from a bare parameter type.
DETAILS = {
 'discover_production_measurement_samples': '用于未知设备/实际时点的有界样本定位；只需明确route_id，最多3条小时记录/一次请求/5秒/64KiB，不排序不翻页不重试。返回已观察数值点数、真实prepare_arguments及可作key_ref的result_ref。无样本不等于全表空或未装载；源扫描成本未知，不以分页上限证明源扫描有界。',
 'discover_production_measurement_keys': '对已知准确对象、已配置路由和最多一小时窗口，单次投影发现真实metric_id/data_source_id及样本行时间，返回prepare条件；最多20行、一次请求、5秒/64KiB，不取值、不重试。结果保存为production_keys，下一prepare可传key_ref校验并关联证据。截断和空范围仅描述当前查询，不证明数值/整季覆盖。',
 'convert_bus_records_to_measurements': '原始源端records经显式字段/槽位/时间/单位/身份映射转换dataset；不是自动推断。最多128页、5万点；分页不全/截断/缺测保留缺口；不访问源、不补零。所得dataset可接质量、统计与检查点特征。',
 'discover_bus_models': '按任务复用已知条件，只补缺失source、对象、路由或定义；不要求检索完整目录。sources.tables仅为已整理名录入口。查看源配置与索引状态；origin=production仅指真实业务来源，data_environment按源声明当前连接为historical_copy历史副本、live_production或unknown，不沿用另一provider的数据库标签。不探测实时连通，live_data_verified=false仅指本次未验证；发现不是全源数据覆盖证明。',
 'search_bus_directory': 'access_mode=auto在索引不完整或无匹配时有界直查，source强制直查，cache仅读缓存；不要求先建索引。kind区分types/tables/fields/metrics；kind=metrics检索业务指标；对象名录不替代指标搜索。tables返回模型绑定及声明年分区，query_policy只说明连接和运行预算，无表级黑白名单。指标保留表和对象上下文，不猜编码。',
 'search_bus_catalog': 'access_mode=auto在索引不完整或无匹配时有界直查，source强制直查，cache仅读缓存；不要求先建索引。只查具体对象，不查指标；不把本query复制为指标关键词。仅当用户指标含义仍未知时另用指标语义和对象表上下文查定义。定位模型对象并保留原始编码、来源和目录完整性；synchronization说明目录上次成功对齐、过期及任务状态，不代表业务数据实时性。missing_translation_fields表示只保留原编码，不能当译名；目录空与业务无记录不同。',
 'refresh_bus_directory': '每次最多8页、每页200行；保持page_size续取，检查完整性后停止。实例可配置周期目录同步；失败需复核恢复，不将旧快照标成最新。',
 'refresh_bus_catalog': '每次最多8页、每页200行；reset会开始新一代索引，不要每页reset。失败保留旧完整目录；周期同步、暂停与恢复在服务总线目录管理页配置。',
 'find_bus_organizations': '按parent_id查直接下级，不能把直接下级当全部后代；索引不完整或无匹配时有界查询源端，read_from和source_accessed区分来源。',
 'get_bus_organization': '按真实机构编码直取，可能再读取上级；下级使用find_bus_organizations，不扫全源。',
 'discover_production_measurements': '已知对象与时间的准确取数只补缺失路由/量测键，不先查全目录或找任意样本。只有对象或时点未知且用户允许任意样本时才选择样本发现；需要原始表或适配不满足任务时保留通用查询。当前发现仅列已配置专用时序适配映射，不是全部生产数据或指标清单；metric_units是单位解释登记，不是指标白名单。未覆盖年份、对象或指标先检索目录并核对字段、语义与源策略，可用prepare_bus_query或prepare_bus_readonly_sql准备有界查询；目录存在不保证数据存在或可访问。通用查询返回records，不能直接接时序分析；先用convert_bus_records_to_measurements显式核验映射后转换dataset。live_data_verified=false仅表示本次发现未验证在线取数，不表示从未成功。报告按章节核验实际覆盖，不因路由缺失直接判定整章不可分析。',
 'query_bus_model_records': '模型记录表格接口，filters仅eq，每页最多200行；返回原编码与显示值。cell_decoding.code_only_fields标记缺译名单元格，仅保留原编码，不猜名称；不产生可直接传给时序分析的dataset_ref。',
 'plan_production_measurement_exploration': '只规划准确生产query_refs；budget明确page_size、max_source_attempts和max_estimated_points，估算源小时桶、分钟网格和源请求。plan_ref是production_exploration_plan，不能传start_measurement_analysis；关联fetch用exploration_ref，共享尝试额度，失败/未知不返还，不是全局任务配额。',
 'read_production_measurement_coverage': '不取源，读取当前生产计划的持久尝试账本。默认每query最新成功累计分支，或显式每query最多一个dataset_ref；报告本计划未执行、进行/中断未知、失败、部分、空结果与完整缺测。页完成和网格覆盖分开，不把未提供证据当源无记录。',
 'prepare_production_measurement_query': '准确ID来自源目录或源记录，显式给metric_id/data_source_id和带时区时间窗；默认单查询最多7天；split_long_range=true接受同年最多366天，自动生成不重叠query_refs。七天是单次查询上限，不是整季分析上限。必须先prepare取得query_refs，再plan探索；不同指标分别规划，跨年分别指定已配置对应年表；不取源。',
 'fetch_production_measurements': '可选exploration_ref关联生产探索计划并保持其page_size，先记尝试再取源；同页失败/未知不重试，余额与账本可查。query_ref来自生产prepare；page_size最多120源小时行。传回累计dataset_ref且保持page_size续取；只用所需最新累计分支，不把祖先页重复聚合。',
 'read_measurement_result': '接受保存的result_ref或dataset_ref，offset/limit分页；不重新执行源查询。先看摘要与metadata，再决定是否读取原始行。',
 'select_measurement_results': '在已有制品中按field/op/value筛选、排序和top_k，保存新引用；这是结果缩减，不会补取缺失源记录。',
 'prepare_measurement_analysis': 'steps含id/operation/inputs/options；inputs可用真实引用或$前序id，禁止前向和循环引用。最多20步；预检仅验证结构和引用，数据语义在执行时检查。',
 'start_measurement_analysis': '使用prepare返回的plan_ref创建job_ref，不自动推进。',
 'advance_measurement_analysis': '每次1至4步；检查state、错误和输出，只有未终结任务才继续。已失败不表示可原样重启。',
 'get_measurement_analysis_job': '用job_ref读取进度和已存输出；读取不会推进任务，不用轮询等待一个尚未advance的任务完成。',
 'cancel_measurement_analysis': '禁止后续步骤，保留已存结果；不保证中止已在执行的单步或远端调用。',
 'prepare_measurement_aggregation': 'dataset_refs与query_refs二选一；options.bucket_origin可明确当地午夜对齐固定桶。最多128输入、100万行；每任务仅同源同指标同单位兼容输入，不把负荷/备用/温度混成一个任务。query_refs可用准确生产查询并有max_source_requests预算；生产源会再拆成最多24小时片，92天单指标约92次源请求，不是14次；分片在网关取数与聚合，不下载到客户端。',
 'prepare_measurement_features': '对最多128个不重叠已存时序制品准备检查点任务，最多100万行；先取源，不能直接传生产query_ref。',
 'align_measurements': '对同源同指标同单位、相同窗口及步长的时序按对象/时间合并，不插值，输出dataset。不同时间窗不能用本工具拼接；这是同窗口序列合并，不是负荷与温度等异指标关联。异指标可用各自保存结果做显式表查询关联，不能伪称算过相关性。',
 'summarize_measurements': '单数据集按对象做样本统计，mean不是时间加权平均；先检查窗口、采样和缺口。',
 'overview_measurements': '按显式bucket_seconds观察有限时序；样本sum不是电量，桶界与覆盖按返回元数据解释。',
 'aggregate_measurements': '最多5万输入行；group_map与mapping_evidence由调用者提供，默认UTC固定桶；bucket_origin可声明带时区起点对齐当地午夜，仍为固定秒宽而非自动日历。sum是样本值之和，不是电量；输出analysis不是dataset。更大输入改检查点聚合。',
 'derive_measurements': '2至8同源同单位时序，显式object_map及依据；difference/ratio依输入顺序。输出可派生时序，先看新指标与单位，零除不补0。',
 'compare_measurements': '按对象比较样本统计，不是逐点同比；不等窗口/采样会有警告，需要逐点周期比较时用compare_measurement_periods。options仅空对象。',
 'compare_measurement_periods': '显式baseline_offset_seconds和IANA时区，按固定秒偏移逐点配对；不是自动日历同比/节假日匹配，零基线百分比未知。',
 'calculate_measurement_features': '总输入最多5万行；ramp输出dataset，duration输出events，rolling/integral输出analysis，不能仅因都有result_ref就任意串接。更大已有输入用prepare_measurement_features。',
 'decompose_measurement_change': '必须明确parent/children互斥可加、relationship_evidence及已知单位、完整网格；保留残差，不自动推断拓扑或因果。当前真实生产贡献分解仅保护拒绝路径验收，正向样例尚缺。',
 'detect_measurement_events': 'threshold为value>=threshold；change为相邻差绝对值>=threshold；deviation为偏离对象样本均值>=threshold；flatline为相邻差<=threshold；missing依已知采样网格。min_points为连续命中点数，不直接等于持续秒数。',
 'extract_measurement_windows': 'dataset_ref为原时序，event_ref为事件制品；before/after_seconds截取上下文，结果为dataset窗口时序，保留原始时间与质量，可继续样本统计或质量检查；可能由多个不连续窗口组成，不能直接声称完整覆盖。要求规则网格及明确起止的概览/聚合/周期工具需先核对输入，不是所有后续分析均禁止。',
 'find_similar_windows': 'query dataset_ref须是一对象的完整有效窗口；candidate_ref是明确候选时序，window_points>=2，top_k<=100，工作量上限200万。先用事件提窗或选小候选，不做全网暴力比对。',
 'profile_measurement_patterns': '有限候选窗口代表模式，显式window_points/stride/radius；max_candidates/max_work/max_representatives控制成本，未采纳候选不代表无模式。',
 'assess_measurement_quality': '检查已有时序有效性、采样和缺口，不调用源补数；未知周期不推导覆盖率，质量结果不能作为原始dataset再分析。options仅空对象。',
 'prepare_bus_query': 'tables绑定源表或artifact:<ref>/页引用列表，query显式字段/条件/分组/关联；auto按绑定选执行位置，不是自动性能优化器。',
 'prepare_bus_readonly_sql': '值用命名参数；网关无表级黑白名单，源表字段由字典核对，历史量测必须限定对象/指标/数据源/时间。auto按绑定选位置，不会探测或比较源网关成本。',
 'execute_bus_query': '源端按next_page/page_index保持page_size续取；网关只执行一次后read_measurement_result分页。返回records制品，不自动转时序dataset，不能直接接量测统计。',
 'execute_bus_readonly_sql': '与结构化查询共用只读执行、预算和制品；源端失败先读diagnostics，不能用提高LIMIT或反复执行同一SQL解决扫描超时。返回records不是时序dataset。',
}


def usage_for(group, name):
    purpose, strategy = GROUPS[group]
    if group != 'epri_test_measurements' and name not in DETAILS:
        raise ValueError('Missing usage guidance for '+name)
    return deepcopy({
        'purpose': purpose, 'selection': strategy,
        'tool_semantics': DETAILS.get(name, '仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。'),
        'reference_rules': '按kind及metadata.series_kind核对引用类型；result_ref是保存位置，不保证可作为dataset_ref使用。完整性、时间、单位、身份、分页分支须符合下一工具约束。',
        'performance_rules': '先限定源范围并复用已有结果。单次分析通常最多5万输入行；大输入按具体工具预算用检查点任务。源端聚合不保证更快，LIMIT不限制扫描量。',
        'failure_rules': '先读gaps和provenance.execution_diagnostics；按建议修正参数/范围/执行位置。超时不等于无数据或远端已取消，缺失字段是未知。',
        'tool_name_resolution': '本文工具名为提供方内部短名；实际调用使用discover_gateway返回的完整名字空间标识，只选当前已发布工具。',
    })


def capability_for(group, name):
    """Provider-owned semantics; gateway only projects these declarations."""
    purpose,selection=GROUPS[group]
    capability={
        'purpose':DETAILS.get(name,purpose),
        'applicable_questions':[purpose],
        'prerequisites':['先发现实际已发布入口并读取所需契约。','业务标识来自源目录或已取得记录，不猜ID、指标或数据源。'],
        'input_reference_kinds':[], 'output_reference_kinds':[],
        'composition_constraints':['核对kind、series_kind、来源、时间与单位；result_ref不保证可作dataset_ref。','一条累计分支只选择一个版本，不重复统计祖先与后代。'],
        'pagination':None,
        'budgets':None,
        'data_access':{'business_records':False,'source_access':'none'},
        'execution_choice':selection,
        'exploration':exploration_declaration(name),
    }
    query_names={'prepare_bus_query','prepare_bus_readonly_sql','execute_bus_query','execute_bus_readonly_sql'}
    local_reference={
        'convert_bus_records_to_measurements':{'result_refs':'saved original source records pages; explicit mapping required'},
        'read_measurement_result':{'result_ref':'saved artifact of declared kind'},
        'select_measurement_results':{'result_ref':'dataset|analysis|events|selection|matches'},
        'extract_measurement_windows':{'dataset_ref':'dataset','event_ref':'events|selection'},
        'find_similar_windows':{'dataset_ref':'dataset:one contiguous template','candidate_ref':'dataset:bounded candidates'},
        'compare_measurements':{'dataset_ref':'dataset','baseline_ref':'dataset'},
        'compare_measurement_periods':{'dataset_ref':'dataset','baseline_ref':'dataset'},
        'decompose_measurement_change':{'dataset_ref':'dataset','baseline_ref':'dataset'},
        'prepare_measurement_aggregation':{'dataset_refs':'non-overlapping datasets OR query_refs','query_refs':'production_query OR explicitly enabled test query; mutually exclusive with dataset_refs'},
        'start_measurement_analysis':{'plan_ref':'plan'},
        'advance_measurement_analysis':{'job_ref':'job'},'get_measurement_analysis_job':{'job_ref':'job'},'cancel_measurement_analysis':{'job_ref':'job'},
        'fetch_production_measurements':{'query_ref':'production_query','dataset_ref':'optional same-query cumulative dataset','exploration_ref':'optional production_exploration_plan; linked fetch attempts share its budget'},
        'plan_production_measurement_exploration':{'query_refs':'1..128 exact production_query refs; no test queries'},
        'read_production_measurement_coverage':{'plan_ref':'production_exploration_plan','dataset_refs':'optional one cumulative production dataset per planned query'},
        'fetch_measurements':{'query_ref':'test query','dataset_ref':'optional same-query cumulative dataset'},
        'execute_bus_query':{'query_ref':'bus_query_plan:structured'},'execute_bus_readonly_sql':{'query_ref':'bus_query_plan:sql'},
    }
    multi={'align_measurements','derive_measurements','aggregate_measurements','calculate_measurement_features','prepare_measurement_features'}
    single={'summarize_measurements','detect_measurement_events','assess_measurement_quality','overview_measurements','profile_measurement_patterns'}
    refs=local_reference.get(name,{'dataset_refs':'dataset'} if name in multi else {'dataset_ref':'dataset'} if name in single else {})
    capability['input_reference_kinds']=[{'parameter':k,'kind':v} for k,v in refs.items()]
    dataset_out={'fetch_production_measurements','fetch_measurements','derive_measurements','extract_measurement_windows','align_measurements','convert_bus_records_to_measurements'}
    analysis_out={'summarize_measurements','overview_measurements','compare_measurements','decompose_measurement_change','assess_measurement_quality','aggregate_measurements','compare_measurement_periods','profile_measurement_patterns'}
    kind='dataset' if name in dataset_out else 'analysis' if name in analysis_out else 'events' if name=='detect_measurement_events' else 'matches' if name=='find_similar_windows' else 'selection' if name=='select_measurement_results' else None
    if kind:capability['output_reference_kinds']=[{'field':'dataset_ref' if name.startswith('fetch_') else 'result_ref','kind':kind}]
    if name=='calculate_measurement_features':capability['output_reference_kinds']=[{'field':'result_ref','kind':'ramp:dataset; duration:events; rolling/integral:analysis'}]
    if name in {'prepare_measurement_analysis','prepare_measurement_aggregation','prepare_measurement_features'}:capability['output_reference_kinds']=[{'field':'plan_ref','kind':'plan; start explicitly then advance, no automatic background progress'}]
    if name=='start_measurement_analysis':capability['output_reference_kinds']=[{'field':'job_ref','kind':'job'}]
    if name=='prepare_production_measurement_query':capability['output_reference_kinds']=[{'field':'query_ref','kind':'production_query (default)'},{'field':'query_refs','kind':'disjoint production_query list when split_long_range=true'}]
    if name in single|multi|analysis_out|{'find_similar_windows','decompose_measurement_change','compare_measurements','extract_measurement_windows','select_measurement_results'}:
        capability['budgets']=[{'limit':50000,'unit':'input_rows','scope':'one direct analysis call across all input artifacts; not entire investigation'}]
    if name in {'prepare_measurement_aggregation','prepare_measurement_features'}:
        capability['budgets']=[{'ceiling':1000000,'unit':'input_rows','scope':'one checkpoint task, configured max_total_rows may be lower'},{'ceiling':128,'unit':'input_artifacts_or_query_slices','scope':'one prepared task'}]
        if name=='prepare_measurement_aggregation':capability['budgets'].append({'ceiling':128,'unit':'source_requests','scope':'one query_refs aggregation task; not a global investigation quota'})
    if name in {'prepare_production_measurement_query','fetch_production_measurements'}:
        capability['prerequisites']+=['先读discover_production_measurements的已配置映射、年份、时区、槽位与单位；映射发现不读业务记录。','每查询一个准确对象、指标与数据源，使用带时区的显式窗口。']
        capability['budgets']=[{'limit':7,'unit':'days','scope':'one production query in its explicit year partition'},{'limit':50000,'unit':'estimated_minute_samples','scope':'one prepared query; uses enclosing source-hour bound, not pagination size'}]
        capability['pagination']={'source_unit':'hour_record','source_record_layout':'V00..V59, minute offsets 0..59 of row hour','output_unit':'minute_sample','output_sampling_seconds':60,'page_size_ceiling':120,'resume':'same query_ref and page_size, latest cumulative dataset_ref; do not pass page_index'}
    if name=='prepare_production_measurement_query':capability['budgets'].append({'limit':366,'unit':'days','scope':'split_long_range=true within one explicit year; returns disjoint <=7-day query_refs, not a research-span prohibition'})
    if name=='fetch_production_measurements':capability['data_access']={'business_records':True,'source_access':'production_model_service'}
    if name=='query_bus_model_records':
        capability['data_access']={'business_records':True,'source_access':'production_model_service'}
        capability['pagination']={'source_unit':'model_record','output_unit':'model_record','page_size_ceiling':200,'resume':'next_page as page_index, same filters and page_size'}
    if name=='get_bus_organization':capability['data_access']={'business_records':True,'source_access':'exact OrgModel request; optionally parent'}
    if name in {'refresh_bus_directory','refresh_bus_catalog'}:capability['data_access']={'business_records':name=='refresh_bus_catalog','source_access':'bounded explicit source refresh'}
    if name in {'discover_bus_models','discover_production_measurements'}:capability['data_access']={'business_records':False,'source_access':'none','returns':'configured mappings/catalog status; not live data coverage'}
    if name in query_names:
        capability['prerequisites']+=['准确表字段来自字典，当前不设表级黑白名单；查询先准备，再执行同风格query_ref。']
        capability['budgets']=[{'ceiling':5000,'unit':'result_rows','scope':'one prepared capped query; actual plan/policy may be lower; LIMIT does not bound source scans'},{'ceiling':20,'unit':'seconds','scope':'one source request; actual timeout may be lower, not remote cancellation guarantee'}]
        capability['execution_choice']='专用路由不覆盖不等于源数据不可访问；先核对目录字段、业务语义及源策略，可准备有界通用查询。records不能自动转时序dataset；原始源端记录可用convert_bus_records_to_measurements显式声明映射后转换，派生表结果不冒充原始时序。专用时序工具内置口径校验；通用表查询提供表达灵活性，按已有制品、语义和实测成本选择。auto按绑定选位置，不是成本优化器。'
        capability['input_reference_kinds'] += [{'parameter':'tables','kind':'source table bindings OR saved production artifact refs; no mixed execution locations'}] if name.startswith('prepare_') else []
        capability['output_reference_kinds']=[{'field':'query_ref','kind':'bus_query_plan:structured' if name=='prepare_bus_query' else 'bus_query_plan:sql'}] if name.startswith('prepare_') else [{'field':'result_ref','kind':'records; not automatically a measurement dataset'}]
        if name.startswith('execute_'):capability['data_access']={'business_records':True,'source_access':'source OR existing gateway artifact according to prepared execution_location'}
        capability['pagination']={'source_unit':'SQL_result_record','output_unit':'records','page_size_ceiling':200,'resume':'source: next_page/page_index with same page_size; gateway: execute once then read saved result by offset'}
    if name=='advance_measurement_analysis':capability['data_access']={'business_records':None,'source_access':'depends_on_prepared_plan','scope':'ordinary analysis reads saved artifacts; query_refs checkpoint aggregation can read production source'}
    if name=='extract_measurement_windows':capability['composition_constraints'].append('提窗输出不保留完整start/end网格；不能直接接要求完整窗口的概览、周期比较或分组计算。')
    if name=='prepare_measurement_aggregation':capability['prerequisites'].append('估算需准确query_refs、对象数量和窗口；分钟分辨率本身不能证明超预算。')
    if name in {'plan_production_measurement_exploration','read_production_measurement_coverage'}:
        capability['budgets']=[{'ceiling':128,'unit':'source_attempt_slots','scope':'linked production fetch only; failed/pending attempts remain charged, not global investigation budget'},{'ceiling':1000000,'unit':'estimated_source_minute_slots','scope':'sum of prepared query enclosing source hours, not actual source row count'}]
        capability['prerequisites'].append('先准备准确生产查询再规划；source page_size以小时记录计，不能按分钟分辨率直接推断超限。')
        capability['composition_constraints'].append('探索plan_ref只用于fetch.exploration_ref与覆盖读取，不传给分析任务start。')
        if name=='plan_production_measurement_exploration':capability['output_reference_kinds']=[{'field':'plan_ref','kind':'production_exploration_plan; scoped ledger, not analysis job plan'}]
    if group=='epri_test_measurements':
        capability['prerequisites']=['仅显式启用且公开的研发测试通道可用；不用于生产补齐或回退。']
        capability['data_access']={'business_records':name in {'fetch_measurements','query_measurement_history','query_measurement_batch'},'source_access':'test_only; per-tool contract governs whether a call occurs'}
    return deepcopy(capability)
