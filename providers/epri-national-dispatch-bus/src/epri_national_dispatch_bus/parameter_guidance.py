"""Parameter meanings shipped in every precise public tool schema."""
COMMON={
 'case_kind':'topology 电网拓扑，branch 单线历史潮流实验，section 输电断面成员有功复算，station_equivalent 多站等值实验。',
 'history_at':'历史自然日 YYYY-MM-DD 或含时区的历史整分钟时间，拓扑历史用 operating，实验按 +08:00 严格匹配分钟。',
 'max_age_minutes':'指定历史时刻各指标容许向前回看的分钟数。0 为严格匹配，不向未来取值。',
 'verified_only':'true 只列已验收的真实运行算例，不与 parent_id 同用。',
 'parent_id':'按上级电网原码列出直接下级，省略列出全部候选。',
 'grid':'SG_CON_PWRGRID_B.ID 原码或唯一完整电网名称，例如安徽电网。',
 'descendants':'默认包含 PARENT_ID 递归下级。false 仅直接接入，均不按调度归属。',
 'minimum_kv':'交流线最低电压（kV），默认 220，按 Atlas 电压显示值匹配。',
 'boundary':'internal 仅内部线路；include_external 保留跨界线路及站外端，不等同外网等值。',
 'purpose':'open 打开已核对线路拓扑，inspect 核对范围，operating 查真实历史。',
 'engine':'单线实验的客户端引擎，pandapower JSON 或 pypsa NetCDF。',
 'enrich_from_bus':'显式在线补同原码线路、跨层主变、绕组及 PG_ID 潮流设置。最多 500 条线、100 个多电压厂站、200 台在运主变。离线不可用。',
 'scenario':'可选研究场景，传 name、loads、generators，每个电气岛须恰有一个 Slack。节点标识为厂站原码@电压kV。',
 'expected_case_id':'实验必传列表中的 case_id，拓扑可传 inspect 的 case_id，版本变化即停止。',
 'length':'读取的最大字节数，默认 65536，最大 196608。',
 'artifact':'get_national_grid_case 返回的 topology 或 observations 的 artifact 值。',
 'family':'省略仅查模型清单。line 交流线路，transformer 主变及绕组，其他类别见清单。',
 'topology':'general 通用接线，sg 全网专表，multiport 多端专表。选定后保持同一口径，不自动拼接。',
 'station_id':'厂站原码。筛选站内设备及任一端接入的线路，与 equipment_ids 互斥。',
 'equipment_ids':'同类设备原码，最多 page_size 项，仅第一页。省略时遍历该类全表。',
 'relative_window':'用户说近一周时传近一周。按网关北京时间取今天零点前七个完整自然日。与显式时间互斥，后续复用返回的起止时间。',
 'history_object_code':'仅在线，无原生方法时按四位对象类型核对原始记录。0421、0429、0430 仅核实日前交易日，须传 sample_minutes=15，起止为北京时间零点到次日零点。传单个object_ids、八位metric_id、同年一天内整点原窗口、lookup_source=true，省略method。返回记录键及原始槽值查询动作，不表示分钟语义已核实。',
 'preferred_data_source_id':'显式偏好的数据源原编码。仅在对象与指标已有该来源的非空实证时推荐，无法确认时不自动切换来源。',
 'queries': '在同一目录范围内一次合并查询 1 至 8 个关键词（多词检索优先使用以减少轮次）。',
 'run_sync': '已完成且不超过十万行的源任务可同步写出分片。',
 'wait_seconds': '有界等待秒数。短窗量测准备或等待后台任务建议传 15；0 保留立即返回。',
 'sync_max_pages': '同步阶段最多读取的源分页数。',
 'max_initial_calls': '同步阶段最多执行的量测源调用数（短窗通常设 10）。',
 'background_if_incomplete': '同步等待后仍未完成时，自动由后台继续推进。',
 'inline_limit': '随任务状态附带的首页行数或点数（短窗同步建议传 20）。0 仅返回状态。',
 'include_hourly_summary': '默认 false 以保持返回紧凑；设为 true 时，对 <= 72 小时、1..20000 点且亚小时采样的已完成任务附加北京时间按小时算术统计 hourly_summary（空桶省略）。',
 'points_limit': '单窗试查返回的内联样本点数上限（0–60，默认 0 省略明细点，仅返回 point_count/non_empty/aggregates 以减少上下文体积）。',
 'inputs': '1–8个已完成量测任务引用，格式 [{"alias":"load","job_id":"<job_id>"},{"alias":"wind","job_id":"<job_id>"}]（多对象任务另加 "object_id"）。',
 'expressions': '1–8个派生表达式，支持 op=sum/diff/linear/product/ratio。精确格式示例：[{"name":"re_sum","op":"sum","terms":["wind","pv"]},{"name":"net","op":"diff","left":"load","right":"wind"},{"name":"pct","op":"ratio","numerator":["wind","pv"],"denominator":"load","scale":100}]。',
 'alignment': '多序列时间戳对齐策略：inner（仅保留所有相关输入均有效采样的交集时刻，默认）或 outer_zero_missing（缺失按 0 参与计算，ratio 分母全缺或低于阈值仍跳过）。',
 'top_n_extremes': '每个表达式额外返回的精确最大/最小极值点数量（1–10，默认 1 仅返回全局 min/max 及同期分量）。',
 'omit_identical_codes': '省略与显示值完全相同的源编码。',

 "business_metric":"服务已发布的业务键或别名，例如 grid.load；显式 metric_id 优先。",
 'dictionary':'从当前国调表目录发现的SG_DIC_字典表名，保留原名。',
 'value':'词典中实际使用的业务标签，可先按字典名称定位。',
 'object_id':'从国调模型取得的单个源对象ID，与已确认的指标和数据源绑定配套。',
 'windows':'1至3个短窗，每项含带时区的start_time和end_time，最多一小时，左闭右开。',
 'access_mode':'auto默认使用完整新鲜索引或同条件正查询缓存，未完整/过期/零命中自动核对总线；source强制按同条件取总线响应，cache仅本地、不取源。read_from/source_accessed/核对时间说明实际路径；索引存在不证明业务数值覆盖。',
 'lookup_source':'默认false仅查已有RPC证据；true在原对象、指标与窗口下有界读取总线实际记录键，最多首个相交小时一页。无缓存也能发现候选数据源；历史键候选不是正式RPC/整窗数值验证。',
 'object_code':'SG_META_OBJECT的CODE原编码，用于限定types/tables/metrics的对象类型；不是指标MEAS_ID，也不是具体对象ID。fields使用table限定，不传object_code。',
 'choice_page':'候选页号，从1开始。按choice_points中的next_choice_page继续，保持其他参数相同。翻页不改变推荐或动作。',
 'choice_page_size':'每个候选列表的展示条数，默认8，最多50。total_candidates为筛选后的候选总数。',
 'business_goal':'业务指标名称或已知源指标编码，例如负荷、气温、旋转备用容量。导图歧义见choice_points；不是对象名称，也不是一整段研究报告指令。不传（且未传business_goals）仅发现，零源读取。',
 'business_scopes':'与business_goals逐项对应，未指定项填null。禁止与统一business_scope混用。',
 'business_goals':'同一对象与窗口下的 1 至 6 个业务指标名称列表（与 business_goal 互斥），单次共享模型查表并合并后续量测发现动作以减少多轮调用。',
 'object_type':'被观测的电网/厂站/设备类别，不是指标；枚举按本提供方已核实路由。默认电网，发电机等设备须明确类型。',
 'object_names':'同类对象的1至10个不同全名，与单项business_goal一起传入，按对象保留来源和缺口。不可同时传object_name、plant_name或business_goals。',
 'plant_name':'电厂全名，配合object_type=发电机与单项business_goal使用。按厂站原码ST_ID查全厂机组，不按机组名称猜归属。',
 'object_name':'用户指明的具体对象原名称，例如北京电网；按源NAME等值定位，重名不自动选第一条。不填对象编码。',
 'business_scope':'区域负荷的业务口径：调度口径、全社会口径、含低压分布式口径。全口径优先仅选同表已声明全口径发受指标，缺失或歧义不自动改为调度口径。未指定时返回源实际候选，不用行业负荷或控制/预测指标代替。',
 'kind':'目录类别：types=对象类型（测谁）；tables=实际表/年分区；fields=表字段；metrics=业务指标（测什么）。对象名称应查对象模型。',
 'query':'当前目录中的名称或编码检索词；不把北京电网等具体对象名称当指标词。空串仅在有明确表/类型范围时用于补齐所需定义，不默认全目录扫描。',
 'table':'search_national_directory(kind=tables)返回的原TABLE_NAME_ENG，大小写及年份保持源定义；基础对象表与历史量测/气象年表用途不同。',
 'columns':'从该表fields取得的实际字段名，不填中文显示名。只选任务需要字段；历史宽表V槽位与单位未核实不自动转时序。',
 'domain':'对象模型访问域：container=电网厂站容器、generation=发电设备、transformation=变电、transmission=输电、dc=直流、distribution=配电；按对象表和已核实路由选择，不猜服务。',
 'page_index':'从1开始的源目录/模型页号；仅按同一查询返回next_page继续，不混用结果cursor。',
 'page_size':'单次源返回行数上限1–200。完整窄列取数通常200；不是用户展示条数，查看前10行用结果read.limit，不启动小页全年扫描。',
 'limit':'本次读取的展示记录上限，范围以schema为准；本地结果读取不再取源。目录limit是当次目录页大小，不是总体统计范围。',
 'method':'discover_national_measurements.methods声明的准确方法名，例如PwrgridConMeasure/GeneratorDevMeasure；必须匹配对象基础表。',
 'object_ids':'国调对象目录codes[].ID原编码，1–10个唯一对象；不是名称、指标编码或内网对象ID，重名先消歧。',
 'metric_id':'国调metrics目录中适用于当前对象表的单个MEAS_ID（与 metric_ids/business_metric/business_metrics 互斥，切勿同传）；不是MEAS_TYPE物理量分类，不跨对象类型套用同名指标。',
 'metric_ids':'同对象批量核实数据源绑定的 1 至 8 个唯一 MEAS_ID 列表（与 metric_id/business_metric/business_metrics 严格互斥，切勿同传），配合 lookup_source=true 单条 SQL 一次查首小时候选键。',
 'business_metrics':'同对象批量解析默认国调编码并核实绑定的 1 至 8 个唯一业务键/别名列表（与 metric_id/business_metric/metric_ids 互斥）。',
 'data_source_id':'国调准确对象/指标实际记录或已成功RPC证据返回的数据源原编码（在 sample_national_measurement_windows 中与 data_source_ids 二选一）；不是provider_id、national-sg连接标签或source_fingerprint。多个源须分别列出。',
 'data_source_ids':'1 至 3 个唯一候选数据源编码列表（与 data_source_id 互斥），单次并列试查短窗覆盖（源数×窗口数不超过 6），返回 by_data_source。',
 'start_time':'用户原始包含的开始时刻，ISO8601带时区并对齐分钟，例如2026-06-15T00:00:00+08:00；不得换日期找数据。',
 'end_time':'用户原始不包含的结束时刻，ISO8601带时区并对齐分钟；查询区间[start,end)。包含8月15日全天应明确结束为8月16日零时。',
 'sample_minutes':'原始量测采样分钟数，默认1，允许1/2/3/4/5/6/10/12/15/20/30/60（整除60）；保持用户条件，不因空结果改采样。60表示原始点采样，不计算小时均值；均值须另有聚合与完整性证据。',
 'job_id':'对应prepare工具返回的任务引用。结构化任务和量测任务各用自己的get/read/advance或fetch/cancel工具，不跨任务类型混用。',
 'cursor':'该任务上次read返回的next_cursor，不透明字符串；首次不传。保持同job_id续读，不自行构造，不用于源page_index。',
 'max_source_calls':'该业务取数任务累计源调用上限；prepare所做目录校验另计。按计划分片/分页估算，不自动扩大预算或缩短用户范围。',
 'max_pages':'本次同步推进最多源页数1–8，并受30秒同步预算及任务累计预算约束；长查询可用background。',
 'max_calls':'本次同步量测推进最多源分片调用数1–50，并受30秒同步及任务累计预算约束；不等于点数。',
 'retry_failed':'默认false；只有已核查失败原因、明确允许重试原任务时设true，不盲目重复超时或结果未知的源调用。',
 'background':'默认false；true由网关后台按原计划/累计预算持续推进，立即返回。随后get看进度、read读已保存结果，不反复启动。',
 'filters':'结构化查询条件列表，每项field/op/value；op=eq/ne/gt/gte/lt/lte/like/in，字段来自本表定义。T/D时间列使用源支持日期时间字面量，不能填量测RPC的Unix毫秒。',
 'group_by':'源端分组字段名列表，须来自本表；聚合时columns必须与group_by一致。不分组全表聚合用空列表，预算仍按实际源扫描评估。',
 'aggregates':'源端聚合列表，每项function/column/alias；function=count/sum/avg/min/max，count可用*；alias用大写标识符如ROW_COUNT。聚合必须核对单位和完整范围，功率样本sum不是电量。'
}

EXPORT = {
 'source_kind':'measurement为原始量测，hourly_mean为同一量测任务的独立小时均值导出（输入步长须小于60分钟），records为结构化查询任务；必须与source_job_id来源一致，不自动跨类型回退。',
 'artifact_offset':'文件列表偏移，首次0，后续使用next_artifact_offset。',
 'artifact_limit':'本页文件数1–100，默认50；报告引用另列，不占列表页。',
 'source_job_id':'已完成源任务的job_id，与source_kind一致；不是导出job_ref。',
 'job_id':'prepare_national_export返回的job_ref，不与源量测任务混用。',
 'artifact_id':'导出artifacts列表中的文件引用，仅限当前提供方和来源。',
 'offset':'文件字节偏移，首次0，后续使用next_offset。',
 'limit':'本次下载最多字节，1–262144，默认65536。',
 'max_pages':'本次最多生成1–8个CSV分片，不请求源数据。',
 'max_rows':'导出累计行数预算，最大10000000，不截断为成功。',
 'max_bytes':'导出累计文件字节预算，最大268435456，不自动扩大。',
 'ttl_seconds':'每个完成文件的保留秒数，最大一年。',
 'retry_interrupted':'确认中断后显式继续，从上次提交的分片和游标恢复。'
}

DELIVERY = {**EXPORT,
 'delivery_offset':'已完成交付列表偏移，首次0，后续使用next_delivery_offset。',
 'delivery_limit':'每页交付数1–10，默认10；总进度不受列表分页影响。',
 'background':'true由网关持续推进到完成/取消/中断；同一提供方最多两个后台交付任务。重启后按原job_id显式恢复，不自动重试失败。',
 'source_job_ids':'prepare_national_measurement_query返回的1–100个不同job_id，可未取数；各准确查询须先完成对象、指标、来源与时间范围核对。',
 'job_id':'prepare_national_delivery返回的job_ref，不与源任务或单任务导出引用混用。',
 'max_source_calls':'该编排后续fetch调用的保守预留总预算，每次最多一个源请求；已有结果不占预算。中断不返还预留次数，不含其他会话对共享任务的调用。'
}

def describe(tool_name,param):
 if tool_name=='query_national_month_features':
  if param=='metric_id':return '所选对象在特征服务中对应的八位指标原编码，按工具说明和国调指标目录核对。'
  if param=='data_source_id':return '同一对象与指标已有实际记录的十位数据源原编码。历史量测有值不保证特征有值。'
  if param=='month':return '已结束的北京时间自然月 YYYY-MM，仅限定查询范围，不承诺整月聚合。'
  if param=='station_id':return '仅交流线路必填，使用 Atlas 已确认的起端或末端厂站原编码。'
 if param=='artifact_ref':return 'get_national_grid_case 返回的拓扑包引用，不是原始 JSON 文件的摘要。'
 if param=='expected_sha256':return '可选，按元数据核对 ZIP 的 SHA-256。'
 if tool_name=='read_network_model_artifact' and param=='offset':return '字节偏移，首次为零，后续用 next_offset。'
 if tool_name=='read_national_grid_case' and param=='offset':return '字节偏移，首次为零，后续用 next_offset。'
 if tool_name=='get_national_grid_model' and param=='page_size':return '每页主设备数 1–20，默认 10。后续页保持不变。'
 if tool_name.endswith('_delivery') and param in DELIVERY:return DELIVERY[param]
 if tool_name.endswith(('_export','_artifact')) and param in EXPORT:return EXPORT[param]
 if param=='filters' and tool_name=='query_national_model_records':return '对象模型等值条件字典，例如{"NAME":"北京电网"}；条件字段也须在columns选择，1–10项。不是结构化查询的field/op/value列表。'
 if param=='limit' and tool_name=='search_national_directory':return '本次目录页大小1–200，默认20；reported_count/next_page说明匹配总数及后续页，不能用第一页当完整指标全集。'
 return COMMON[param]
