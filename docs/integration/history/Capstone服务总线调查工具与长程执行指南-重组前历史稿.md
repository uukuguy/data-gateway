# 历史稿：不作为当前接入指引

此文件保存2026-11-07重组前的渐进补充说明，包含旧测试通道和历史能力状态。当前接入请使用[正式指南](../Capstone服务总线调查工具与长程执行指南.md)，不得据此启用测试源或推断生产覆盖。

# Capstone 服务总线调查工具与长程执行指南

## 从实际工具契约开始

已按六组职责逐项复核；结论、引用兼容矩阵、成本选择和待补能力见[六组工具设计与智能体可用性审查](../服务总线六组工具设计与智能体可用性审查-2026-11-07.md)。本轮注册文件为各工具补充`contract.usage`，客户端读取`describe_gateway_contract(tool_name=实际完整工具名)`可获得使用目的、输入输出衔接限制、预算及失败处理。此次契约增强尚未部署；实例以实际返回为准。

生产records制品不能直接当量测dataset，分析结果也不能因有result_ref就任意传给下一工具。六组业务入口与自主查询互补，不要求逐级尝试所有工具。源端/网关执行选择先核对绑定、口径、范围和已知成本；auto当前不是自动性能优化器。

## 默认发布范围

生产与通用能力保持六组34个工具。“原量测测试源”独立成第七组，7个旧接口工具默认停用，不进入客户端tools/list和discover_gateway。以下旧测试接口的调用仅适用于显式启用源并开通该测试工具集的环境；默认客户端按生产路径执行，不需要识别或选择测试入口。

指标检索用search_bus_directory(kind="metrics",metric_id="源编码",table="对象基本表")，取得名称、说明、对象上下文及工程单位建议。指标清单完整缓存976条；不是每次调用扫描总线。

## 当前默认入口：独立生产通道

bus provider默认只启用生产源，旧研发测试量测关闭。先用discover_production_measurements，随后prepare_production_measurement_query → fetch_production_measurements → dataset_ref → 公共分析工具。原query_measurement_history/prepare_measurement_query/fetch_measurements等仅用于显式开启的测试通道，不是默认生产取数入口；以下涉及旧四量测接口的操作仅作该可选通道参考。

生产量测暂按两张2020年历史分表接入。V00起第0分钟、时区中国东八区按工程约定采用；两个已识别指标采用MW，unit_basis记录工程判断依据。源质量标记未提供只作元信息；真正存在歧义或数据缺失才保留缺口。完整参数、分页约束、配置和证据见[生产量测按需读取与源隔离](../生产量测按需读取与源隔离.md)。目录依旧通过总线建立，无数据库或导出数据回退。

目录定位和结构化查询可作为网关普通提供方工具集组合使用，统一从主网关发现并调用；业务使用方式见[目录与结构化查询工具集使用指引](../Capstone目录与结构化查询工具集使用指引.md)。先按契约核对跨提供方对象身份、来源和时间口径，不根据后端部署方式选择工具。

本指南面向将 Capstone 与 `epri-service-bus` provider 组合的实现者。先通过实际接入的 MCP 工具发现和 schema 确认名称、参数与可用性；部署环境可能有不同的发布配置。这里的示例是调用参数对象，不包含 MCP 客户端外层协议。`<...>` 均为占位符，须替换为已确认的真实值；示例不是已运行的真实业务结果。原24工具基线已部署至本地、内网联调和三区研发，并完成当时研发测试总线的小范围取数与组合验证，这不是生产数据验收；服务端组合计算及query_refs源分片聚合已更新本机联调，内网实例尚未同步（本机2026-11-07版本见发行记录）。合成测试、真实源小范围验证和完整智能体任务是不同验收层级，不能相互替代。

生产模型和快捷目录及机构导航的6个工具、独立配置、原编码/显示值及刷新续取规则见[服务总线模型数据与本地目录](../服务总线模型数据与本地目录.md)。模型与测试量测源独立：搜索目录不扫描源，任务不得自动混用两边对象/时序。当前新模型能力已通过63隔离候选验收并部署本机联调，63/66运行实例尚未升级；以下历史部署说明不覆盖这些新增工具。

## 客户端入口与引用流

迎峰度夏等研究由智能体组织，总线 provider 提供可组合的数据操作原语。先选定 `epri-service-bus` 和授权连接，使用已确认的准确对象、指标与来源标识；未知标识可通过已授权目录工具集解析，再调用总线工具获取时序。结构化查询工具集按其用途与授权选用；发现数据库工具不意味着可以将任务转到 `offline-dameng`。每次读取结果核对 `source_fingerprint` 与预期 provider、连接环境；不匹配时停止使用该证据并检查配置，不静默换源。

引用按用途区分：`query_ref` 是静态准备的源请求；`dataset_ref` 是获取或转换后的数据；`result_ref` 是分析结果。探索 `plan_ref` 仅用于估算及覆盖检查；分析 `plan_ref` 用于创建 `job_ref` 并显式推进，两类计划不能互换。引用绑定实例和来源环境，保存最新累计数据引用及父引用。多对象、多指标、多窗由客户端拆成有界请求；需要关联、滚动统计或逐点变换时参见 [工具层能力评估](../../architecture/服务总线工具层能力评估与演进.md)，不要将客户端计算描述为已有工具。

## 运行边界与工具

准确对象与指标标识可以来自已确认请求或已授权目录工具集；总线取数没有强制的目录/结构化查询调用前置。当前已验证总线模型服务可提供对象清单及部分关系，bus provider提供持久化目录查询；完整元数据字典尚未开放，不能视为完整替代全部目录工具。总线不可用时不自动切换数据库或其他数据源。服务发现返回的能力及 schema 是当前调用依据；静态准备成功不等于源已连接。`source_fingerprint` 绑定 provider 和连接环境，引用保存在实例本地，换实例或配置后不保证可用。引用并非逐用户授权令牌：同一 provider 命名空间中的引用以受信任实例为边界，接入方必须自行实施用户授权、隔离与引用保护。

41 个工具按六组使用（服务端组合运算与时间特征的示例见文末）：

| 组 | 工具 |
|---|---|
| 目录与服务预检 | `discover_measurement_services`、`discover_bus_models`、`search_bus_catalog`、`refresh_bus_catalog`、`find_bus_organizations`、`get_bus_organization` |
| 数据获取与整理、公共控制 | `query_bus_model_records`, `prepare_measurement_aggregation`, `prepare_measurement_features`, `query_measurement_history`, `query_measurement_batch`, `prepare_measurement_query`, `fetch_measurements`, `read_measurement_result`, `plan_measurement_exploration`, `read_measurement_exploration_coverage`, `select_measurement_results`, `prepare_measurement_analysis`, `start_measurement_analysis`, `advance_measurement_analysis`, `get_measurement_analysis_job`, `cancel_measurement_analysis` |
| 统计基线贡献 | `calculate_measurement_features`, `derive_measurements`, `aggregate_measurements`, `compare_measurement_periods`, `align_measurements`, `summarize_measurements`, `overview_measurements`, `compare_measurements`, `decompose_measurement_change` |
| 事件定位 | `detect_measurement_events`, `extract_measurement_windows` |
| 历史匹配 | `find_similar_windows`, `profile_measurement_patterns` |
| 质量核验 | `assess_measurement_quality` |

## 成本优先的探索调用

先用已确认标识或已授权目录工具集确认有限对象、指标与时间切片，逐个调用 `prepare_measurement_query` 保存明确请求；不可假设总线支持通配对象、任意数据库过滤或 GROUP BY。研究背景和设计依据见 [BI 实践与服务总线探索设计](../../research/2026-11-06-BI实践与服务总线探索设计.md)。

- `plan_measurement_exploration`：`{"query_refs":["<query_ref_1>","<query_ref_2>"],"max_requests":128}`。只规划不取源；max_requests 只约束预计业务量测分片调用数，发现和连接的开销另计且可能未知，也不是跨客户端的全局执行配额。检查计划后再显式 fetch。
- `read_measurement_exploration_coverage`：`{"plan_ref":"<plan_ref>","dataset_refs":["<dataset_ref_1>","<dataset_ref_2>"]}`。只检查显式引用，不全库检索；每个查询选一个所需数据集，通常是最新累计结果，勿同时传祖先或分支。
- `overview_measurements`：`{"dataset_ref":"<dataset_ref>","bucket_seconds":3600}`。对已获取数据分桶概览，保留质量和缺口；本地汇总不减少首次取数。
- `profile_measurement_patterns`：`{"dataset_ref":"<dataset_ref>","window_points":24,"stride":1,"mode":"shape","radius":0.25,"max_candidates":128,"max_work":2000000,"max_representatives":12}`。有限候选的描述性模式，不代表总体聚类、预测或因果。

根据计划、覆盖和证据价值逐步扩展，记录源调用、计算预算和停止条件。离线验证不证明真实总线性能。

## 自主调查策略

先明确研究目标、对象和指标、带时区时间范围、可授权的数据源、预算与停止条件。预算包含源请求、扫描行、时间、分支和计划步数；扩大范围需要新的证据和授权。通过已授权目录确认对象 ID、指标、来源及关系，保留编码原样，不凭名称猜测。针对问题维护精简的假设与证据账本：假设、支持证据、反证、质量缺口、置信限制、下一项最能区分备选解释的观察。对照可使用预先说明的多个合理基线，记录各自的选择理由和结果，避免只保留有利结果。

根据证据自主选择下一步：优先核查质量与可比性，然后在预算内比较、定位事件、提取窗口、检查历史相似情况。遇到歧义可调整探索顺序，不强制固定流水线。每次扩展写明预期区分什么；证据不足、范围或预算耗尽时停止并交付未解决问题。输出事实、关联线索、反证、未解决事项和可复查引用、参数、来源与质量摘要，不要求输出模型内部思维链。工具没有的确定性计算可以在已授权的客户端代码环境处理已取得数据，注明算法与输入，不把客户端结果冒充服务端工具结果。

## 未预设问题的开放式发现

当用户只希望了解大规模在线数据的整体特征时，可从用户授权的业务范围、时间和可用预算出发，不强迫用户预先提出异常或假设。先用已授权目录了解对象总体及可选指标，再由代理选择有解释意义的观察视角，例如对象类型、地域、指标、时段或季节。建立可复用的切片清单：切片定义、对象来源、时间窗口、选择理由、预期总体、抽样方式、数据和结果引用、质量状态与预算。目录覆盖不足时明确总体未知，不能把已返回对象数量当作全量规模。

采用粗到细、分层且有界的探索：先从多个代表性层和时间段取有限切片，用现有摘要、比较、质量和事件工具发现水平、变化与缺测的候选；再把有信息量的对象或时间段细分，使用事件选择、窗口提取和有限候选相似匹配探索重复现象。各切片独立准备和获取，遵守源查询及行数预算；分层样本不自动代表总体。避免只按高频或最大均值筛选，可为低频对象、边界时段、异常事件和稀有模式保留探索预算，同时说明选择偏差。

把结果组织成可复用的**发现组合**，分别记录观察事实、候选假设、开放问题；每项关联切片及不可变引用、覆盖和缺口、基线、方法和反证。候选发现可按新颖性、潜在业务价值和可验证性分别排序，允许高新颖但证据薄弱的分支保留为问题，也为高价值发现优先安排验证。使用未参与候选选择的时间段或对象作为留出检查，主动查找不符合规律的反例；保留留出切片定义和结果，不能把重复使用的验证数据称为独立验证。样本量、覆盖率、未观察群体和来源失败均影响结论的推广范围。

代理可根据结果调整分层、并行候选和验证次序，不要求固定链条；每次扩展要说明预期收益和预算。在新增切片的发现收益递减、预算耗尽、质量不足或授权边界到达时停止，保存发现组合、已探索与未探索切片、分支优先级、预算余额和恢复条件。恢复时先验证契约、环境和引用，再从账本选择下一项；不要把先前未覆盖范围写成已检查。

当前工具只支持有限切片、描述统计、事件及有限候选 RMS 相似窗口，没有自动总体聚类、预测或趋势模型。需要这些能力时，可在授权客户端对已取得数据执行明确记录的确定性计算，但必须说明样本和方法，不虚构服务端工具或声称已扫描总体。

## 从查询到调查

先调用 `discover_measurement_services`，确认真实服务、方法和限制。以下是符合当前参数结构的示范；对象和指标需要目录确认，单位及证据仅在确有可靠来源时提供：

```json
{"service":"dcloud.bigdata.measure.ConMeasureHis","method":"PwrgridConMeasure","request":{"ids":[{"sgDevId":"<已确认对象ID>"}],"measType":"<已确认指标编码>","startTime":"2026-01-01T00:00:00+08:00","endTime":"2026-01-02T00:00:00+08:00","dataType":0,"interval":15,"timeSpace":15},"unit":"<已确认单位>","unit_evidence":"<单位证据引用>"}
```

将上述对象传给 `prepare_measurement_query`。不确定单位时同时省略 `unit` 和 `unit_evidence`，不得猜测。记录返回的 `query_ref`；准备仅做静态约束检查。调用 `fetch_measurements`：

```json
{"query_ref":"<query_ref>","max_chunks":4}
```

如果返回 `next_offset` 非空，下一次调用带上同一个 `query_ref` 和上次返回的 `dataset_ref`：

```json
{"query_ref":"<query_ref>","max_chunks":4,"dataset_ref":"<上一页dataset_ref>"}
```

重复到 `next_offset` 为 null 或预算停止，保存每页失败片、来源状态和缺口；不假设不同请求是同一事务快照。单次查询 `query_measurement_history`、批量查询 `query_measurement_batch` 也可用于源数据检查；后者续页须使用相同请求、返回的 `plan_id` 和 `offset`。获取过程不会自动重试失败片。计划最多 31 天、500 对象，数据集最多 50,000 行；实际服务还有扫描、输出和时间限制。

用 `assess_measurement_quality` 的 `{"dataset_ref":"<dataset_ref>","options":{}}` 检查覆盖率和缺口；读取结果使用 `read_measurement_result`，如 `{"result_ref":"<result_ref>","offset":0,"limit":100}`，分页 `limit` 为 1–500。查看 `metadata`、`parents`、来源指纹、`complete`、`gaps`、失败片和源访问状态。有效零值不等于缺失；冲突重复值不可当成正常值，未知网格的覆盖率可能为 null。秒级和源预计算特征不自动获得分钟序列语义。

## 组合分析和历史匹配

对目标与基线分别准备和获取数据，比较前确认来源、量测、机构、单位、数据类型和采样周期一致，且数据有足够覆盖。示例：

```json
{"dataset_ref":"<目标dataset_ref>","baseline_ref":"<基线dataset_ref>","options":{}}
```

调用 `compare_measurements`；平均值、极值和变化量是描述统计，不直接说明原因。需要事件时调用 `detect_measurement_events`：

```json
{"dataset_ref":"<目标dataset_ref>","options":{"type":"threshold","threshold":100,"min_points":2}}
```

阈值仅为示范，应依据业务口径；可选类型 `threshold`、`change`、`deviation`、`flatline`、`missing`，后者不需要 threshold 且需要已知网格。事件端点为包含样本的时间，查询窗口为左闭右开。用 `select_measurement_results` 选择事件：

```json
{"result_ref":"<事件result_ref>","options":{"filters":[{"field":"object_id","op":"eq","value":"<已确认对象ID>"}],"sort":"start_time","top_k":1}}
```

再调用 `extract_measurement_windows`：

```json
{"dataset_ref":"<目标dataset_ref>","event_ref":"<选择结果result_ref>","before_seconds":0,"after_seconds":0}
```

只有提取结果恰好是一个对象、连续且有效的 `window_points` 个点，才能用于 `find_similar_windows`。独立获取有界历史候选数据集后调用：

```json
{"dataset_ref":"<事件窗口dataset_ref>","candidate_ref":"<历史候选dataset_ref>","options":{"window_points":2,"mode":"shape","top_k":10}}
```

当前匹配在提供的有限候选数据中计算 RMS 距离；`absolute` 比较绝对值，`shape` 比较标准化形状，排除自身重叠窗口。它不是全历史索引，也不是预测或因果诊断；候选范围、空结果及质量限制须报告。可用 `decompose_measurement_change` 计算声明的可加、互斥子项贡献，要求已确认单位、完整网格及关系证据；不满足时不得将残差解释为原因。

## 持久计划与显式推进

计划只接受已存在的数据引用或 `$先前步骤ID`，不执行任意代码、不进行源查询；最多 20 步，步骤须依赖之前步骤。以下计划展示事件→选择→窗口→历史匹配，并包含目标与基线比较。所有 `<...>` 是已获得的**真实引用**，替换后才可调用 `prepare_measurement_analysis`：

```json
{"steps":[
  {"id":"comparison","operation":"compare","inputs":["<目标dataset_ref>","<基线dataset_ref>"],"options":{}},
  {"id":"events","operation":"detect_events","inputs":["<目标dataset_ref>"],"options":{"type":"threshold","threshold":100,"min_points":2}},
  {"id":"selection","operation":"select","inputs":["$events"],"options":{"filters":[{"field":"object_id","op":"eq","value":"<对象ID>"}],"sort":"start_time","top_k":1}},
  {"id":"window","operation":"extract_windows","inputs":["<目标dataset_ref>","$selection"],"options":{"before_seconds":0,"after_seconds":0}},
  {"id":"matches","operation":"find_similar","inputs":["$window","<历史候选dataset_ref>"],"options":{"window_points":2,"mode":"shape","top_k":10}}
]}
```

此例只有在事件窗口恰为两个连续有效点时才可成功；准备仅验证引用和步骤结构，数据依赖的约束在执行时检查。动态探索也可以先读事件结果，再决定是否构造后续计划。

1. `prepare_measurement_analysis` 返回 `plan_ref`；记录计划与版本。
2. `start_measurement_analysis`：`{"plan_ref":"<plan_ref>"}`，返回 `job_ref` 和 `queued` 状态。
3. `advance_measurement_analysis`：`{"job_ref":"<job_ref>","max_steps":1}`，每次最多 4 步，客户端显式调用；没有后台无人值守执行或自动源重试。
4. `get_measurement_analysis_job`：`{"job_ref":"<job_ref>"}`，检查 `state`、`next_step`、`outputs` 和错误；对输出引用分页读取。`queued` 表示尚有步骤，需再显式推进；`succeeded`、`failed`、`cancelled` 为终态。进程中断后，死亡所有者的 `running` 在读取时变为 `interrupted`，保留已提交进度，可由客户端显式续进或取消。
5. `cancel_measurement_analysis`：`{"job_ref":"<job_ref>"}`；取消后不再推进，已产生结果可按引用查看。

检查点保存研究目标、预算余额、证据账本、契约/算法版本、provider、环境指纹、计划、任务、数据和结果引用、下一步及已知缺口。恢复前重新发现工具，验证授权、环境指纹、契约、引用和计划仍适用，再按剩余预算推进。源失败或中断后的重试应由客户端明确决定，限定次数并记录原因；不要把失败片静默当成完整数据。计划失败应检查具体步骤和数据约束，修正后另建计划，而非无限重试。

## 结果分类和交付

区分 `service_rejected`（源明确拒绝请求）、超时/连接/协议等源或执行失败、以及成功查询但无记录或无匹配的无证据状态。检查响应 `status`、`gaps`、`provenance.source_access`、数据集 `failed_chunks` 和 `complete`；`partial` 不等于完整成功，空结果也不能证明事件不存在。报告观察、可比性、反证、未决项、选用基线、参数、时间、来源与引用，以及下一项验证建议。不要声称根因、预测或真实总线验收已完成。


## 生产接入与空结果的判断

服务发现说明有哪些接口，并不证明这些接口已覆盖哪些生产对象、指标或时间；`data_scope.production_coverage=unknown`、`latest_time_verified=false` 表示工具没有建立全局覆盖或最新时间的证据。客户端从有界成功响应中观察到的最新点，只能称为“该对象、指标和已查询窗口内最新返回点”。不得写成整个总线的最新数据时间。

- 源请求成功、返回零行：仅说明选定条件未返回记录。分别核对对象、指标、来源条件和窗口，不把零行当零值，也不据此否认生产接入。
- `next_offset=null`：没有计划内待取分块。结合 `failed_chunks` 与 `complete` 检查请求是否成功完成，再用质量工具检查有效采样覆盖。
- `empty_objects`：当前累计结果里，已观察到空返回且尚未观察到任何源记录的对象。某一分块为空、其他分块有记录时，不应列为整个累计结果的空对象。未请求窗口和失败分块仍然未知；有源记录也不等于有有效样本。
- 已完成引用再 fetch：复用已有证据，不刷新源数据。需要新观察时显式准备并执行新查询；摘要、质量和模式分析优先复用既有引用。

生产数据探查需要一条准确只读样例或明确的可枚举范围契约。没有这些条件时停止猜测输入、遍历日期和重复历史成功窗口，交付待补条件。2026-11-06 的近期小范围探查只验证了旧历史对象/指标的12个窗口均无返回，不能推广到新生产数据全集。监视、代理、认证、权限和文件服务不纳入业务数据探索；模型服务后置。

本轮累计空对象修正及上述自描述已在本地源码完成；内网断开，尚未部署至内网实例。客户端应以实际发现的契约版本为准。


### 部分失败与恢复的执行规则

`fetch_measurements` 的 `next_offset` 是**源分块续取位置**；`read_measurement_result` 的 `next_offset` 是**已保存结果的读取行位置**，两者不可互换。源续取传上一轮 `dataset_ref`，不是把读取行位置作为源分块位置。

某块失败后，后续成功不会清除累计 `failed_chunks`。即使源 `next_offset=null`，只要仍有失败，`complete=false`；探索覆盖可标为 `failed`，但累计结果内的成功记录仍可读取和分析，结论必须限定到这些记录。失败分块不自动重试，重启也不会自动重取。需要补取时，先通过已保存数据集的 `query_ref` 和其查询制品的 `read_measurement_result` 读取原请求，再有界地准备补充查询；原结果及失败证据保留，不宣称已自动合并补洞。

服务发现失败且未执行任何量测请求时，续取位置保持不变；`source_access.attempted_requests=0` 只表示没有量测分块调用，不表示没有服务发现或连接开销。客户端应先确认连接恢复，再决定是否显式续取，避免无界重试。

源访问计数是本页调用范围。成本累计使用选定数据集 `metadata.pages` 的本页记录，不把多个累计祖先再次相加；读取摘要时该数组可能截断，核算完整账本应在每次 fetch 时保存本页凭据。复用已完成数据集的 `not_attempted` 说明没有新取数，并不表示原数据集从未访问过源。


生产接入的接口覆盖、提供方最小样例要求与恢复网络后的验收顺序，见[生产服务总线接口覆盖与联调清单](../生产服务总线接口覆盖与联调清单.md)。


## 新增服务端计算与跨批统计

本节介绍六组30工具中的服务端组合运算；内网尚未同步，以实际发现的输入schema和契约版本为准。所有例子中的引用、标识及映射证据均须替换为已确认值。计算基于服务端已有引用，不把明细全量传给客户端。

### 跨指标派生

```json
{
  "dataset_refs": ["<负荷数据引用>", "<容量数据引用>"],
  "options": {
    "operation": "ratio",
    "object_map": [{"object_id": "<输出对象ID>", "inputs": ["<负荷对象ID>", "<容量对象ID>"]}],
    "mapping_evidence": "<已确认两项属于同一对象且单位一致的依据>"
  }
}
```

调用 `derive_measurements`，返回 `result_ref`（数据集制品）；ratio结果单位为1，0.8代表比率0.8，未自动乘100。operation另支持difference（首项减第二项）和sum。输入2至8项，difference/ratio只允许2项。必须同来源、来源编码、数据类型、已知单位、窗口和采样步长；容量等指标必须已是同网格时序，本版不广播单条静态记录。无匹配点、无效点、零分母保留为无效并给出缺口。

### 分组统计与多周期比较

`aggregate_measurements`：

```json
{
  "dataset_refs": ["<数据引用1>", "<数据引用2>"],
  "options": {
    "group_map": {"<对象1>": "<区域甲>", "<对象2>": "<区域甲>"},
    "mapping_evidence": "<区域归属依据>",
    "bucket_seconds": 3600,
    "max_groups": 1000
  }
}
```

返回组名、UTC桶开始时间、count/sum/mean/min/max、invalid_count及object_count。时间桶以UTC Unix时刻固定划分；组数限额计算的是“组×时间桶”结果行数。sum是有效样本之和，不是积分电量；统计输入缺点不能当零。总输入超过5万行改用后述分批任务。

`compare_measurement_periods`：

```json
{
  "dataset_ref": "<目标周期引用>",
  "baseline_ref": "<基线周期引用>",
  "options": {"baseline_offset_seconds": 86400, "timezone": "Asia/Shanghai"}
}
```

目标时间=基线时间+偏移秒数；两个窗口端点必须匹配该映射，保持同指标、来源、单位和采样步长。返回目标时间、基线时间、本地时间、双方数值、delta、percent_delta及有效性。零基线的percent_delta未知。固定86400秒不是自动的“上一日历日”规则，尤其不能忽略夏令时或节假日。对结果引用调用 `select_measurement_results` 可按delta筛选、排序和取前若干项，再按需读取明细。

上述三项可放入现有 `prepare_measurement_analysis` 步骤：operation分别为derive、aggregate、compare_periods，inputs为引用或前序步骤引用，options与直接调用一致。新派生数据集可继续聚合；统计和周期比较结果是analysis制品，可筛选和读取，不应再冒充原始量测序列。

### 超过单制品规模的分批统计

将前述聚合参数交给 `prepare_measurement_aggregation`，另传 `max_total_rows`：

```json
{
  "dataset_refs": ["<不重叠分段1>", "<不重叠分段2>"],
  "options": {
    "group_map": {"<对象1>": "<区域甲>"},
    "mapping_evidence": "<分组依据>",
    "bucket_seconds": 3600
  },
  "max_total_rows": 100000
}
```

依次调用 `start_measurement_analysis(plan_ref)`、`advance_measurement_analysis(job_ref,max_steps=1)`。每步消费一个已保存制品，`next_step`和`processed_rows`记录已提交进度；任务成功后读取 `outputs.aggregate`。中断恢复从已保存检查点继续，成功任务重复推进不再累计，取消后不处理剩余输入。并发推进同一任务会被锁拒绝。

最多128个不重叠制品，总行预算最多100万；每个制品仍最多5万行。必须同来源、指标、单位及步长；同对象时间窗口重叠会被保守拒绝，不能同时传累计祖先和后代。计划不会自动切分某个累计制品，也不会取源：需要先保存互不重叠的请求分段。不同批次分别取得，不能声称具有跨请求事务快照。

最大结果1万组、成员状态10万项，并受现有存储预算限制。分位数和事件同时性仍是后续能力；滚动统计、持续时间和积分见“时间特征计算”一节。源分片获取与聚合已提供单独的query_refs分支，见下节；不能把dataset_refs分支解释成自动取源。


## 长程执行的成本账本与故障恢复

客户端保存四项独立预算：源端业务请求数、已接收的原始行/字节、本地分析输入/计算量、返回客户端的结果行/字节。计划阶段的请求估算不代表实际执行成本；统计发生在网关也不代表源端做了聚合或少扫描了数据。优先获取可检验的小窗口，再沿显式分片扩展；对已保存的同一切片进行多种计算时复用引用。

| 情况 | 客户端下一步 |
| --- | --- |
| 源端返回空结果 | 保存准确条件和空结果事实；不要推导为对象不存在或全时期无数据 |
| 返回续取位置/部分失败 | 保留祖先及分片结果，按返回的续取动作推进；失败片单列，不自动全量重取 |
| 分析进程中断 | 先读原job_ref的状态、next_step和processed_rows，再决定推进；不要另建任务后把旧结果重复相加 |
| 检查点生成后、进度提交前中断 | 原任务从最后已提交进度重做该分块；不要人工加一到next_step |
| 任务失败/预算耗尽 | 读取失败原因，缩小窗口或调整明确预算后创建新分支；不能无限重试相同参数 |
| 取消/成功 | 取消后不继续处理余下输入；成功结果复用已有引用，重复推进不再累计 |

dataset_refs分支只消费互不重叠的已保存制品，不会自动拉取源页。query_refs分支按明确分片获取并聚合，仍依赖客户端显式推进，使用边界见下节。尚未确认的生产源响应截断及时间完整性，必须保留为待验条件。

离线测试已覆盖相同输入的不同分块及推进批次统计一致、提交检查点前中断后的恢复不重复累计。这证明指定算法与持久化路径的行为，不证明所有真实量测口径、单位和源端快照一致。


## 直接从准确查询分片获取并聚合

量测获取与调查任务工具集自2.2起扩展了原有 `prepare_measurement_aggregation`；当前数据/统计组为2.4、总数30工具。`dataset_refs`与`query_refs`只能提供其中一个。下面的源分片分支避免客户端先获取、搬运和拼接全部原始时序：

```json
{
  "query_refs": ["<准确查询引用1>", "<准确查询引用2>"],
  "options": {
    "group_map": {"<对象1>": "<区域甲>"},
    "mapping_evidence": "<已核实的对象分组依据>",
    "bucket_seconds": 3600
  },
  "max_total_rows": 100000,
  "max_source_requests": 16
}
```

查询引用由 `prepare_measurement_query` 生成，须带有明确单位及unit_evidence。只支持规则分钟时序，拒绝秒级和源预计算特征；不同来源、指标、原始表周期、单位、步长、方法不能混合。同对象的输入时间窗口不得重叠；不能把多个累计制品改名为查询引用混入。

准备阶段不访问源，只按既有适配器切成准确对象/时间分片，并检查分组与估算预算。最多128个输入查询、128个源分片，估算输入与实际已处理行数均受最多100万行的预算约束；保守的源扫描估算可能先于实际输出行数达到预算。估算超预算时缩小请求，而不是要求任务运行到一半再验证。每片及累计状态另受配置的扫描、输出、时间和Store字节限制，100万是允许上限，不保证存储足够。

创建任务后仍调用 `start_measurement_analysis`、`advance_measurement_analysis`、`get_measurement_analysis_job`、`cancel_measurement_analysis`。单次推进默认1片、最多4片，源请求共用该次推进的截止时间；每片先保存归一化数据，再提交本地聚合检查点。`source_pages`记录分片制品引用；`source_access`累计报告业务量测请求，`source_steps_started`记录已开始的取源步骤，服务发现开销另列。成功后读 `outputs.aggregate`，按需读取源分片，无需下载全部原始数据。

任务的停止与恢复规则：

- 有已保存分片但本地聚合未提交：恢复同一job_ref，复用分片，不重复取源或累计。
- 源请求开始后中断，尚未登记可复用分片：结果不确定，任务失败，不自动重发。需要重新取源时由客户端明确创建新分支，并记录前次不确定事实。
- 源超时、截断、协议问题或未完成分片：停止并保存可获得的分片引用、缺口和失败原因；不生成假完整的聚合结果。
- 源明确返回空记录：可以结束该分片，保留no_records缺口，不能说样本覆盖完整或数值为零。
- 全部分片已提交、最终输出保存中断：继续原任务只完成结果发布，不重新取源。

这里的“获取并聚合”是在网关逐片本地计算，未向上游下推聚合，也不减少原始源扫描。多个源请求没有事务快照保证。离线6万点、12片、每片最多5000行的验证证明有界执行和统计一致；不代表生产服务性能或全部生产数据完整性已经验收。


## 时间特征计算：滚动、持续时间与积分

新增 `calculate_measurement_features(dataset_refs,options)` 和 `prepare_measurement_features(dataset_refs,options,max_total_rows)`，分别归统计组和数据任务组。前者用于总计最多5万行的已保存时序；后者用于最多128个不重叠制品、100万行的检查点任务。它们不重新取源，也不把研究规划搬入网关。缺测不补零，不隐式插值，未知单位先核实。

### 滚动窗口

```json
{
  "dataset_refs": ["<数据引用>"],
  "options": {"mode": "rolling", "window_seconds": 900}
}
```

窗口须是采样步长的整数倍，最多10000槽。例如步长60秒、窗口900秒，表示包含当前点的尾部15个采样槽，覆盖15个样本；首末样本相距14分钟，并不是凭空补出窗口右端的新样本。只有连续、齐全且全部有效的窗口才返回mean/min/max和总体标准差std；开头历史不足或窗口含无效点时valid=false，统计值为null。隐式漏点会打断缓冲，不跨缺口拼窗口。

结果保留time、window_start、window_end（样本端点），可用现有结果筛选工具挑选高均值或高波动窗口。分批任务对象摘要提供有效窗口数、最高/最低滚动均值、最大滚动标准差及各自时间，无需客户端下载全部窗口再排序。全任务滚动缓冲最多10万槽、对象最多5000，另受Store字节预算约束。

### 阈值持续时间

```json
{
  "dataset_refs": ["<数据引用>"],
  "options": {
    "mode": "duration", "operator": "gt", "threshold": 100,
    "sample_semantics": "left_hold"
  }
}
```

operator支持gt/gte/lt/lte。阈值使用输入量测单位。必须显式声明left_hold：有效样本代表本采样槽 `[t,t+step)`，不得超出所属请求窗口。有效且满足条件的连续槽组成事件；无效或漏点打断，不把未知时段当作未越限。

事件返回duration_seconds、start_time、end_time（首末满足条件的样本）和interval_end_exclusive（保持假设下的时间区间右端）。left_censored/right_censored说明事件在已观测范围外可能继续；观察到的持续时间不等于完整事件总时长。对象摘要提供已观测越限秒数、事件数及最长已观测持续时间，可据此缩小后续取数范围。

### 功率积分

```json
{
  "dataset_refs": ["<已确认功率单位的数据引用>"],
  "options": {"mode": "integral", "method": "trapezoid"}
}
```

只接受W/kW/MW/GW，分别输出Wh/kWh/MWh/GWh；不对已经是电量的数据再次积分。metadata明确input_unit及输出unit/output_unit。返回integral（已观测部分的积分）、covered_seconds、unknown_seconds及选定窗口总scope_seconds；没有可积分区间时integral=null，真实零功率则可得到0。

| 方法 | 计算条件 | 最后一个样本 |
| --- | --- | --- |
| left_hold | 显式假设样本在一个槽内保持；只累计有效槽 | 可覆盖其槽，最多到请求右端 |
| trapezoid | 只连接相邻且有效、间隔正好一个step的两点 | 没有后一端点就不外推 |

例：请求范围3分钟，分钟样本都是1MW且只有0、1、2分钟三个点。left_hold得到0.05MWh、覆盖180秒；trapezoid得到约0.033333MWh、覆盖120秒，最后60秒未知。两种结果来自不同假设，不能直接把梯形结果称为全窗口完整电量。缺口两侧即使都有数值，也不会跨缺口连线积分。

### 分批任务与恢复

把上述dataset_refs与options交给prepare_measurement_features，可另设max_total_rows。随后沿用start/advance/get/cancel_measurement_analysis，每步处理一个制品，单次推进最多4步。

- 相邻分片会延续滚动缓冲、尚未闭合的持续时间事件、梯形积分的上一有效端点；跨缺口则打断。
- 每片特征结果单独保存，结果页引用、状态检查点和进度指针一起提交。未提交时只重算该片的本地计算，不重复累计；最终结果发布中断也可继续原任务。
- outputs.features是结果页索引，索引行的result_ref供read_measurement_result按需读取；outputs.summary是每对象紧凑摘要。不要把结果页索引当特征明细，也不要把累计摘要逐页再相加。
- 输入须同来源、指标、原始周期、单位和步长，窗口不得重叠，重复样本坐标拒绝。prepared任务仍受单片输出、状态、存储和时间预算约束，100万行是上限而非承载保证。

这些是已保存数据上的计算；不会刷新源数据或消除源端质量缺口。离线夹具验证算法与恢复，真实业务单位、采样含义及生产源性能仍需实网验收。


### 爬坡速率与工具组合

现有两个时间特征入口自数据/统计组2.4起增加ramp模式，工具总数仍为30：

```json
{
  "dataset_refs": ["<规则时序引用>"],
  "options": {"mode": "ramp", "rate_period_seconds": 60}
}
```

rate_period_seconds必须显式选择整数1、60或3600，分别对应每秒、每分钟、每小时。计算为相邻点差值除以实际采样间隔，再换成所选周期；不是“相隔一行就相减”。例如分钟功率10、16、13、13MW，分钟速率依次为null、6、-3、0 MW/min。首点没有先前端点，不能填0；真实不变的相邻有效点才得到0。

只有间隔恰好一个step且双方有效时才计算。漏点、无效值、不同输入窗口间的缺口都会打断；不跨缺口推断，不把未知当作没有爬坡。保留interval_start、interval_end、elapsed_seconds、input_value、previous_value和可表示的difference。速率标在区间右端的当前采样时间；它描述前一相邻区间，不证明未来仍保持该速率。若原始差值超出浮点表示范围，但换算后的速率仍可表示，difference为null而速率可有效；真正的速率溢出会拒绝计算。

输出是dataset，metadata.series_kind=series，使用独立measurement_id，source_measurement_id保留源指标，单位如MW/min。不要将速率继续当作MW，也不能把它交给只接受功率单位的积分模式。多个输入窗口须处于同一网格相位，不能混合整分钟和偏移30秒的“分钟”网格。

可直接组合：

1. calculate_measurement_features(mode=ramp)得到速率result_ref。
2. 把该引用作为dataset_ref交给detect_measurement_events，以速率单位设置阈值；或交给assess_measurement_quality核对速率样本可用性。
3. 把该引用放入dataset_refs，再调用calculate_measurement_features(mode=rolling)，寻找持续高爬坡窗口。
4. 按事件样本端点从原始量测读取对应窗口，客户端继续比较对象、外部条件和其他证据；速率突变不等于原因已经确认。

大规模使用prepare_measurement_features，同样传ramp选项。跨相邻分片会保留上一有效端点；任务摘要提供有效速率数、最大/最小速率和时间。结果索引每一页的result_ref都是可继续组合的dataset，各页时间范围及缺口按本页标注，最终对象摘要仍覆盖全任务。不要将分页累计摘要相加，也不要把页索引本身当时序。现有直接5万行、任务128制品/100万行、存储及时间预算不变。


## 先读源目录，再选择调用入口

生产源的目录定义现在直接取自ConModel.getDataListBySQL，无需访问达梦数据库或导出文件。首次用discover_bus_models检查各源dictionaries的完整性和时间；日常search_bus_directory只查本地，kind分别为types、tables、fields。目录缺失或需更新时显式refresh_bus_directory，保持page_size续取到complete=true，不在每次业务问题前重建。

从业务概念到具体数据的执行链：

1. search_bus_directory(kind="types",query="业务对象名称")，取得源CODE、NAME_ENG、NAME_CHN等。
2. search_bus_directory(kind="tables",object_code="上一步CODE")，根据OBJECT_CODE定位该类型的表；不靠猜表名。
3. search_bus_directory(kind="fields",table="上一步TABLE_NAME_ENG")，按limit/offset读取字段、数据类型、源约束及说明。SOURCE_CELLS保留原始编码和展示值。未提供单位、外键等不能自行补成事实。
4. 将表与discover_bus_models返回的已配置业务入口核对。仅源字典存在不能证明某服务许可访问；未绑定表应明确缺口，不能自动改配置或换数据库。
5. 已绑定厂站、设备、机构可经search_bus_catalog/find_bus_organizations取得实际对象编码，再精确读取或组合量测任务。机构上级采用get_bus_organization有界回读，下级检索使用本地原PARENT_ID编码。

本机实证：三类字典完整索引分别1496张表、502类对象、48564条字段。它们是目录定义数量，不是生产记录数或全部业务表可用数量。旧四量测仍属测试源，与生产目录分开。未来的受控结构化查询可复用本目录，本次不提供客户端SQL入口。

## 执行失败后的诊断与修正

工具失败不能解释为“没有业务数据”。先读 `gaps[].reason/message/scope`；bus 适配器诊断同时放在 `gaps[].scope.diagnostics` 和 `provenance.execution_diagnostics`。网关调用记录中的 `request_id` 用于定位日志，不应通过反复改变业务参数来掩盖连接或协议问题。

诊断中的 `stage` 表示准备、源执行、源响应或网关计算等实际失败阶段；`source_accessed` 和 `source_outcome` 表示是否访问源及已知执行结果。源提供错误码、错误消息时保留 `source_code/source_message`；已有执行预算、耗时、查询或结果引用时一并保留。未提供的字段属于未知，不能自行补成成功、已取消或无结果。`result_state=unknown` 不代表源端没有继续运行；只有明确保存的部分结果才能标为 `partial` 并提供引用。

按 `recommendations` 和 `retry_policy` 决定下一步：超时先缩短时间、减少对象和字段或拆分；已有有界结果可以复用引用，在网关做聚合、关联和窗口计算。源端拒绝 WITH 时改为嵌套 SELECT，或先保存有界投影再在网关执行 WITH。字段、参数、引用错误先查当前契约和目录；连接、协议、内部错误保留诊断交运维定位。工具不自动重试，也不自动换源。

源端聚合只是执行位置，不能保证比网关快。LIMIT 约束返回规模，不保证底层扫描成本。网关计算须确认制品分页与时间范围完整，不能把一页数据的统计当作整个总体。上述新查询入口及诊断增强当前处于代码验证阶段；实例是否已支持，以实际发现结果和返回契约为准。
