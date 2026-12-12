# Capstone数据网关接入与执行约定

2026-11-08。面向Capstone适配器与任务执行者。这是接入必读入口；不需把全部架构、研究和工具Schema放入系统提示。地址与凭据通过实例连接配置交接，不写入通用指导。

## 1. 职责与环境

Capstone负责用户目标、研究范围、候选解释、基线、分支、复核及报告。网关提供授权发现、精确契约、确定性数据操作、预算与诊断。工具说明不会自动修改客户端代码；请求关联元数据、缓存和恢复需适配器实现。

分别读取：部署用途、实例默认环境、每个provider源的origin和data_environment、实际时间覆盖。production表示真实业务来源，不等于实时生产；historical_copy表示历史副本。本机联调总线目前为历史副本，但通用指导不能把所有实例写成历史副本。数据库local-business-copy/snapshot_id不代表bus。合成、历史、实时不互相补齐或静默回退。

目录定义、已配置路由、已发布工具、源连通、窗口有记录、口径已确认是不同事实。live_data_verified=false若来自发现，仅表示本次发现没有验证取数。不能据两条专用路由限定整个报告年份，也不能由表年份推断真实覆盖。

### 独立目录和结构化查询 MCP 的交叉核对

在主网关使用当前授权目录中的完整工具标识。本机提供方为 `epri-catalog` 与 `epri-query`。两个服务都提供 `describe_service` 和 `describe_data_table`，应分别调用各自命名空间下的工具。先确认两项服务身份不同、来源符合预期。每次响应都要复核 `provenance.source_instance` 和 `service_instance`。共享同一业务副本只能验证两种访问方式是否一致，不构成独立来源佐证，也不保证共享事务快照。

1. 目录侧按名称查找，核对分页与同名候选。保留完整 `object_ref`，按该引用读取明细，从 `source_evidence` 取得表与键。来源不匹配时停止，不自行更换来源字段。
2. 在两侧分别核对表和所需列。目录可见性不能代替查询授权。结构化查询侧先预检，确认数据查询尚未执行，核对执行条件及扫描风险。
3. 用同一请求和 `expected_query_ref` 执行。请求或来源变更后重新预检。检查 `query_executed`、`whole_result_returned`、`truncated`、行数及对象键值，避免把截断结果当作唯一命中。
4. 原生服务保留自身的响应结构。即使 MCP 的 `isError` 为假，也要检查 `structuredContent.status` 和 `error.reason`。两个不同的输入错误可能都返回 `invalid_request`，具体原因需结合调用步骤判断。核查日志时用客户端传入的 `client_call_id`、运行标识和调用顺序关联主请求、工具执行与上游调用。上游传输成功不代表业务查询成功。

#### 原生 MCP 的两条授权路径

- 主网关按 `providers` 控制提供方工具的可见性和调用。原生代理入口 `/mcp/services/{service_id}` 单独按 `mcp_services` 控制。工作台提供方下线只收回主网关发布。若要撤销同一调用者对两条路径的访问，须分别核对两项授权。
- Capstone 发现 `gateway_publication_changed` 时停止沿用旧目录。主网关收到过期授权视图时返回 `authorization_view_changed` 和 `executed=false`。在受限授权下，未携带版本绑定的越权请求和未知工具使用相同拒绝信息，诊断原因是 `tool_not_authorized`。
- 工作台下线提供方时，客户端授权保持不变。用下线前版本调用会收到 `publication_changed` 和 `executed=false`。已获提供方授权但未携带版本的调用若命中下线工具，诊断记录 `tool_not_available`。重新上线后应重新发现、预检再执行。单独授权的原生 MCP 代理仍可访问。
- 主网关将注册的 MCP 工具调用放入上游会话队列。出队、读取上游目录和派发工具前都核对该请求的授权和发布状态。若网关已切换发布版本，即使是其他工具变更，也要重新发现。授权按复核时的当前状态判断。直接 MCP 工具调用在派发前被拒绝时，返回 `executed=false` 以及 `publication_changed` 或 `authorization_view_changed`。诊断可能已有 `tool.execute`，但没有 `upstream.mcp`。组合调用中的单项未派发不能证明其余项都未执行。
- 下线或撤销提供方授权时，已经派发到上游的请求仍可能成功返回。按每次请求的终态分别判断。新请求的 `executed=false` 只适用于该请求，不能据此重放之前的调用。未收到先前调用的终态时，先核对诊断记录。
- 查询引用只绑定预检内容与来源版本，不能代替授权。授权变化后重新发现，只有目标工具仍可见时才重新预检和执行。不得因主网关拒绝就自动改用原生代理。

#### 目录与查询服务之间的版本核对

本地 SQLite 联调先核对两个服务各自的实例身份、来源名称和实际文件绑定。在同一组取数中，从首次依赖文件的目录或查询响应开始，逐次核对 `data.source_revision`。目录对象、区域成员、指标定义、两端表结构、查询预检与执行都参与比较。服务说明及静态区域发现和解析跳过。若预检版本不同，停止执行，重新查目录并预检。不得仅凭目标对象名称、编号或总量未变就沿用此前的目录。

`sqlite-v1` 比较仅适用于同机同一组文件，不能用来比较不同主机的副本、达梦连接或其他网关工具的版本。服务授权、区域分页引用与单次查询绑定仍须各自验证。

若任务还要直接读取本机 SQLite 复算，在首次直接读取前就记录文件版本，不能等到首次 MCP 响应才确定基准。联调驱动用同一组只读连接分别跟踪元数据和业务库的 `PRAGMA data_version`。连接之间不比较该数值。每次调用前后及生成回执前复查，任一来源变化就废弃整次核验。此检查限于能直接访问本机副本的验证驱动，远程调用者不能据此推定跨服务事务一致性。

#### 明细与汇总之间中断

1. 核对服务、来源和驱动。独立 SQLite 查询服务返回的 `data.source_revision` 用于比较同组明细与汇总。每个请求仍用自身预检返回的 `query_ref` 执行。将版本与明细保留在受控工作区，未取得汇总时标为未完成。
2. 收到 `service_busy` 且 `error.scope.executed=false` 后，服务恢复时显式重新预检缺失的汇总。仅当版本仍相同才补取汇总，执行响应也要再次核对。若结果未知，先查证，禁止自动重放。
3. 若标记缺失、无效或改变，停止合并。先前证据仅供查证，重新开始整组取数。行数、非空数与合计相同也可能对应不同明细。文件版本相同不能证明共享事务快照。该校验由本仓库 Capstone 联调驱动执行，正式智能体须独立实现。

#### 上游会话中断

主网关通过会话池调用原生工具时，可按请求标识查看诊断终态。以下原因来自网关，不能作为业务缺测证据。

| 诊断原因 | 含义 | 处置 |
|---|---|---|
| `mcp_connect_failed` | 派发前的连接或发现失败，有限重连仍失败 | 检查服务就绪状态，恢复后重新发起请求 |
| `mcp_session_lost_before_dispatch` | 连接任务退出，当前请求尚未进入原生工具调用 | 服务恢复后可发起新请求 |
| `mcp_execution_unknown` | 已进入原生工具调用，无法确认上游是否执行 | 网关不自动重放。按业务凭据查证执行结果，避免重复操作 |

`upstream.mcp` 记录原生工具调用。排队、连接和工具发现期间可能没有该事件。仅凭事件缺失不能推断请求未执行，须核对终态原因。

#### 区域成员与分组计数

- 先用目录服务解析区域范围。读取成员时从首页保留 `scope_ref`，续页传 `expected_scope_ref` 并按 `next_offset` 前进。若返回 `region_scope_changed`，停止拼接并从首页重新查证。分页过程中检查根节点、来源、总数和每个成员的对象标识，名称不能充当唯一键。
- 根节点也计入成员总数。下级按父级字段逐层核对，第一层按根标识过滤，第二层和第三层分别自连接一次和两次。当前结构化查询最多允许两次连接，更深的层级不能据此认定完整。多个根有重叠时需单独处理去重，不能直接相加。
- 每层先按对象标识核对成员与父级关系，再按父级比较记录数和去重标识数。若两者不同，应先排查重复记录和连接放大。即使二者相同，也要检查每个成员是否属于正确的父级。
- 查询结果有截断时不能将已返回的组当作完整集合。调整范围或上限后重新预检，用新引用执行。当前目录的父子关系不能证明历史归属、运行状态、量测覆盖或业务可加性。

#### 从机组清单核对厂站归属

- 先确认两个服务和设备清单使用同一来源，并检查当前查询契约是否支持 `in`。将已验证的机组标识去重后分批，用 `t.ID` 过滤。一次请求的所有 `in` 数组合计最多 100 项，不能传空数组或空值。每批独立预检并使用本批查询引用。输出行数上限无法限制扫描量。
- 从机组的 `ST_ID` 同时左连接电厂和变电站的 `ID`，分别读取 `CONNECTIVE_PG_ID` 和 `PG_ID`。先检查两类厂站合计只有一个匹配，再判断电网归属。提前按区域过滤可能掩盖跨区重号，内连接可能丢失无匹配的机组。
- 逐批检查截断、缺行、重复行、标识集合和归属路径。出现歧义或缺失时不得宣称整份清单归属已确认。复验脚本见 [本机设备查证](../validation/2026-12-13-agent-benchmark.md)。

#### 变压器绕组的两条厂站路径

主网关的 `get_business_object` 对已解析的绕组返回 `data.station_check`。使用 `winding_station_ref` 和 `transformer_station_ref` 比较完整厂站引用。主变引用见 `transformer_ref`，主变侧证据见 `transformer_station_status` 和 `transformer_station_evidence`。直接关系仍在 `data.relations`，并未自动选定归属。

| 核对状态 | 处理 |
|---|---|
| `consistent` | 两条引用一致。该结果不能证明电气拓扑或历史归属。 |
| `conflict` | `partial`，缺口为 `winding_station_conflict`。用两条引用分别读取厂站及其电网关系。 |
| `unverified` | `partial`，缺口包含 `winding_station_unverified`。先检查直接关系的缺口和主变侧解析状态，无法唯一解析时保留待核。 |

执行中若检测到 `source_changed`，重新读取绕组详情。独立目录服务的契约只承诺直接关系，需分步核对。

从绕组读取直接关系 `station` 和 `transformer`，再从主变读取 `station`。结构化查询保留绕组的 `ST_ID`，按 `TRANSFM_ID` 左连接主变的 `ID`，另取主变的 `ST_ID`。两侧分别在电厂与变电站中核对唯一身份，再沿各自的电网字段判定范围。两个直接关系分别解析成功，仍可能指向不同厂站。

- 厂站或电网不一致时，保留两条路径和差异数。分级汇总时单列待核项，避免按两条路径重复计数，也不要自动指定其中一条为权威归属。
- 主变和绕组分别发现指标。绕组的分钟映射不能用于主变。核对年度记录数时按来源区分，宽表行数不能换算为有效分钟数。没有匹配行的结论应限定到已查对象、分区和副本。
- `minimum_missing_record_slots` 只衡量首末记录之间的缺口下界。回答全年覆盖问题时，另查年初至首条、末条至年末的缺口，分别报告无记录和已存空值。跨年对照先核实对象、指标和来源一致。范围外对照只验证查询路径，不能代表区域内设备。

#### 机组指标定义与时窗证据

- 机组指标须同时满足有效对象定义 `1101 / GENERATOR`、量测对象编码 `1101` 和对象表 `SG_DEV_GENERATOR_B`。仅有表名可能混入电网定义。若返回 `metric_object_binding_unverified`，应先核对对象字典，不能以同名或同表指标替代。
- 查询指定编码未返回定义时，只能说明当前对象没有匹配的定义。已返回且未作废的定义若没有 `query_options`，说明当前没有可用的查询映射。单位未确认时保留缺口。独立目录返回的定义也不证明总线可读。
- 有映射时，按采样间隔选择引用并核对来源、时窗、分区和实际样本。只有已执行且完整扫描的相应时窗才能支持无样本的判断。缺少分区、读取中断、无效点或缺点都应保留具体缺口。电厂曲线不能代替单台机组曲线。

- 来源发现若有 `missing_annual_partition`，保留可用分区的证据并列明 `missing_tables`。此时 `scan_complete=false`，日报 `all_windows_queried=false`。历史索引中的 `legacy_scan_flag_corrected` 表示按原记录的缺表清单修正旧标记，未重新查询源库。
- 扫描完整与样本完整分别判断。按来源分别报告期望点数、有效点、空值和缺点。即便另一个来源覆盖完整，也不能替代当前来源的空值。

#### 年度记录与实际样本覆盖

1. 调用 `get_metric_availability` 时按年份、来源分别读取 `record_count` 和首末记录时间。遇到 `partition_missing` 或 `partition_not_connected`，工具返回 `partial`，保留已读取年份。只有已连接并完成查询的年份才可能返回 `no_matching_records`。
2. `record_interval_seconds` 是存储记录间隔。宽表按桶计，长表按原生采样间隔计。`record_span_slots` 为首末记录之间含两端的预期位置数，不含首条之前和末条之后。端点无法解析、未对齐或不确定时，位置数和缺口下限都返回空值。
3. `minimum_missing_record_slots` 取位置数减记录数与零的较大值。它只给出缺失位置的下限。重复记录可能掩盖缺点，整桶为空也计作一条记录。下限为零时仍需按目标时窗调用 `discover_metric_sources`，核对缺点、空值和来源。禁止按首末跨度计算有效分钟覆盖率。
4. 全年问题读取各来源的 `calendar_year_bounds`。按映射时区从当年元旦零时算至次年元旦零时，不含右端。全年有 `record_slots` 个记录位置。`leading_missing_slots` 和 `trailing_missing_slots` 分别计入首条之前与末条之后的位置，两者加上首末之间的缺口下限即 `minimum_missing_slots`。端点无法核实或越出分区年时，整个对象为 `null`。该统计仅适用于所查分区，不能排除其他分区存有同年的记录。
5. 若已确认年表每行代表一小时，且 `V00` 至 `V59` 是 60 个分钟字段，可按对象、指标过滤并按来源分组。每批同时查询总记录数和各列非空数。核对两批来源集合、记录数和来源版本后再合并。零计入非空值。仅按已返回的记录计算空值个数，缺失的整小时单独列出。
6. 逐列计数无法还原每个小时的空值分布。要报告全空小时或部分空值小时，须另行逐行核对分钟字段和时间戳唯一性。非空数不代表数值质量合格，不能据此代替分钟时窗核验或推算机组出力。

#### 原始序列和统计的空窗处理

| 缺口原因 | 证据和处理 |
| --- | --- |
| `missing_annual_partition` | 请求范围缺少年度表。查看 `scope.missing_tables`，保留可读区间的有效点，不能推断整个时窗无记录。 |
| `no_records` | 当前对象、指标、来源和时窗未观测到样本，不能外推到其他来源或时窗。 |
| `no_valid_samples` | 收到样本但有效点数为零。核对 `received_points`、`valid_points` 和分来源覆盖报告，禁止按零出力处理。 |

没有有效值时查询返回 `unavailable`。跨年仍有有效点时保留这些点并返回 `partial`。统计外层可能只提示 `query_partial`，具体缺表范围见对应子结果的 `gaps`。有效零值参与计数。

数据库原始序列读取 `calculation`，统计请求读取对应子结果的 `calculation`。其中 `invalid_points` 为收到但无效的点数，`unobserved_points` 为预期采样网格上未收到点的位置数。旧字段 `missing_points` 保留预期点数减有效点数的口径，最小为零。偏离网格的点单列于 `off_grid_points`，不能填补网格上的缺口。对齐桶的同名字段口径见下节。

#### 多来源对齐和日报复查

- 对齐时按每个请求的指标引用和来源标识检查 `series`。即使一条序列没有有效值，也要保留该序列。对齐桶中的 `invalid_points` 记录已观测但无效的点，`missing_points` 记录没有观测点的位置。缺表或读取失败时，还需按该序列的 `gaps` 判断原因。
- `common_coverage.complete_bin_indices` 是所有请求序列均完整的时间桶序号，从 0 开始。同一时刻某个来源缺点或无效时，其他来源的有效值只能用于各自的独立结果。
- 日报的 `all_windows_queried` 表示请求时窗是否都完成扫描。判断样本覆盖仍要看每个来源的 `coverage`。命中缓存时沿用原始查证结果及其来源时间，不能当成重新读取。

日报的 `data.items[]` 和历史索引的 `data.entries[]` 都提供 `assessment`。先读取本窗 `scan_complete`，再按 `sample_status` 判断。字段解释可从两个工具的 `usage.sample_quality` 获取。

| `sample_status` | 可用结论 |
|---|---|
| `complete` | 本窗已报告的来源均完整。不能据此推断其他来源存在或所有日期都覆盖同一批来源。 |
| `incomplete` | 扫描完成，至少一个已报告来源采样不完整。按来源核对缺测、空值、重复和偏离采样网格的点。 |
| `no_records` | 扫描完成且没有返回来源。不能将该窗作为零值参与计算。 |
| `unverified` | 未能核实覆盖。检查 `result.gaps`、`result.data.missing_tables` 和来源的 `coverage.reason`，不要推断无业务记录。 |

`reported_sources` 和 `complete_sources` 分别统计该窗返回的来源和其中证实完整的来源。旧回执缺少来源列表时，两项均为空。历史索引仅解释原观测，`live_data_revalidated=false`。需要重新读取时用日报 `cache_mode=refresh`。跨年窗口若前一天没有记录、后一天缺年表，只能对前一天报告无记录。

#### 按来源复算发电有功日均值

以北京时间自然日、等间隔一分钟的 MW 采样为例。先核对指标、单位、来源、采样网格和版本。每个来源单独计算，零值参与，空值和未观测位置不补零。出现重复、冲突或偏离网格的样本时先核对质量，不套用以下核验结果。

- **各来源有效分钟均值**。分别请求 `query_object_series` 的小时和日统计，取 `count` 与 `mean`。核对每小时有效数之和等于当日有效数。用各小时均值乘该小时有效分钟数，求和后除以当日有效分钟总数。有效数为零的小时不参与，整日无有效分钟时不报告数值。小时样本数不等时不能直接平均各小时均值。
- **共同有效分钟均值**。逐个时间戳核对两个来源，只保留两边都有效的分钟。每边仍使用自己的原始数值，分别计算均值。报告各自有效数、共同有效数和因配对排除的有效数。没有交集时不报告配对均值。

含空值日保留覆盖不足的说明。均值只描述选中的有效采样，不能直接作为整日发电量。配对改变了样本范围，即使均值相同，也应保留对应的分母。

#### 先核对整批来源版本

日报与历史索引都返回 `data.source_revision`。它对应主网关的来源、快照、驱动标识和量测映射。核对成功项的 `metric_ref.revision` 及各次请求的来源版本，再按窗组合。同一页索引续读还须保留 `index_ref`。独立 MCP 的 `sqlite-v1` 摘要有自己的计算范围，不能和主网关的字段直接比较。

- 外层 `source_changed` 表示请求期间检测到来源变化，本次不返回可拼接数据。丢弃这批结果，重新发现指标，核实映射后按新版本从头查询。读取历史索引也从首页重新开始。
- 若整批来源稳定，只有子项返回 `metric_revision_changed`，则按下节处理过期引用。恢复后若发现来源版本变化，不能和原批次的成功项拼接。

SQLite 版本检查包含业务库、元数据库及非空 WAL 文件的文件标识、大小和修改时间。空 WAL 和共享内存文件不参与。版本一致不保证多个请求共享数据库事务，也不能据此推断其他数据库驱动可以识别每次写入。

#### 只处理日报中未完成扫描的窗口

`get_metric_coverage_report` 返回 `partial` 时，保存已完成的子结果，读取 `data.incomplete_windows`。每项的 `query_index` 从 0 开始，定位原请求的 `queries`。用序号及该项的 `start_time`、`end_time` 一起匹配 `data.items[]`，从 `result.gaps` 查看完整原因。单独提交一个窗口时，新请求的序号从 0 重新计算。跨请求关联须保留原序号和时间边界。

| `action` | 处理方式 |
|---|---|
| `rediscover_metric` | 过期或无效引用需重新调用 `list_object_metrics`。核实对象、定义、单位和采样间隔后，用新引用查询该窗。若快照已更换，先检查旧结果是否仍适用于任务，不能跨版本直接拼接。 |
| `split_window` | 来源超时或样本数超限。缩短该窗，保持相邻左闭右开区间无重叠。 |
| `retry_window` | 报告预算耗尽。将该指标时窗单独提交。 |
| `check_partition` | 先核对缺年表清单。恢复后按窗刷新。 |
| `inspect_gaps` | 先查该项错误与来源状态，再决定如何恢复。 |

已完成扫描的 `no_records` 和 `incomplete` 不进入清单。清单为空只说明各窗均完成扫描。若整个请求在参数校验阶段被拒绝，先根据外层错误修正请求。

#### 日报与索引是否指向同一次观测

保存日报各项的 `observation_ref`、`metric_ref`、起止时间、原始 `result` 和整份报告的 `source_revision`。首次读取索引时就要按来源版本、指标和时窗匹配，并核对两端非空的 `observation_ref`。同一来源版本、同一窗口、相同内容甚至相同观测时间，都可能来自不同次扫描。

| 情形 | 应如何处理 |
| --- | --- |
| 标识一致 | 继续核对原结果、缺口和质量判断。命中索引不代表重新查过源库。 |
| 标识不同 | 保留两份证据，分别标明原日报与当前索引。不得用当前索引覆盖原回执。 |
| 未找到条目或任一标识为空 | 无法确认同一次观测。保留原回执，必要时明确重新扫描，另存新回执。 |

`ok` 或 `partial` 子结果在新扫描时分配标识，失败项和未带标识的历史索引记录为 `null`。命中缓存沿用原标识。`refresh` 重新扫描并尝试更新缓存与索引。`bypass` 跳过结果缓存，仍可写入索引，因此之后的缓存命中可能与当前索引不同。`cache_written` 和 `index_written` 分别表示本次是否写入结果缓存和索引。命中缓存时两项均为假。两处写入各自独立，任何一项成功都不能保证条目持续保留。延迟返回的窗口仍携带原观测，写入时若已有更新的观测就跳过该处写入。重查时逐窗比对 `observation_ref`。缓存从扫描完成时计龄。时间相等时各处以最后写入为准，跨主机时钟偏差可能影响顺序。`index_ref` 只用于核对分页期间的选择集。

遇到存储故障时，按窗口保存原回执，再决定是否重查。

- `data.cache_storage=memory` 时，`cache_written=true` 只说明写进当前进程的内存。已配置的历史索引仍可独立读写。进程重启后可能命中降级前的磁盘记录，跨进程或重启后都要核对 `observation_ref`。
- `index_written=false` 时，索引可能仍是上次的观测。先核对首页和原回执。需要让两处对应同一次新观测时，待存储恢复后仅对目标窗口执行 `refresh`，检查两个写入标志、存储方式和重新读取的标识。原回执单独留存。
- 未配置持久缓存路径时，索引返回 `coverage_index_not_configured`。此时保留日报，不重复刷新。

#### 日报与索引的授权范围

量测日报和历史索引按当前数据提供方授权。两个主体都有同一提供方权限时，同一来源、指标和窗口可以命中同一份日报缓存，也可核对同一条历史记录。调查主体不同不会自动划分业务数据。需要按主体隔离的材料不能仅靠设置不同的调查主体来隔离。

收到 `gateway_publication_changed` 或 `authorization_view_changed` 时，停止使用旧目录，重新发现当前可见工具。工具不可见时停止调用。缓存模式、已知工具名、`metric_ref`、`observation_ref` 和 `index_ref` 都不能授予访问权限。恢复授权后，先重新取得工具契约，再按原筛选与分页引用续读。期间若有刷新，按下节处理分页失效。

已派发的本地日报刷新可能在撤权后继续扫描后续窗口、写入共享缓存和索引，并向原调用方返回结果。不能将撤权当作取消在途调用。撤权后新发起的请求仍需通过当前授权检查。获授权的其他客户端在刷新完成前可能读到旧观测，应按窗口比对 `observation_ref`。该行为仅在本地 SQLite 日报路径验证，不能外推到尚未派发的上游 MCP 排队请求。

#### 持久化覆盖索引续页

1. 调用 `list_metric_coverage_index`，可用当前 `metric_ref` 筛选。首页保存 `index_ref`、`source_revision` 和 `total_entries`。同一指标和时窗再次刷新时，索引替换原观察记录。
2. 保持筛选，将上一页的 `next_offset` 与首页的 `index_ref` 分别传入 `offset` 和 `expected_index_ref`。允许调整页大小。未传引用时仍可按偏移量查询，但并发更新可能导致重复或漏读。
3. 遇到 `coverage_index_changed` 时丢弃已拼接的页，从首页重新读取。遇到 `metric_revision_changed` 时先重新发现指标。按指标筛选时，其他指标的刷新只有在造成当前记录被淘汰等实际影响时，才会使当前引用过期。
4. 遇到 `coverage_index_unavailable` 时保留原回执和分页位置。`gaps[0].scope.recovery=retry_same_page_after_recovery` 表示待存储恢复后，用原筛选、页大小、偏移和分页引用重试失败的那一页。若收到 `coverage_index_changed`，按第 3 步重读。等待期间不要推进偏移或刷新日报。
5. 遇到 `coverage_index_invalid` 时停止拼接。`gaps[0].scope.recovery=repair_index` 表示需要检查和修复索引。保留已取得的独立回执，修复后从首页重新核对。上述故障均无可用数据页，不能计为零条记录。
6. 读取结果是历史观察。检查 `observed_at_epoch` 和原始子结果的 `provenance`、`gaps`。没有索引条目无法证明源库没有数据。需要重新查证时对目标时窗调用 `get_metric_coverage_report` 并指定 `cache_mode=refresh`，随后重新读取首页。

## 2. 发现、契约与缓存

任务选中此服务后再initialize。支持渐进发现v1时，使用握手声明的轻量分页目录定位工具，按需取得精确input_schema/output_schema和usage；不拼接工具公开名称。已有同版本缓存则复用，避免SDK隐式tools/list；参考客户端用公开send_request并保留Schema校验。

缓存至少区分实例、授权视图、工具身份和精确工具版本。publication_revision、单工具版本、summary_revision和旧全局contract_revision用途不同，不能互换。调用携带扩展版本约束，版本或授权变化时更新快照后重新评估计划；已执行的非幂等源请求不能因此原样重发。标准客户端可用discover_gateway/describe_gateway_contract/check_gateway_contract。

摘要足够时直接读精确输入契约；组合不清楚才补usage，解析结构需要时取输出契约。unknown_fields不猜，truncated_fields按需补读。输出Schema缺失的原生MCP保留内容及未知，不伪造结构保证。

## 3. 选择与组合

按问题、语义、源策略和实测成本选择目录、专用业务、结构化查询或只读SQL；不要依次失败后才使用通用入口，也不越过提供方权限。bus已有自己的目录和通用查询；独立目录/查询MCP是可选且另行授权的服务。

| 引用 | 使用边界 |
|---|---|
| 生产query_ref | 明确量测查询；用于生产fetch、生产探索或匹配的源聚合任务 |
| bus_query_plan的query_ref | 仅用于对应结构化/SQL execute，不能直接当量测query |
| dataset_ref | 时序制品；计算前核对kind、series_kind、来源、指标、单位、窗口和步长 |
| result_ref | 保存位置；可能是records、analysis、events、dataset等，不是通用时序参数 |
| 探索plan_ref | 预算及覆盖账本；不能交start_measurement_analysis |
| 分析/聚合/特征plan_ref、job_ref | start创建任务，显式advance推进，get只读；检查任务state而不只看外层status |

原始源端records可通过convert_bus_records_to_measurements声明准确字段/槽位、身份、时间和单位依据后转dataset；派生网关records不适用。不得仅因都有result_ref就随意串接。已有制品优先在网关复用，只按需读取摘要与少量证据。

### 区域成员和设备清单分页

1. 对已登记的区域调用 `resolve_region_scope`。对具体电网调用 `find_business_objects`，确认对象后使用完整的 `object_ref`。目录归属不能证明历史归属、设备在运、量测覆盖或统计口径。
2. `get_region_members` 和 `list_region_objects` 各自从首页开始。续页保持原区域和对象类型，把同一工具上页的 `next_offset` 和 `scope_ref` 分别传入 `offset` 和 `expected_scope_ref`。当 `next_offset` 为空时停止。
3. 设备清单的 `region_scope_ref` 用于核对成员范围。清单续页仅使用清单自己的 `scope_ref`。遇到 `region_scope_changed` 或 `inventory_scope_changed` 时停止拼接，核对来源、区域和类型，再从对应首页重新读取。保留旧页作为独立证据。

### 数据库量测的来源和单位

1. 用完整的对象引用调用 `list_object_metrics`。核对指标、是否作废、单位和采样间隔。出现 `metric_revision_changed` 时，用原对象重新发现并核对口径，勿仅替换版本字段。
2. 用相同的指标引用和半开时间窗口调用 `discover_metric_sources`。分别核对各来源的有效点、缺失、冲突及覆盖。发现多个来源时须根据业务依据显式选源。依据不足时保留候选，不能只按列表顺序选取。
3. `query_object_series` 返回 `ambiguous_data_source` 时，整个窗口的结果不可用。即使各分片各自只有一个来源，也不能把不同来源的分片拼成一条曲线。按来源分开查证，保留各自的 `data_ref`。
4. `provenance.source_selection` 中的 `explicit` 表示请求指定了来源，`single_observed` 表示窗口内只观察到一个有标识的来源，`unspecified` 表示没有指定且未确认唯一来源。采样功率均值与极值使用原功率单位。缺少区间均值和时间覆盖依据时，不折算电量。

### 同一来源的统计复用

- 数据库量测的 `data_ref` 标识序列定义。同一来源的不同时间窗可能有相同的 `data_ref`。查证具体结果时还需核对窗口、来源、版本、单位、覆盖及请求标识。后续查询仍需传入发现得到的完整 `metric_ref`。
- 原始点始终直读。只需统计时，在一次请求中列出所需统计项。后续调整统计项或缩短窗口可用 `cache_mode=use`，网关按月复用有效样本。统计命中仍会校验定义和字典，不能据此断言没有数据库访问。
- 查看 `data[0].result` 的 `calculation.cache.fetched_intervals` 和 `provenance.source_query_ids`。首项为本次补取的区间数，后者在复用时列出采样请求。完全命中时区间数为零，本次仍有独立的 `request_id`。部分命中需同时保留历史和本次取样依据。
- 数据或元数据的快照版本变更后，旧数据库指标引用会返回 `metric_revision_changed`。重新发现定义、来源与覆盖，不跨版本拼接。升级到本次版本后也需重新发现旧引用，旧月缓存、覆盖报告与覆盖索引不再命中。

#### 指标发现、原始时序、统计和对齐使用同一来源版本

主网关的数据库量测工具使用与覆盖日报相同的来源版本。比较不同工具的结果时，先核对版本，再核对对象、来源、单位和时间范围。

| 工具 | 版本核对位置 |
|---|---|
| `list_object_metrics` | `data.definition_revision` 与每个可查询选项的 `metric_ref.revision` |
| `discover_metric_sources`、`get_metric_availability` | `data.source_revision` 与输入的 `metric_ref.revision`，缺年表时也要核对 |
| `query_object_series` | `provenance.source_revision` 与输入的 `metric_ref.revision` |
| `query_database_series` | `provenance.source_revision`，同时核对映射、对象与指标标识 |
| 上述两个工具的统计响应 | 外层版本与 `data[0].result.provenance.source_revision` |
| `align_object_metrics` | `data.source_revision`、各项 `data.series[].provenance.source_revision` 及其输入指标引用版本 |

指标分页先核对 `stable_ordering`。续页保持原对象、查询和筛选条件，将首页的 `definition_revision` 作为 `expected_definition_revision`，上页的 `next_offset` 作为 `offset`。分页期间收到 `metric_revision_changed` 或 `source_changed`，丢弃已读页，回到首页重查。版本只标识来源和映射，无法识别客户端更换了筛选条件。独立目录 MCP 使用自己的契约。

执行中检测到来源变化时，整窗返回 `source_changed`。重新发现指标，核对定义和单位后重查整个窗口。对齐需要重新查询所有参与项。不能将已经读到的月份、单项统计或共同覆盖桶与新版本合并。升级前未做分段版本核对的数据库月缓存不再复用，首次查询可能重新取样。

#### 跨月或扩窗时核对取样请求

1. 先检查 `calculation.cache.intervals_complete`。为控制回执大小，`intervals` 按时间最多返回前 64 段，`interval_count` 是总段数。明细不全时应缩短查询窗口再查证。新查询有独立的请求标识，不能将其当作旧请求的完整明细。
2. 每段的 `start` 和 `end` 是与本次请求相交的左闭右开区间。`source_query_id` 和 `acquired_at` 对应该段的取样请求及获取时间。`reused` 区分已有样本与本次补取。多个时间段可能来自同一次取样请求。复用时，外层来源摘要 `provenance.source_query_id` 与 `source_queried_at` 指向最早获取的输入，时间顺序以段明细为准。
3. `stored` 表示处理该月时已在缓存中或成功写入。月份的 `stored` 只有在本次涉及的各段都已保存时才为真。全空补取段不保存，下次仍需重查。缓存到期或容量淘汰可能影响后续复用。
4. 每段按本次裁剪后的范围统计应有点数 `expected_points`、收到点数 `received_points`、有效点数 `valid_points`、无效点数 `invalid_points`、偏离采样网格的点数 `off_grid_points` 和未观测点数 `unobserved_points`。整小时未收到记录和收到 60 个空值都可能命中已有缓存，前者未观测 60 点，后者无效 60 点。业务完整性仍需核对 `calculation.coverage`、质量计数和 `gaps`。例如从 6 月 1 日零点向前扩三分钟，5 月末三分钟可能来自本次请求，6 月初五分钟可能复用早先请求。

跨年时，按映射时区把元旦零点计入新年。对照 SQL 用左闭右开范围取行，再校验时间戳对齐和唯一性。相邻年表即使同为整点，也可能分别存到秒和微秒，直接比较时间文本会漏行。若上一年末的独立补取段全空、新年段已有缓存，缩窗可返回 `partial_hit`。分段核对空窗是否重新读取、新年段是否保留原取样请求及获取时间。空窗如已包含在更大的有效缓存段内，也可能直接命中。

#### 读取量测质量口径

在发现摘要的 `semantics.composition_constraints` 查看缺测口径，按当前修订读取用法分段的 `usage.sample_quality`。标准调用用 `describe_gateway_contract` 的 `section=usage`，渐进式读取用当前工具的 `usage` 分段。工具契约修订变化后重新获取语义，即使输入输出 Schema 未变也不能沿用旧说明。

| 工具 | `missing_points` 的含义 | 另需核对 |
|---|---|---|
| `query_object_series`、`query_database_series` | 应有点数减有效点数，最低为零 | `invalid_points`、`unobserved_points`、`off_grid_points` |
| `discover_metric_sources` | 每个来源网格上未观测的位置数 | `scan_complete`、`null_points` 和冲突计数 |
| `align_object_metrics` | 各序列每桶未观测的位置数 | `source_status`、`invalid_points`、冲突计数和共同完整桶 |

#### 按自然时段核对单指标统计

使用 `query_object_series` 按小时、日或月统计时，先取 `data[0].result`。若整窗不可用，按其 `gaps` 和 `calculation` 报告原因，不补造统计桶。有结果时查看 `data.summary` 与 `data.points`。

- 每桶的 `start_time`、`end_time` 为北京时间自然边界，`window_start`、`window_end` 为与查询窗口相交的左闭右开范围。`partial_bucket` 只表示边界被裁剪。样本是否齐全由该桶的 `calculation.coverage` 表示。
- `statistics.count` 只计有效值。遇到零个有效点，均值和极值为空。结合 `invalid_points`、`unobserved_points` 及整窗分区缺口解释原因。这里的 `missing_points` 是应有点数相对有效点数的缺口，与多指标对齐的同名字段口径不同。
- 按有效点数加权复核整窗均值，跳过无有效点的桶。取样区间与统计桶可能有不同边界，应按各自时间范围核对原始点，不能按数组位置配对。

### 多指标对齐与共同覆盖

- 跨年缩窗时保留整窗选定的对象、指标和来源。某一半窗来源发现为空时，先核实扫描完成且无缺表，再用原来源核对该时段。按所有来源完整桶的交集计算共同分钟，不能只保留有记录的来源。两个半窗分别从 0 编号，合并前按时间对齐。
- 调用 `align_object_metrics` 时，每项都要给出完整 `metric_ref` 和明确的 `source_id`。使用带时区的左闭右开窗口。桶宽必须是各项原生采样间隔的整数倍，窗口从共同采样边界开始并包含整桶。
- 每条序列的 `sample_seconds` 为原生间隔。每桶的 `missing_points` 只计未出现的采样时刻。空值、冲突、偏离采样网格和额外重复记录分别计数。缺测桶可能有样本均值，请同时检查 `complete`。相同值重复出现只贡献一次，重复仍导致覆盖不完整。
- `common_coverage.complete_bin_indices` 从 0 开始，仅列出所有序列均完整的时间桶。使用同一索引分别查看每条序列的起止时间、均值和极值。先检查各项 `source_status`、`gaps`、单位和来源证据。共同覆盖不能证明业务口径一致，也不能证明不同采样间隔的每个采样时刻相同。
- 例：两条序列分别每 60 秒和 120 秒采样，按 120 秒对齐。每个完整桶应分别有 2 个和 1 个有效点。不能把慢序列的单个点复制成两点，或把样本均值直接折算为电量。

### 同指标多来源数值核对

- 固定同一对象、指标、单位、来源版本和时区。按来源与采样时刻配对，先排除重复、偏离时间网格或来源不明的记录。缺行、已存空值和零分别计数。
- 共同完整桶说明各方在该时段有完整采样。比较原始值时，读取 `query_object_series` 的 `source_value`，按十进制数值比较。不要用对齐桶的浮点均值证明原值精确相等。分别报告双方同为零、相等非零、单侧为零、非零异号及同号不同值。
- 统计连续时段时，保持来源顺序固定，按本地日历分钟判断相邻性。整点换行可以连续，缺行、任一空值或类别变化都会断开。按年统计时在年界截断。最长段如有并列，报告并列数和抽查规则，复核段内每分钟及两侧可查证的相邻位置。
- 若业务未约定容差、方向和权威来源，只报告数值差异及比较范围。不按相等率选择来源，不自动换算方向或跨来源补点。抽查结果不能直接外推全年。

## 4. 长范围、预算与失败

七天是单个量测源查询边界。split_long_range=true可准备同一明确年表内最多366天的不重叠query_refs；先prepare，再规划预算。不同指标分别规划，引用数、源请求数、展开样本数和输出组数分开核算。跨年选择明确已配置年表；不自动猜表或保证不同路由指纹可直接比较。

超过直接计算预算时用检查点聚合或特征。当地日统计须显式给bucket_origin对齐带时区午夜，默认UTC；固定秒宽不是自动日历。均值按sum/count合并；持续时间、积分、爬坡保留跨片状态，不把局部最长时长相加。超过单任务预算后分任务仍须保留边界，当前没有任意跨任务连续状态合并工具。生产探索额度只约束显式关联fetch，不是整个研究的全局配额；Capstone另记全任务成本。

源错误先读reason/message、stage、request_sent/source_outcome、elapsed/timeout、可复用引用和retry_policy。连接未建立不等于无数据，超时不证明远端取消。同页失败/未知不盲重试，源聚合不确定请求停止；恢复网络或修改合法范围后再明确规划。缺页、缺测、截断和未知单位不提升为完整。

恢复保存：任务目标、源与环境、契约版本、准确输入、当前累计分支、计划/任务/输出引用、预算、失败状态及下一步。先核对上下文，再恢复；不因重连重新取全部数据。引用是证据地址，不是逐用户授权令牌。

## 5. 交付及材料导航

每条定量结论关联对象/指标/实际窗口、单位依据、dataset/result引用、请求诊断request_id、算法和覆盖结论。事实、计算结果、解释线索、待验证问题分别表达；目录/缓存/多个接口访问同一底层数据不算独立证据。源业务内容留在授权环境，不直接交外网模型。

| 需要解决的问题 | 按需阅读 |
|---|---|
| 本机推理服务的上下文预算 | [本地模型推理说明](Capstone本地模型推理说明-2026-11-23.md) |
| 迎峰度夏报告如何组织 | [任务指导](Capstone迎峰度夏分析任务指导.md) |
| 适配握手、缓存和版本约束 | [渐进发现协议](Capstone渐进契约发现协议-v1.md)与[scripts/progressive_mcp_client.py](../../scripts/progressive_mcp_client.py) |
| 参数示例、引用与失败细节 | [调查与长程执行指南](Capstone服务总线调查工具与长程执行指南.md)；精确参数仍读运行契约 |
| 为什么这样组合 | [Provider设计逻辑](服务总线Provider设计逻辑与组合使用指引.md) |
| 宿主与注册实现 | [网关架构](../architecture/数据网关架构设计.md)、[契约发布设计](../architecture/工具集契约与发布设计.md)；开发者参考 |
| BI方法与未实现建议 | [研究稿](../research/2026-11-06-BI实践与服务总线探索设计.md)；不要求每次任务加载 |

流程验收、模型自主编排、Capstone实际适配器联合验收和真实业务覆盖分别记账，不互相替代。

## MCP 服务命名与实例识别

- 握手 `serverInfo.name` 固定为 `sgai-grid-data-gateway`，所有实例一致。
- `serverInfo.title` 为 `业务数据网关 · <实例名>`，实例名取部署环境名称。
- 客户端通过 `capabilities.experimental["data-gateway/identity"].instance_id` 区分实例，不以名称或地址作为唯一身份。
- 更新部署保留已有 UUID；新建独立实例使用独立状态目录生成新 UUID，不复制原身份文件。
- Python 包名及启动命令仍为 `data-gateway`。现有运行实例需随下一次部署生效。
