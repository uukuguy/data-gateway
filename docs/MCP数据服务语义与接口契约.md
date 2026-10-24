# MCP数据服务语义与接口契约

状态：Python 实现已完成本地 MCP stdio/HTTP 测试，并完成研发网量测的真实 MCP 调用。本文为当前接口依据；实际 schema 见 [mcp-tools.json](api/mcp-tools.json)，运行见 [README](../README.md)。非量测远端服务尚未接入。

## 源侧接入边界（2026-10-22补充）

用户明确数据侧与应用侧维度不强行统一；源侧表、字段、编码、分类和关系原样提供，应用决定其业务用途。只有确定且可全局复用的映射进入网关。原始源访问无需先编制应用指标映射；未接入需求不进入默认真实数据发现，include_unmapped=true仅作诊断。

新增list_source_tables、query_source_metadata、query_source_series、query_source_statistics。四个CSV是数据库元数据导出快照，不是量测文件；字段与检索键按源保留，数据库主键未知时不冒称已知。具体见[源接入设计](数据侧元数据与服务接入设计.md)。

原始序列直接取源，不读写量测缓存；统计使用按月原始采样缓存，支持use/refresh/bypass；元数据快照单独刷新。单位缺失用source_unit_not_provided表示，不将源标签已知与单位未提供混为一谈。

## 设计范围

统一考虑两份迎峰度夏报告第一部分的全部需求，不按“首轮子集”缩减业务范围。覆盖负荷和电量、历史对比、气象和同热分析原料、供需平衡、新能源、通道与约束、故障灾害、检修风险、需求响应、项目投产及预测情景输入。快速贯通通过轻量实现达成。

业务问句 → 组合数据逻辑（应用侧）→ 实际数据要求（网关语义）→ 数据侧实际服务。

数据不足仍按契约返回明确回应，不因此移除业务需求，不承诺当前研发网具备所有数据。覆盖评估中优先级仅为实施顺序，不能据此将其余需求排除在接口设计之外。

## 语义服务边界

网关提供对象、运行指标、时序、区间统计、记录、模型及文档证据等数据服务语义。通用聚合、极值和质量说明在网关执行；本次单位保真返回，不执行隐式单位转换，优先复用等价的源端计算；专题判断、归因、同热场景、预测模型和报告由应用组合。

底层统一 MeasurementHistoryService 访问模块负责量测服务路由、请求转换、协议调用及结果解析。其上运行指标服务负责语义映射、聚合与统计计划，避免MCP简单透传原接口。非量测服务走相应访问模块，不强行塞入量测请求。

## 已实现的 MCP 工具

| 工具族 | 语义与覆盖 |
|---|---|
| list_source_tables | 实际源表、原字段、记录数、检索键与快照版本 |
| query_source_metadata | 按源表、原字段条件及关键词检索/分页，不转换业务分类 |
| query_source_series | 按明确源对象/指标键直接访问真实服务，保留源定义和单位缺口 |
| query_source_statistics | 同一源键下的通用统计与月度采样缓存，不预置业务归并 |
| find_operation_data | 按对象和指标发现数据，解释定义、单位、来源、支持操作及已知可得性 |
| get_operation_series | 查询已登记指标的原始序列；保留取数粒度和质量标记 |
| get_operation_statistics | queries列表组织多对象、多时段；期间/小时/日/月多统计量及汇总，支持有界缓存与刷新 |
| query_operation_records | 查询事件、检修、风险、需求响应、容量、项目、计划等有明确类型和字段结构的记录 |
| get_network_snapshot | 获取对象关系、通道拓扑和指定时点有效约束；无服务时明确回应 |
| search_operation_documents | 按主题及对象检索规程、报告和其他文档证据，返回片段及来源 |

以上名称已实现。records不接受任意SQL或脚本；本次实现公共时间和对象字段、类型过滤及来源追踪，具体业务载荷保留登记来源的字段，类型约定见下文。模型约束与记录服务可共享适配器，避免重复维护。未来情景用所需历史数据、计划和预测输入支持，不把应用预测逻辑变成网关专题工具。

## 统一结果状态

- ok：本次请求范围内结果可用，仍注明统计口径和已知质量限制。
- partial：部分对象、指标或时段有结果，其余列入gaps；不冒充完整结果。
- unavailable：本次请求的数据或能力不具备，例如尚未接入、元数据未映射、无记录、历史覆盖不足。
- error：本次实际调用或处理失败，例如超时、服务异常。不能伪装成无数据。

基础字段：status、data、gaps、provenance；统计结果另有calculation。MCP工具返回结构化结果；执行错误按所选SDK映射为工具错误。协议格式错误、认证和授权使用相应标准机制，不混用源服务业务码。

gaps每项包含reason、message、data_ref和scope；scope承载时间范围等定位。已知可得范围由目录available_range提供。reason使用明确稳定值，例如source_not_connected、metric_not_mapped、no_records、insufficient_coverage、statistic_not_supported、source_timeout。源端不说明原因时使用no_records或unknown，不推断平台能力缺失。

provenance包含来源标识、查询范围、请求标识、获取时间及可获得的版本。calculation包含统计方法、输入粒度、执行位置（源服务或网关）、有效样本数和覆盖说明；不强制预期点数可知。

示例：请求多年历史极值，但研发网仅部分时段有数据，返回partial、已有数据范围的极值及insufficient_coverage。不能将该值称为完整历史最高值；若无有效数据则返回unavailable，data为空并解释原因。

不以0替代缺测，不把unknown当不存在，不自动以模拟值或文档样例补齐。允许应用继续组合已具备数据，并在报告中明确未具备的结论。

## 性能原则

设计优先源端等价统计；本次实现网关分段读取和增量聚合，只向应用返回必要结果，尚不下推源端统计。日最大值基于窗口聚合，不能以每日抽一个点替代。绘图降采样与极值统计使用不同执行策略。数据体量超限时按契约返回明确限制或受控结果方式，不静默截断。

源端特征值的月粒度与请求窗口不匹配时不能直接替用。统计输入缓存按对象、指标、来源、口径、自然月、源粒度和版本区分，避免以过期数据认定新纪录。尚未测得实际负载，不预设吞吐量承诺或建设复杂计算平台。

## 完整性要求

44组业务问句始终保留在覆盖清单。每项应能定位到数据语义、实际来源或明确缺口，缺数据时通过契约得到确定回应。研发网数据不全独立于服务能力评价。按数据覆盖较好的路径先动手不等于推迟其余范围的接口设计。

## 当前输入和计算口径

输入定义以导出schema为准。六工具均为只读。`data_ref`绑定具体对象、指标、来源、口径和粒度，查询不接受任意底层编码。当前目录是配置驱动，修改后重启。多个对象各登记一个引用，应用先发现再组合，避免把“全国”“经营区”等口径混用。

- 起止时间为带时区ISO8601，左闭右开；输出统一北京时间。源端闭区间结束转换为 end-1ms。
- 原始序列工具只接受data_ref和起止时间。分组统计统一使用统计工具queries，每项resolution为period/hour/day/month，statistics为所需统计量列表。
- 量测原始序列使用配置step_minutes；窗口聚合和统计对普通量测使用interval_minutes对应表的完整采样，不沿用展示步长。电量模式10/11保留核实后的桶粒度。
- stats支持`min/max/mean/count/sum/above_count/above_days`；极值返回`value,time`，并列取最早时刻；均值为样本算术平均，不是时间加权平均。
- threshold严格大于；above_count是点数，above_days是至少有一个超阈值样本的日期数，不是持续时间。零值有效，缺测不补零。
- 预期点数按已登记固定粒度及北京时间时间网格计算。粒度不规则或未知时必须先厘清口径，不直接登记为规则时序。完整性仅针对请求范围和该粒度，不能证明设备连续时间真实极值。
- `sum`要求value_kind=energy且semantics_confirmed=true，必须确认是可相加的增量电量，不能将累计电表读数或功率冒充电量桶。
- 分段调用中有一次失败，本次时序/统计返回error，不把已读片段当成完整结果。无有效样本为unavailable；有缺测为partial。
- 统计缓存命中仍返回新request_id，source_query_id/source_queried_at保留原获取记录。默认TTL1年，可配置一周、一月、一年或不过期，partial保留原有缺口；默认持久化，支持强制刷新、绕过及有界LRU。相同数据定义并发补取串行检查，月份原始采样跨统计参数和窗口复用。

## 本地来源最小结构

本地文件须为JSON数组，path相对配置目录解析，由部署维护者登记；工具调用方不能传路径。此入口用于导出数据与明确标识的合成测试数据，后续远端适配器复用相同服务语义。

| 类型 | 必需公共字段 | 查询规则 |
|---|---|---|
| timeseries | `time, value, valid`；valid为布尔，缺测value可为null | 过滤窗口、排序、重复点去重；同一时刻冲突报错 |
| records | `object_name`及`time`或`start_time`；可选`end_time` | 时刻落入窗口或有效区间重叠；数据集record_type决定类型 |
| snapshot | `object_name, valid_from`；可选`valid_to`；载荷如`nodes, edges, constraints` | 查询时点匹配唯一版本，多版本冲突返回ambiguous_snapshot |
| documents | `title, text, source, locator`；可选`object_name` | 关键字包含匹配，返回最多1200字符片段和excerpt_start，不做向量检索 |

记录建议带`id,title,source,details`。除公共字段外，当前保留原始结构，不宣称已实现各域的完整校验器；下面是数据接入应核实的最小业务字段，不用工具名称代替业务事实。

| record_type | 应核实的载荷 |
|---|---|
| fault / disaster | 设备或影响对象、事件类型、起止时间、损失量及单位、恢复与关联事件 |
| maintenance / risk | 计划与执行状态、影响对象、等级、有效时段、影响能力及单位 |
| demand_response | 基线口径、执行量及单位、时段、类型和对应对象 |
| capacity | 容量类别、数值与单位、有效期、对象及电源类别 |
| project | 项目对象、计划版本、计划/实际投产日期、容量与单位 |
| plan / forecast | 发布和有效时间、版本、对象、预测/计划值与单位、情景假设 |
| constraint | 限额、单位、方向、适用对象和有效期 |
| operation | 操作类型、对象、执行时刻、前后状态或关联记录 |

记录和文档用limit/offset分页，provenance给出total_matches与next_offset。快照一次返回一个版本。多个登记来源中有来源不可用时，已有记录为partial并列出gaps；单个损坏来源整体丢弃并返回错误缺口。

## 当前性能边界

默认7天一段、最大输出5000点、扫描预算600万点、工具执行并发4、查询预算120秒。响应和本地来源另有字节上限。统计按段累积，不把整个历史明细送入模型；当前不会按源端响应大小自动重试缩段，可调chunk_days。真实大窗口吞吐和并发尚待内网压测。

本次真实样本仅证明指定对象/指标/窗口可访问：2021-01-05 00:00–01:15，原始展示步长15分钟返回5点；完整一分钟统计返回75点。元数据未确认，二者均为partial。见[证据](evidence/2026-10-21-epri-mcp.json)。

## 字典维护与设备扩展

目录新增template_ref和metadata_source。具体引用可继承语义模板，发现结果返回字典来源；时序和统计provenance也保留metadata_source及source_group。service_group仅记录登记分组，当前文本诊断适配器不执行分组选择。

CSV交接与批量导入使用 `python -m data_gateway.metadata`，不增加MCP工具。确认字段需显式true和完整出处，整个批次校验成功后原子写出。设备模板路由到DevMeasureHis，共用量测访问模块和现有时序/统计工具；交流/直流线路不接受非空厂站编码。详见[操作说明](元数据接入与设备量测.md)。

## 用电分析通用统计（当前依据）

统一输入为get_operation_statistics(queries, cache_mode)，单项也用一项列表；不保留旧标量入口或时序工具聚合参数。每项result分别保留状态与来源，批次外层data始终保留子结果，除非整批被限制拒绝。period返回统计字典；hour/day/month返回summary和points，各桶包含实际window_start/window_end、partial_bucket及覆盖，不将截断日当作完整自然日。

请求、返回、缓存策略及capstone边界见[实现方案](全国用电分析数据能力实现方案.md)。缓存身份含data_revision与源映射/口径；源端版本未知时TTL只限制陈旧时间，不保证源端未修订。默认use使用有效缓存，使用refresh要求全新计算，失败不复用旧成功值。响应有served_from_cache、cache.hit及过期时间，明确区分缓存与新计算。

缓存使用与完整命中分开：served_from_cache表示使用过缓存，cache.hit表示无需补取，部分复用为partial_hit。months记录每月实际窗口与补取情况。refresh先清除涉及月份，未保留最终请求统计缓存；范围外的同月旧片段也清除，后续按需补取。详细覆盖与有效期规则见实现方案。

## 标准MCP能力发现与应用拆解

应用通过tools/list读取工具定义，再用find_operation_data寻找目标对象和指标。返回query_capabilities按具体数据定义声明工具、data_ref、允许统计量、分组、输入采样粒度、时间边界/时区、阈值要求、输出含义和调用限额。sum仅对已确认可加电量声明支持；未知指标不因名称相似而自动获得业务含义。

business_semantics_ready表示已确认语义（时序还需单位），应结合origin判断是否为合成或历史样本。availability表示配置接入状态，live_data_verified始终为false，目录发现不做远端探测、不证明请求窗口有数。最终是否支撑数据请求须检查实际result的身份、口径、完整性和gaps。

网关发现信息描述基础指标和通用计算能力。用户任务拆解、分析窗口、同期及历史基准由capstone根据这些能力形成数据请求；不把固定专题流程写入目录。发现驱动的确定性客户端用于验证“能力信息→合法请求→数据支撑”，自然语言拆解质量由capstone验收。

发现结果另声明default_statistics，与服务模型默认值一致。验收客户端可接收capstone导出的标准queries/cache_mode参数，逐项比对发现能力后执行并保留原序号；默认值补齐不改变原请求语义。客户端拒绝、网关整批拒绝及源数据缺口分开记录。

原生源访问请求另外提供provenance.source_access：status为not_attempted/succeeded/failed，attempted_requests/successful_requests/failed_requests为本次量测适配器调用次数，scope=this_request_only。仅缓存统计为not_attempted，源成功返回空记录为succeeded且数据状态仍unavailable/no_records，连接或协议失败为failed。source_request_attempted表示是否调用量测适配器，served_from_cache另行标注历史采样复用；这两项不能互相替代，也不表示全局服务健康。源失败保留原对象和指标字段及缺口，不隐式补零或回退缓存。


## 原生量测完整发现入口（当前扩展）

当前共12项MCP工具。新增discover_measurement_services返回扫描已登记的当前提供者类型化方法、DTO、源对象类别、可调用性、公共request_schema及逐方法constraints；新增query_measurement_history按明确service/method与准确源编码访问源量测及源特征。批量对象、厂站、数据源、生熟/指标/电量、分钟/秒级与源特征参数按源规则表达；原生响应保留源字段，不缓存、不做分钟重采样。未知方法或DTO在发现中明确不可调用，未部署脱敏服务不虚报。

该入口不要求CSV登记或语义data_ref；源编码必须来自真实目录或数据侧提供。现有目录只覆盖已接入表，不代表平台全量主数据。源特征为源桶口径，不冒充网关按窗口重算。独立扫描对齐直接提供者事实、实际MCP契约、配置元数据与可选样本；方法可调用不等于业务有数。详见数据服务扫描与MCP发现.md。

配置measurement.discovery_manifest时，未扫描为0服务；默认扫描原子发布源方法目录并刷新元数据，运行网关下次发现/调用自动加载，随后核对实际MCP。--check-only不改变目录。未知方法/DTO仍标记未适配，不自动生成代码。
