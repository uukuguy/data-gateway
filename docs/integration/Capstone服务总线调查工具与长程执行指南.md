# Capstone 服务总线调查工具与长程执行指南

更新：2026-11-08，源码、生成契约及本机/66已核对发行 `0.1.0-20261108-bus-directory-e2face9d867a`。两实例当前均47公开工具（5平台、42bus）；66独立目录/查询提供方在保存策略中下线，本次保持。63仍旧能力发现版且bus关闭。实际状态以各实例发现为准。源为真实业务历史副本，连接与凭据不在本文复制。业务研究、分支与反证由客户端组织。

## 1. 先确认本实例实际发布了什么

任务选中本服务后再初始化。支持新协议时按[渐进发现v1](Capstone渐进契约发现协议-v1.md)从握手声明取得轻量目录、只取所选工具缺失的精确契约；已有目录或同版本缓存时直接复用，无需重复discover_gateway。标准客户端仍可用discover_gateway和describe_gateway_contract。provider标识是名字空间，以目录返回的完整名称为准，不自行拼接工具名。

新路径使用轻量目录的capability；标准路径可使用`discover_gateway`的`tools[].capability`或MCP `tools/list`中工具的`_meta["data-gateway/capability"]`做能力筛选。摘要由提供方声明用途、适用问题、前提、输入输出引用种类、组合限制、分页及预算作用范围，不包含完整Schema；`unknown_fields`不猜，`truncated_fields`提示需读详情。

需要了解组合时，调用`describe_gateway_contract(tool_name=完整工具名, section="usage", expected_revision=发现返回的contract_revision)`；构造调用或解析结果时，按需改用`section="input_schema"`或`section="output_schema"`精确读取。省略section或传complete仍返回原完整契约，旧客户端兼容。各段保留相同工具id、registration_id与contract_revision。

`summary_revision`是摘要内容指纹，不用作expected_revision；后者取discover或契约分段响应的contract_revision。连接发布/契约变化后刷新能力快照，在新快照验证，不能把历史产品里的旧Schema当作当前版本。源分页单位、输出采样单位和预算作用域分别读取，不凭分钟分辨率推断未知窗口或对象数量超预算。

摘要足够时直接取得精确输入Schema；仅需要进一步理解用途或组合时补读usage，需要解析输出时取得输出Schema，不强制固定读取顺序。usage可说明目的、选择建议、工具语义、引用要求、性能和失败规则。缺少usage不代表工具不可用，也不代表可推断其行为。本文示例使用内部短工具名，只为表达调用意图；执行时必须映射到实际已发布的完整标识。示例的`tool/arguments`包装不是MCP外层协议，所有`<...>`须替换为源返回的标识或本实例真实引用。

| 能力 | 当前实现与发布检查点 | 客户端行为 |
|---|---|---|
| 六组生产/通用工具：本机38个 | 含生产探索计划/覆盖及records转时序入口，均在原数据任务组 | 本机/66已发布；实际开关以各实例发现为准 |
| 结构化查询、高级数据探索，4个 | 本机已实现并发布，源/网关计算已有分层验证记录 | 66当前服务总线连通；各业务条件覆盖仍须逐项验证 |
| 原量测测试源，7个 | 单独一组，默认停用 | 默认不调用；不以测试数据补生产，不自动回退 |

本机当前47个公开工具=5平台+42bus；bus九组登记49个，其中六组生产/通用38个、结构化查询与高级探索4个、默认停用测试7个。这个表记录的是编写时的检查点，不是运行健康探测。工具发布不证明源实时连通、目标时段有数、口径完整或全部生产域已覆盖。后续版本以发现、契约和实际返回为准。

bus通道通过已配置模型服务获取目录和业务数据；本机源级 `data_environment=historical_copy`，`origin/source_environment=production`仅表示真实业务来源，不表示实时生产，数据库 `local-business-copy` 标签不描述总线。不以达梦数据库、导出文件或测试量测作运行时补齐。目录由总线显式构建并在网关持久化，日常检索不重复扫描源。专用量测目前有两张2020年分表的显式映射，它们不是全部源能力或指标白名单；其它年份/对象先核对目录与查询权限，不能据此直接限定整个报告范围，也不能宣称近期或全域覆盖。

## 2. 六组职责与选择方法

六组是可组合职责，不是每次必须顺序走完的工作流。简单问题可只定位和取数；开放探索先概览，再根据证据选择深入方向。规模大时先缩小对象、时间和候选，再调用精细分析。

| 工具集 | 何时选择 | 输入依据与输出用途 |
|---|---|---|
| 目录与服务预检，8工具 | 不知道准确对象、指标、字段、可用入口或映射年份 | 从已构建目录定位原始编码与上下文，必要时显式续刷；不把登记当连通证明 |
| 量测获取与调查任务，本机15工具 | 准备、取得、读取、缩减数据，推进有界任务 | 明确源身份与窗口后生成query_ref，再得到dataset_ref；结果保留在网关 |
| 统计、基线与贡献，9工具 | 统计、对照、分组、派生和时间特征有明确业务语义 | 在兼容的时序引用上计算，结果按实际种类继续使用 |
| 事件定位，2工具 | 已知阈值/变化规则，需要定位片段和上下文 | 原时序→事件→上下文窗口，规则命中不是事故认定 |
| 历史片段匹配，2工具 | 有一个明确模板或有限候选，希望找相似与代表形态 | 限制窗口和候选预算，区分形态与绝对量级，不外推全网规律 |
| 质量核验，1工具 | 取数后、比较前或交付前核验依据 | 检查有效性、采样与缺口；不替代源质量认证或整个调查覆盖账本 |

专用统计、结构化查询和高级探索互补：时序业务语义明确时选专用工具；面向表字段的条件、关联和分组选结构化查询；需要灵活只读表达时选高级SQL入口。不要为了遵守工具层级依次试遍所有入口，也不要绕过提供方明确声明的同类访问选择策略。

## 3. 从目录定位到生产取数

### 3.1 定位时保留来源与上下文

`discover_bus_models`查看模型源、配置业务表和目录构建状态；`discover_production_measurements`查看实际量测映射、年份、指标单位及时间约定。这两类发现不扫描全部业务数据，也不证明实时在线。

`search_bus_directory`的kind区分types、tables、fields、metrics。指标需保留metric_id、适用对象与表上下文，不能只用中文名称猜编码。`search_bus_catalog`定位机构、厂站和设备，保留原始对象编码。机构可用`find_bus_organizations`查名称及直接下级，再用`get_bus_organization`准确读取；直接下级不是全部后代。

```json
{"tool":"search_bus_directory","arguments":{"source":"<发现返回的生产source>","kind":"metrics","metric_id":"<实际指标编码>","table":"<指标适用基本表>","limit":20}}
```

目录没有建立或需要更新时，显式调用`refresh_bus_directory`或`refresh_bus_catalog`，每次最多8页、每页200行，保持page_size续取。不要每页reset，不把空索引解释成业务无记录；检查索引完整性、更新时间、下一页和失败状态。表定义出现在源字典中不表示已被配置授权为可查询业务表。

准确object_id、metric_id和data_source_id必须来自总线目录或有来源的业务记录。字段没有值就保留未知，不随机填编码试探；如当前目录不能给出所需数据源标识，先在已授权且范围明确的模型记录中定位，不扩大成全表枚举。

### 3.2 准备一个最小且有判别力的切片

```json
{"tool":"prepare_production_measurement_query","arguments":{"route_id":"<发现返回的生产映射>","object_id":"<真实对象ID>","metric_id":"<真实指标编码>","data_source_id":"<真实数据源编码>","start_time":"2020-01-01T00:00:00+08:00","end_time":"2020-01-01T03:00:00+08:00"}}
```

示例日期仅演示格式，不证明该时段有数据。按已发现映射选择真实年份与窗口。准备不取源，默认单查询窗口最多7天、不跨显式年分表；整月/整季可设置split_long_range=true，见7.5节，必须带时区并分钟对齐。V00为行时间所在小时的第0分钟，V59为第59分钟；采用中国东八区工程约定。单位按具体指标定义和工程依据，不给整张多指标表统一猜单位。

检查准备返回的范围、估计上限、单位和来源指纹，再执行：

```json
{"tool":"fetch_production_measurements","arguments":{"query_ref":"<准备返回的query_ref>","page_size":24}}
```

生产fetch每页最多120条源小时记录，再展开到分钟；page_size不是分钟点数。续取须传回累计dataset_ref并保持page_size：

```json
{"tool":"fetch_production_measurements","arguments":{"query_ref":"<同一query_ref>","dataset_ref":"<上一页返回的累计dataset_ref>","page_size":24}}
```

检查next_page、metadata.complete、gaps和来源。next_page提示尚有源页，**不要给生产fetch增添page_index参数**；它由累计dataset_ref保存进度。只选择一条需要的累计分支，不把祖先和后代同时聚合。多页不保证源端事务快照一致。

### 3.3 摘要优先，按需读取

后续工具直接传引用，通常不需要把全部明细读到客户端。需要查看字段、少量异常或最终表格时：

```json
{"tool":"read_measurement_result","arguments":{"result_ref":"<dataset_ref或result_ref>","offset":0,"limit":20}}
```

按返回next_offset续读，单页limit最多500；读取已有结果不重新访问源。`select_measurement_results`可先按明确字段筛选、排序和top_k缩小结果，再读少量行。

## 4. 引用兼容：确认类型后再组合

query_ref是准备好的访问范围，plan_ref是执行计划，job_ref是任务，dataset_ref/result_ref是数据或结果位置。名字相似不表示可以互换。读取摘要中的kind、metadata.series_kind、单位、源指纹、采样步长与窗口，检查下一工具的要求。

| 结果 | 可以做什么 | 主要限制 |
|---|---|---|
| 生产dataset | 质量、概览、事件、专用统计和相似候选 | 比较和派生还要求兼容身份、单位、时间、采样；不重复累计分支 |
| 通用查询的records制品 | 分页读、网关表计算；原始源端页可显式转换时序 | 不直接喂给量测分析；convert_bus_records_to_measurements要求准确映射，派生网关records不适用 |
| 模型query原始表格响应 | 检查记录与原编码 | 不会生成可直接传给时序分析的dataset_ref |
| summarize/aggregate/周期比较的analysis | 读、筛选、展示；符合源验证时可继续表计算 | 不能当原始时序dataset再次分析 |
| align的dataset | 同类序列合并后可继续质量、统计或其它满足前提的时序计算 | 同源同指标同单位及相同窗口/步长；不是异指标关联 |
| events | 结合原时序提取窗口 | 不能作为普通量测序列 |
| 提取窗口的dataset | 样本统计、质量、查看片段；单个连续有效窗口可作匹配模板 | 当前清空start/end并标为不完整；不能直接接要求完整网格的overview、周期比较和分组计算 |
| 时间特征 | ramp为dataset，duration为events，rolling/integral为analysis | 按新指标和新单位选择后续工具，不统一当dataset |

源没有质量标记，不等于数值无效；有限数值有效也不等于业务质量合格。分页完成、样本覆盖完整和研究对象总体覆盖完整必须分别说明。

## 5. 用专用计算形成观察与对照

先对生产dataset调用`assess_measurement_quality`、`summarize_measurements`或`overview_measurements`。前三者并不要求每次全部执行；按问题选取足以判断下一步的结果。分析options、模型filters和任务steps已有结构化Schema；合法枚举、必填字段和数值范围以实际契约为准。来源、单位、网格和完整性属于数据依赖条件，工具会另行核对并返回具体缺口。

```json
{"tool":"overview_measurements","arguments":{"dataset_ref":"<原时序dataset_ref>","bucket_seconds":3600}}
```

`align_measurements`合并同源同指标同单位、窗口及步长相同的时序，返回dataset，不插值；不是负荷–温度等异指标关联。`summarize_measurements`为样本统计；sample mean不是时间加权平均。`overview_measurements`的sum不是电量。

`compare_measurements`比较对象样本统计；需要显式两个周期逐点配对时，使用`compare_measurement_periods`：

```json
{"tool":"compare_measurement_periods","arguments":{"dataset_ref":"<目标dataset_ref>","baseline_ref":"<基线dataset_ref>","options":{"baseline_offset_seconds":86400,"timezone":"Asia/Shanghai"}}}
```

目标时间=基线时间+偏移，窗口端点须匹配。固定秒偏移不是自动日历/节假日匹配；零基线百分比未知。二者不是互相替代的同名接口。

```json
{"tool":"aggregate_measurements","arguments":{"dataset_refs":["<不重叠dataset_ref>"],"options":{"group_map":{"<真实对象ID>":"<真实分组ID>"},"mapping_evidence":"<来源可核对的分组依据>","bucket_seconds":3600,"max_groups":1000}}}
```

分组默认按UTC固定时间桶；options.bucket_origin可显式给带时区起点，对齐当地午夜，桶仍是固定秒宽，不自动处理日历或夏令时。count/sum/mean/min/max为样本统计，保存极值时间及原始对象，不是积分电量；组内样本最大值也不是成员同时刻功率和的最大值。输入通常最多5万行，输出组数预算包括“组×时间桶”。分组依据由客户端明确提供，不能按名称猜组织或电气归属。

`derive_measurements`支持2至8同源同单位时序的sum/difference/ratio，显式object_map及mapping_evidence；difference和ratio仅两输入，顺序有意义。ratio输出单位1，0.8不自动变80%；不广播静态单条容量，不把零分母补0。

`decompose_measurement_change`要求明确可加、互斥的parent/children关系、依据、已知单位和完整数据，输出含残差。不能据此自动推断电气拓扑或因果。当前真实生产验收仍缺满足前提的正向样例；保护拒绝通过不等于真实贡献分析已经验收。

### 5.1 时间特征及其计算假设

`calculate_measurement_features`最多5万输入行，options支持以下模式：

| 模式 | 参数 | 语义与输出 |
|---|---|---|
| ramp | rate_period_seconds=1/60/3600 | 相邻有效点后向差分，不跨缺口；输出新单位和新指标的dataset |
| rolling | window_seconds | 尾部完整连续采样槽的统计；窗口为步长整数倍，历史不足或无效时保留无效，输出analysis |
| duration | operator、threshold、sample_semantics=left_hold | 明确有效样本代表[t,t+step)，不跨缺口，输出events和已观测持续时间 |
| integral | method=left_hold或trapezoid | 仅W/kW/MW/GW功率积分到Wh/kWh/MWh/GWh；输出analysis，不跨缺口连线 |

```json
{"tool":"calculate_measurement_features","arguments":{"dataset_refs":["<功率时序dataset_ref>"],"options":{"mode":"integral","method":"trapezoid"}}}
```

梯形法没有下个端点的最后一槽未知；left_hold与trapezoid覆盖和假设不同，不能只比较总量。已观测越限时长不等于完整事件总时长，注意截尾标志。计算不刷新源数据，也不能消除源端质量缺口。

## 6. 从事件到历史匹配

```json
{"tool":"detect_measurement_events","arguments":{"dataset_ref":"<原时序dataset_ref>","options":{"type":"change","threshold":100,"min_points":2}}}
```

阈值100仅作参数示例，业务阈值须根据输入单位和任务确认。threshold检测value≥阈值；change检测相邻值差的绝对值≥阈值；deviation检测偏离对象样本均值；flatline检测相邻差≤阈值；missing依赖已知采样网格。min_points是连续命中点数，不能直接解释为持续秒数；需要保持假设下的持续时间，用duration特征。

先读事件，再按实际字段筛选一个对象的一条事件，结合原dataset提取窗口。提取多个事件可能得到不连续片段，不得直接当单个连续模板。

```json
{"tool":"extract_measurement_windows","arguments":{"dataset_ref":"<原时序dataset_ref>","event_ref":"<已选单个事件的结果引用>","before_seconds":0,"after_seconds":0}}
```

只有确认输出恰为一对象、N个连续有效点后，才将它作为`find_similar_windows`的dataset_ref，候选由另一个准确范围的时序引用提供：

```json
{"tool":"find_similar_windows","arguments":{"dataset_ref":"<已核验的单窗口dataset_ref>","candidate_ref":"<有限历史候选dataset_ref>","options":{"window_points":60,"mode":"shape","top_k":10}}}
```

示例N=60须与真实模板点数一致；不因为示例写60就剪拼成60点。shape标准化后比形态，absolute保留量级；RMS距离不代表因果或业务等价。top_k最多100，工作量上限200万，先缩候选，不能对全网长序列暴力比对。

`profile_measurement_patterns`用于有限候选的代表模式。明确window_points、stride、mode、radius和候选/工作量/代表数预算；截断范围必须记录。代表样本不是总体聚类或全网模式发现。当前窗口独立选择能力仍有限，不能在客户端指导中承诺所有事件→匹配路径自动畅通。

## 7. 长程执行：分片、检查点与恢复

### 7.1 已有数据上的小型组合计划

```json
{"tool":"prepare_measurement_analysis","arguments":{"steps":[{"id":"quality","operation":"quality","inputs":["<原时序dataset_ref>"],"options":{}},{"id":"overview","operation":"overview","inputs":["<同一原时序dataset_ref>"],"options":{"bucket_seconds":3600}}]}}
```

最多20步；步骤包含id、operation、inputs和options。inputs可用真实引用或`$前序步骤id`，仅当该前序输出类型满足下一操作要求。准备仅校验引用、操作和结构，数据依赖语义仍在执行时核对；不要一次预设含未知事件长度或未知候选数量的长链。

普通组合计划只计算已存数据，不进行源调用。操作名为登记的分析operation，不是任意工具名或代码。根据中间证据调整分支时，可先直接调用和读取小结果，再准备下一段计划。

### 7.2 大输入优先检查点计算

已有不重叠时序制品可用`prepare_measurement_aggregation(dataset_refs=...)`；已准备的准确生产查询可用`query_refs`路径，由网关分片取源和聚合，避免客户端收齐明细再编程：

```json
{"tool":"prepare_measurement_aggregation","arguments":{"query_refs":["<准确生产query_ref>"],"options":{"group_map":{"<真实对象ID>":"<真实分组ID>"},"mapping_evidence":"<可核对的分组依据>","bucket_seconds":3600},"max_total_rows":100000,"max_source_requests":32}}
```

dataset_refs与query_refs二选一，最多128输入、最多100万总行；每任务仅同源同指标同单位兼容输入。源请求预算最多128，生产路径会再拆成最多24小时片，不能按输入引用数直接计源请求。已有数据的普通统计超过5万行时优先用该路径，不默认上调单请求上限。100万是上限，不是性能承诺或进程内存保证。

`prepare_measurement_features`对最多128个不重叠已存时序制品执行时间特征检查点计算，最多100万行，不能直接传生产query_ref。保持同源、指标、单位、步长和分片顺序，不重叠窗口。跨分片延续缓冲，但缺口会打断。

### 7.3 所有任务都须显式推进

```json
{"tool":"start_measurement_analysis","arguments":{"plan_ref":"<分析/聚合/特征prepare返回的plan_ref，不是探索计划>"}}
```

```json
{"tool":"advance_measurement_analysis","arguments":{"job_ref":"<start返回的job_ref>","max_steps":1}}
```

每次1至4步。读取`data.state`、next_step、outputs和error后决定是否继续；外层status=ok可能仅说明读取/推进调用成功，任务本身仍可能failed。`get_measurement_analysis_job`读取不会推进，start也不会让任务自行后台完成。

succeeded、failed、cancelled为终态。进程中断后死亡所有者的running会标为interrupted，保留已提交进度；恢复须重新核对契约、源指纹、引用和预算后显式推进或取消。不要把本地计算断点恢复当作源访问可以无条件重试。

聚合任务成功时读outputs.aggregate；特征任务的outputs.features是结果页索引，索引里的result_ref才是每片明细，outputs.summary是摘要。不要把索引当明细，不把累计摘要逐页相加。取消禁止后续步骤，不保证打断已执行中的单步或远端调用，已存结果可继续查看。

### 7.4 生产多查询的预算与执行账本（本机已部署）

先准备准确生产query_refs，再规划预算，不按分钟分辨率猜测超限：

```json
{"tool":"plan_production_measurement_exploration","arguments":{"query_refs":["<准确生产query_ref1>","<准确生产query_ref2>"],"budget":{"page_size":24,"max_source_attempts":16,"max_estimated_points":1000000}}}
```

规划不访问源，返回production_exploration_plan的plan_ref、expected_grid_points（查询窗口内分钟网格）、estimated_source_slot_reads（包围小时的槽位上界）及estimated_source_requests。预算不足时诊断给出具体估算和上限，再缩小对象/窗口或调整合法分页；page_size增大只减少请求次数，不保证减少源扫描。重复语义范围拒绝，不同重叠窗口按各查询分别计预算并标明重叠，不能当总体去重覆盖。

```json
{"tool":"fetch_production_measurements","arguments":{"query_ref":"<计划中的query_ref>","exploration_ref":"<探索plan_ref>","page_size":24}}
```

显式传exploration_ref并保持计划page_size，多个查询才共享该计划max_source_attempts。源调用前持久记录尝试，同query/page不重复发送；失败/未知不自动返还额度。完整已存dataset可在相同查询、page_size下复用，不访问源、不消耗尝试槽位。续取仍传最新累计dataset_ref。该限制只覆盖关联的生产fetch，不是所有SQL、聚合任务或整个研究的全局配额；不传exploration_ref的旧调用保持兼容。

```json
{"tool":"read_production_measurement_coverage","arguments":{"plan_ref":"<探索plan_ref>"}}
```

读取不访问源，默认每query最新已提交或复用数据；可显式dataset_refs，每query只选一个累计分支。区分not_requested_in_plan、pending_or_interrupted、failed、partial、completed_empty、completed_with_gaps及completed；分别报告页完成、有效网格覆盖、剩余额度、已存引用与失败诊断。本计划未执行不等于其他地方从未访问；采样完整也不证明单位/源质量已认证。结果跨源多次请求，不承诺事务快照。

探索plan_ref不是分析任务plan，不能传start_measurement_analysis。配置映射变更后旧账本仍可读取，但mapping_current=false的查询不能继续按旧映射取源。不要用停用测试组的旧规划入口冒充生产支持。

### 7.5 整月、整季范围不受单查询七天限制

`prepare_production_measurement_query(..., split_long_range=true)`接受同一明确年分表内最多366天，返回不重叠、半开且单片最多七天的 `query_refs`，没有单一 `query_ref`。先准备，再把列表交生产探索计划核算fetch预算，或交检查点聚合核算日片源请求预算。

例如 `[2020-06-01T00:00:00+08:00,2020-09-01T00:00:00+08:00)` 共92天，单对象单指标得到14个查询引用、132480个分钟槽；源聚合进一步分为92个日片。负荷、备用、温度分别规划，不能混成一个同口径任务。特征任务先取各片dataset，再显式start/advance，已有跨片状态支持持续时长、积分、滚动和爬坡；缺口打断，不简单相加局部最长时长或平均局部均值。

超过128次源请求/100万行须按明确不重叠范围分任务；跨任务没有通用的持续时间状态合并工具。跨年选择已配置对应年表分别准备，不自动猜表；不同路由的来源指纹不同，不能承诺直接做跨年周期比较。通用历史表查询仍有单窗七天及返回行数限制，由客户端显式分窗，不能用LIMIT冒充扫描预算。

## 8. 自主查询及源端/网关计算选择

`prepare_bus_query`→`execute_bus_query`提供结构化条件、关联、分组和排序；`prepare_bus_readonly_sql`→`execute_bus_readonly_sql`提供受控只读SQL。它们与专用统计共享“范围有界、准备后执行、结果留网关”的原则，结果为records，不自动带上量测时序语义。

tables将逻辑表名映射到已授权源表，或`artifact:<result_ref>`；多个保存页可按契约用引用列表绑定。源表和制品不能混作一次执行的位置。先查源字段、策略与当前Schema，不用猜表名或随意枚举字段。

```json
{"tool":"prepare_bus_readonly_sql","arguments":{"source":"<生产source>","sql":"SELECT object_id, COUNT(*) AS n, AVG(value) AS mean_value FROM samples WHERE valid = 1 AND value IS NOT NULL GROUP BY object_id","tables":{"samples":"artifact:<已保存且来源匹配的时序引用>"},"max_rows":100,"execution":"gateway"}}
```

这是在网关读取已有有界制品并计算，不直连源数据库。字段须以实际制品为准，制品不完整时只能得到所选范围统计，不能解释为总体；多页绑定不能重复累计祖先/后代。

源端准备使用允许的表和完整字段目录；历史量测大表须限定对象、指标、数据源和时间。单查询最多5000结果行、源请求预算最多20秒；源端每页最多200行，按返回next_page保持page_size执行。网关制品查询执行一次，随后用read_measurement_result分页，不对同一结果反复执行SQL来翻页。

源端已小范围验证投影、聚合、受限关联、子查询和窗口；总线拒绝WITH/CTE，可改嵌套SELECT，或先保存有界投影再在网关执行WITH。网关可复用共享只读SQL引擎，不表示源总线支持同一语法和执行计划。

**选择看实际成本，而非执行位置名称。** 源端聚合不保证比网关快，LIMIT只限制返回结果，不证明少扫描；源索引、执行计划和内部优化没有依据时为未知。`execution=auto`仅按绑定选择位置，不是自动成本优化器。已有小制品优先复用，宽表、大窗口和复杂关联先缩小投影/范围；不要把大批明细下载到客户端现写代码。

### 8.1 从已保存源端记录显式进入时序分析

`convert_bus_records_to_measurements(result_refs=[...], mapping={...})`要求准确source、对象/指标/数据源字段及取值、时间字段、IANA时区、窗口、步长、单位及依据。`value_fields`声明列名到行时间的秒偏移：长表可用单值列偏移0；已核验的小时宽表可显式给V00..V59的0..3540秒偏移，不能据例子猜其它表布局。

字段映射使用实际返回的columns名称，不能假定源字段的大小写或别名原样保留。只消费保存的原始源端records页，最多128个引用、5万展开记录和5万请求网格，不再取源。核对来源指纹、分页序号/大小/计数、截断、身份、重复与缺测；不全或无效保留缺口，不补零。派生网关records不适用。转换后的dataset可接质量、统计、事件和检查点特征；单次预算不足时分窗转换。此入口补齐通用取数与时序计算的桥梁，不自动验证业务单位，也不证明真实覆盖。

## 9. 失败诊断、预算与证据账本

读取`gaps[].reason/message/scope`，提供方有增强诊断时同时读取`provenance.execution_diagnostics`：失败阶段、是否访问源、源状态、原错误码/消息、已知预算与耗时、结果状态和可复用引用、recommendations及retry_policy。未提供字段是未知，不自行填成功或已取消；保留返回的request_id供日志定位。

| 失败类型 | 下一步 |
|---|---|
| 参数、字段、引用或范围预检失败 | 读当前契约/目录与准确错误，修正后重新准备；不猜一批编码轮流尝试 |
| transport_phase=connect的连接失败/超时 | 请求未发送，检查source_endpoint、路由/VPN和服务监听；恢复连通后再显式调用，修改业务条件不能修复网络 |
| 已发送后的等待超时或查询超预算 | 查看request_sent/remote_execution_possible；源端结果可能未知。核对预算，再缩范围、分片或复用有界制品，不原样盲重试 |
| 源业务拒绝 | 按源错误码/消息核对表、字段、语法及执行位置；失败不表示无记录 |
| 连接、协议或内部错误 | 保留诊断交定位；不通过随意改变业务条件掩盖错误，不换测试源 |
| 部分成功或任务失败 | 保留已完成引用与具体失败步，核对剩余预算和重复风险，再决定新计划或续进 |

传输层区分connect、send、receive阶段。连接未建立时明确request_sent=false；发送中断时可能已部分发送，request_sent可为null；等待响应超时时标为源端结果未知。提供elapsed_ms、timeout_seconds、source_endpoint及修改建议。源超时不证明远端已取消，result_state=unknown不表示没有执行或没有结果。只有明确保存且返回的部分结果引用才可复用。输入不符合Schema时，MCP直接拒绝并说明参数路径与合法契约，本调用未执行；源端及适配器执行错误返回结构化诊断。成功结果的provenance.next_actions提供经网关核对的已发布工具和参数；只有当前状态存在明确下一步时才给出建议，客户端按自己的任务决定是否采用。

每个阶段保存紧凑账本：目标与可证伪判断、所选对象/指标/时窗、provider与源指纹、查询/制品/任务引用、契约及算法版本、完整性/单位/质量、已消耗与剩余预算、下一项最有判别力的取数及停止条件。保存可审计决策和证据，不要求暴露模型内部推理链。

没有具体问题时先用小而多样的有限切片建立概览，再针对代表形态、变化和异常选择对照，优先能区分解释的新增证据。不要在预算不明时全域铺开；缩减候选保留未覆盖范围，不能把样本观察写成全网结论。交付区分事实、关联线索、未验证解释和数据缺口。

## 10. 当前缺口与验收要求

当前已提供结构化分析选项、任务步骤、核心返回导航字段和执行诊断；provenance.next_actions会解析为当前已发布名字空间并验证参数。生产探索账本已在本机提供；records→时序显式适配、同年长范围准备已实现并在本机发布；后续缺口仍包括独立单窗口选择、全局研究预算、自动视角推荐与实测成本优化。它们不会改变本文当前可用的生产取数、分析、检查点及自主查询路径；客户端不可调用未发现的未来入口。

内网离线时，客户端连接、发现、契约分段、预算规划仍可验证。持有自己任务的有效旧引用时可复用缓存，不伪造/枚举引用；没有引用就先做规划与故障处理，不把源连接失败当业务无记录。本机已实测源超时等待期间另一客户端仍能发现与读缓存；详见[离线连接与失效验收](../releases/2026-11-07-local-offline-contract-validation.md)。

客户端验收应只凭发现与契约，联网后完成生产小切片→质量→概览、有限事件→已核验单窗口→匹配、明确周期对照、检查点聚合与恢复、一次失败后的诊断修正。真实生产贡献分解仍需满足可加父子关系的正向样例。合成算法测试、真实源小范围调用、完整客户端研究任务及全源性能验收不能互相替代。

以下旧审查记录仅用于设计追溯，已实现/未实现状态以本文及2026-11-08覆盖核查为准。此前六组设计审查、调整优先级和实现依据见[六组可用性审查](服务总线六组工具设计与智能体可用性审查-2026-11-07.md)。生产取数映射与约定见[生产量测按需读取与源隔离](生产量测按需读取与源隔离.md)，目录刷新和机构导航见[模型数据与本地目录](服务总线模型数据与本地目录.md)，上一版本真实公开工具回归见[实测报告](网关生产总线工具实测-2026-11-07.md)。工具完整清单按当前注册生成于本文附录，实际可调用集合仍以发现为准。

重组前渐进补充稿保存在[历史稿](history/Capstone服务总线调查工具与长程执行指南-重组前历史稿.md)，仅用于追溯，包含旧测试调用，不作为当前接入路径。

### 10.1 调查设计的当前覆盖

| 设计思路 | 当前状态 | 尚需核验或补齐 |
|---|---|---|
| 目录定位、准确身份及有界取数 | 已实现 | 每个对象/指标/窗口的真实可访问性仍须取数验证 |
| 引用组合、显式记录转时序 | 已实现 | 仅满足类型和语义前提可串接，不自动猜单位/槽位 |
| 整月整季、覆盖账本与检查点恢复 | 已实现 | 各指标独立预算；跨任务连续状态合并及跨年路由兼容有限 |
| 渐进契约发现与版本绑定 | 已实现且参考客户端验证 | Capstone实际适配器与完整研究任务尚待联合验收 |
| 全局研究预算、独立单窗口选择、自动视角/成本优化 | 未实现 | 当前只能使用已发现入口及明确预算，不承诺自动补齐 |
| 全域真实业务报告 | 未验收 | 不能以工具发布、合成回归或旧源样本代替逐章节证据 |

## 附录：本机当前登记的工具清单

按当前九份bus默认契约生成，共49登记工具；其中测试7默认关闭。本机公开42个bus工具。66同版，63未切换，实际以发现结果为准。

### 目录与服务预检（8工具）

| 内部短名 | 关键语义 |
|---|---|
| `discover_bus_models` | 查看源配置与索引状态；origin=production仅指真实业务来源，data_environment按源声明当前连接为historical_copy历史副本、live_production或unknown，不沿用另一provider的数据库标签。不探测实时连通，live_data_verified=false仅指本次未验证；发现不是全源数据覆盖证明。
| `search_bus_catalog` | 定位模型对象并保留原始编码、来源和目录完整性；synchronization说明目录上次成功对齐、过期及任务状态，不代表业务数据实时性。missing_translation_fields表示只保留原编码，不能当译名；目录空与业务无记录不同。
| `refresh_bus_catalog` | 每次最多8页、每页200行；reset会开始新一代索引，不要每页reset。失败保留旧完整目录；周期同步、暂停与恢复在服务总线目录管理页配置。
| `find_bus_organizations` | 本地目录按parent_id查直接下级，不能把直接下级当全部后代；先核对索引完整性。
| `get_bus_organization` | 按真实机构编码直取，可能再读取上级；下级使用find_bus_organizations，不扫全源。
| `refresh_bus_directory` | 每次最多8页、每页200行；保持page_size续取，检查完整性后停止。实例可配置周期目录同步；失败需复核恢复，不将旧快照标成最新。
| `search_bus_directory` | kind区分types/tables/fields/metrics；tables返回表策略许可、模型绑定及声明年分区，query_policy只描述配置，不证明当前授权/源连通/数据覆盖。指标保留表和对象上下文，不猜编码。
| `discover_production_measurements` | 仅列已配置专用时序适配映射，不是全部生产数据或指标清单；metric_units是单位解释登记，不是指标白名单。未覆盖年份、对象或指标先检索目录并核对字段、语义与源策略，可用prepare_bus_query或prepare_bus_readonly_sql准备有界查询；目录存在不保证数据存在或可访问。通用查询返回records，不能直接接时序分析；先用convert_bus_records_to_measurements显式核验映射后转换dataset。live_data_verified=false仅表示本次发现未验证在线取数，不表示从未成功。报告按章节核验实际覆盖，不因路由缺失直接判定整章不可分析。
| `discover_production_measurement_keys` | 对已知准确对象、已配置路由和最多一小时窗口，单次投影发现真实metric_id/data_source_id及样本行时间，返回prepare条件；最多20行、一次请求、5秒/64KiB，不取值、不重试。结果保存为production_keys，下一prepare可传key_ref校验并关联证据。截断和空范围仅描述当前查询，不证明数值/整季覆盖。

### 量测获取与调查任务（15工具）

| 内部短名 | 关键语义 |
|---|---|
| `prepare_measurement_features` | 对最多128个不重叠已存时序制品准备检查点任务，最多100万行；先取源，不能直接传生产query_ref。
| `prepare_measurement_aggregation` | dataset_refs与query_refs二选一；options.bucket_origin可明确当地午夜对齐固定桶。最多128输入、100万行；每任务仅同源同指标同单位兼容输入，不把负荷/备用/温度混成一个任务。query_refs可用准确生产查询并有max_source_requests预算；生产源会再拆成最多24小时片，92天单指标约92次源请求，不是14次；分片在网关取数与聚合，不下载到客户端。
| `read_measurement_result` | 接受保存的result_ref或dataset_ref，offset/limit分页；不重新执行源查询。先看摘要与metadata，再决定是否读取原始行。
| `select_measurement_results` | 在已有制品中按field/op/value筛选、排序和top_k，保存新引用；这是结果缩减，不会补取缺失源记录。
| `prepare_measurement_analysis` | steps含id/operation/inputs/options；inputs可用真实引用或$前序id，禁止前向和循环引用。最多20步；预检仅验证结构和引用，数据语义在执行时检查。
| `start_measurement_analysis` | 使用prepare返回的plan_ref创建job_ref，不自动推进。
| `advance_measurement_analysis` | 每次1至4步；检查state、错误和输出，只有未终结任务才继续。已失败不表示可原样重启。
| `get_measurement_analysis_job` | 用job_ref读取进度和已存输出；读取不会推进任务，不用轮询等待一个尚未advance的任务完成。
| `cancel_measurement_analysis` | 禁止后续步骤，保留已存结果；不保证中止已在执行的单步或远端调用。
| `query_bus_model_records` | 模型记录表格接口，filters仅eq，每页最多200行；返回原编码与显示值。cell_decoding.code_only_fields标记缺译名单元格，仅保留原编码，不猜名称；不产生可直接传给时序分析的dataset_ref。
| `prepare_production_measurement_query` | 准确ID来自源目录或源记录，显式给metric_id/data_source_id和带时区时间窗；默认单查询最多7天；split_long_range=true接受同年最多366天，自动生成不重叠query_refs。七天是单次查询上限，不是整季分析上限。必须先prepare取得query_refs，再plan探索；不同指标分别规划，跨年分别指定已配置对应年表；不取源。
| `fetch_production_measurements` | 可选exploration_ref关联生产探索计划并保持其page_size，先记尝试再取源；同页失败/未知不重试，余额与账本可查。query_ref来自生产prepare；page_size最多120源小时行。传回累计dataset_ref且保持page_size续取；只用所需最新累计分支，不把祖先页重复聚合。
| `plan_production_measurement_exploration` | 只规划准确生产query_refs；budget明确page_size、max_source_attempts和max_estimated_points，估算源小时桶、分钟网格和源请求。plan_ref是production_exploration_plan，不能传start_measurement_analysis；关联fetch用exploration_ref，共享尝试额度，失败/未知不返还，不是全局任务配额。
| `read_production_measurement_coverage` | 不取源，读取当前生产计划的持久尝试账本。默认每query最新成功累计分支，或显式每query最多一个dataset_ref；报告本计划未执行、进行/中断未知、失败、部分、空结果与完整缺测。页完成和网格覆盖分开，不把未提供证据当源无记录。
| `convert_bus_records_to_measurements` | 原始源端records经显式字段/槽位/时间/单位/身份映射转换dataset；不是自动推断。最多128页、5万点；分页不全/截断/缺测保留缺口；不访问源、不补零。所得dataset可接质量、统计与检查点特征。

### 统计、基线与贡献（9工具）

| 内部短名 | 关键语义 |
|---|---|
| `calculate_measurement_features` | 总输入最多5万行；ramp输出dataset，duration输出events，rolling/integral输出analysis，不能仅因都有result_ref就任意串接。更大已有输入用prepare_measurement_features。
| `derive_measurements` | 2至8同源同单位时序，显式object_map及依据；difference/ratio依输入顺序。输出可派生时序，先看新指标与单位，零除不补0。
| `aggregate_measurements` | 最多5万输入行；group_map与mapping_evidence由调用者提供，默认UTC固定桶；bucket_origin可声明带时区起点对齐当地午夜，仍为固定秒宽而非自动日历。sum是样本值之和，不是电量；输出analysis不是dataset。更大输入改检查点聚合。
| `compare_measurement_periods` | 显式baseline_offset_seconds和IANA时区，按固定秒偏移逐点配对；不是自动日历同比/节假日匹配，零基线百分比未知。
| `align_measurements` | 对同源同指标同单位、相同窗口及步长的时序按对象/时间合并，不插值，输出dataset。这是同类序列合并，不是负荷与温度等异指标关联。异指标可用各自保存结果做显式表查询关联，不能伪称算过相关性。
| `summarize_measurements` | 单数据集按对象做样本统计，mean不是时间加权平均；先检查窗口、采样和缺口。
| `overview_measurements` | 按显式bucket_seconds观察有限时序；样本sum不是电量，桶界与覆盖按返回元数据解释。
| `compare_measurements` | 按对象比较样本统计，不是逐点同比；不等窗口/采样会有警告，需要逐点周期比较时用compare_measurement_periods。options仅空对象。
| `decompose_measurement_change` | 必须明确parent/children互斥可加、relationship_evidence及已知单位、完整网格；保留残差，不自动推断拓扑或因果。当前真实生产贡献分解仅保护拒绝路径验收，正向样例尚缺。

### 事件定位（2工具）

| 内部短名 | 关键语义 |
|---|---|
| `detect_measurement_events` | threshold为value>=threshold；change为相邻差绝对值>=threshold；deviation为偏离对象样本均值>=threshold；flatline为相邻差<=threshold；missing依已知采样网格。min_points为连续命中点数，不直接等于持续秒数。
| `extract_measurement_windows` | dataset_ref为原时序，event_ref为事件制品；before/after_seconds截取上下文，结果为dataset窗口时序，保留原始时间与质量，可继续样本统计或质量检查；可能由多个不连续窗口组成，不能直接声称完整覆盖。要求规则网格及明确起止的概览/聚合/周期工具需先核对输入，不是所有后续分析均禁止。

### 历史片段匹配（2工具）

| 内部短名 | 关键语义 |
|---|---|
| `find_similar_windows` | query dataset_ref须是一对象的完整有效窗口；candidate_ref是明确候选时序，window_points>=2，top_k<=100，工作量上限200万。先用事件提窗或选小候选，不做全网暴力比对。
| `profile_measurement_patterns` | 有限候选窗口代表模式，显式window_points/stride/radius；max_candidates/max_work/max_representatives控制成本，未采纳候选不代表无模式。

### 质量核验（1工具）

| 内部短名 | 关键语义 |
|---|---|
| `assess_measurement_quality` | 检查已有时序有效性、采样和缺口，不调用源补数；未知周期不推导覆盖率，质量结果不能作为原始dataset再分析。options仅空对象。

### 结构化查询（2工具）

| 内部短名 | 关键语义 |
|---|---|
| `prepare_bus_query` | tables绑定源表或artifact:<ref>/页引用列表，query显式字段/条件/分组/关联；auto按绑定选执行位置，不是自动性能优化器。
| `execute_bus_query` | 源端按next_page/page_index保持page_size续取；网关只执行一次后read_measurement_result分页。返回records制品，不自动转时序dataset，不能直接接量测统计。

### 高级数据探索（2工具）

| 内部短名 | 关键语义 |
|---|---|
| `prepare_bus_readonly_sql` | 值用命名参数；源表必须在策略允许范围且字段已登记，历史量测必须限定对象/指标/数据源/时间。auto按绑定选位置，不会探测或比较源网关成本。
| `execute_bus_readonly_sql` | 与结构化查询共用只读执行、预算和制品；源端失败先读diagnostics，不能用提高LIMIT或反复执行同一SQL解决扫描超时。返回records不是时序dataset。

### 原量测测试源（默认停用）（7工具）

| 内部短名 | 关键语义 |
|---|---|
| `query_measurement_history` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `query_measurement_batch` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `prepare_measurement_query` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `fetch_measurements` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `plan_measurement_exploration` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `read_measurement_exploration_coverage` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。
| `discover_measurement_services` | 仅适用于显式开启的研发测试通道；保留来源、分页状态和原始错误，不混生产。

连接故障后的覆盖指引：`blocked_by_recorded_connection_failure=true`只表示当前计划记录过端点连接失败，不是实时健康检查。先恢复连通，不换业务参数盲试；新成功源访问可解除记录影响，缓存读取不能证明恢复。标记不修改开关，也不强制阻止恢复后的显式调用。

### 有界量测键发现与策略解释（2026-11-08）

已知目录中的准确对象后，用 `discover_production_measurement_keys` 在明确路由和不超过一小时窗口内发现指标/数据源键。仅一次源请求，最多20行、5秒、64KiB，不读量测值，不自动续页或失败重试。返回的 `prepare_arguments` 配合 `key_ref` 进入生产准备，保存可核验谱系。键存在不证明数值有效、整季覆盖或单位已确认；截断时缩小明确范围，不能宣称发现全部指标。

`search_bus_directory` 返回本实例表查询策略、模型绑定和分区年份；允许访问不表示源授权/在线/有数据。目录未映射指标仍可有界查询并显式转换，不以两条专用路由认定只有两个指标。

### 目录维护与全景探索（2026-11-08）

[全景核查](生产服务总线全景探索与数据视图验收-2026-11-08.md)已遍历源定义及当前业务家族，不能再用两个专用路由代表全部生产数据。目录搜索返回synchronization，说明目录上次对齐/过期/构建/失败，与历史业务观测时间分开。实例可按源配置周期目录维护，分析计划仍显式advance；两者不是同一执行机制。工作台独立“服务总线目录”提供完整浏览、关联和维护，首页是简要统计。新一代未完成时旧完整目录可查，失败不原样自动重试，缺译名单元格保留源code。实际发行与66策略见[发布记录](../releases/2026-11-08-bus-directory.md)。

### 当前总线查询范围

网关当前不设置表级白名单或黑名单；不需要逐表开通。目录用于查表/字段/结构，不是授权名单。当前源端实际响应决定记录是否可读；只读、字段参数校验及扫描/时间/行数/超时预算仍适用。旧allowed_tables不再作为执行门槛，实例已清理。表目录返回access.query_configured只说明源查询连接配置，不表示逐表授权或覆盖；不再返回table_policy_allowed。不要因为缺15张对象绑定或旧21表名单而否定其它表的查询。


## 自描述归属

本文业务指导仅适用于服务总线provider。网关公共说明不定义总线或数据库业务流程。客户端读取网关公共规则与当前可见provider的self_description，并按工具契约执行；不得将本provider规则扩展到其他provider。统一接入规范见[Provider自描述边界](provider-self-description.md)。
