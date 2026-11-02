# 电网模型数据契约：data-gateway 对 Capstone 的设计回复

日期：2026-10-26。状态：用户已要求按网关侧设计推进；首期接口已完成本机实现和联调交付，实际范围以文末交付记录为准。

回应：`capstone/docs/superpowers/specs/2026-10-26-purpose-grid-model-gateway-handoff.md`。

用户最新优先级：先支持类似 IEEE-39 的电气拓扑及分析计算结果展示。绘图完全属于应用层；网关提供模型数据支持。IEEE-39 截图是使用场景示例，不要求网关生成图形或复制其界面。

## 1. 回复结论及职责约定

接受 Capstone 关于用途分离、设备/端口/连接/分组分离、共同版本基线、有界分层读取及未知状态保留的方向。首期集中交付电气结构数据和结果定位所需身份；潮流/优化的完整用途扩展后续独立验收。

- data-gateway：模型与范围发现、源设备及连接语义、来源和缺口、版本化读取、用途输入准备度、原生模型包及模型元素身份映射。
- Capstone：当前指令用途判断、Authority 调用、计算、布局、图符、显示层级、交互、结果解释、着色与任务图层保存。
- 结果由计算 Authority 产生和保存；网关不新增结果上传、求解、排序最高负载线路或图层服务。
- 浏览器仅访问 Capstone 的受保护后端；不传递数据库凭据，不允许浏览器指定网关上游地址或任意查询。
- 源连接图可以显示未知状态与接线缺口；计算结果图必须绑定实际参与计算的模型修订。两者可关联，但不能在没有映射时自动互相替代。

双方可立即按本文的数据边界准备研发。新增接口调用以实际工具发现、schema和部署记录为准；不得仅凭设计部分判断部署能力。

## 2. 实现审阅与提案修正

| 项目 | 当前代码事实 | 设计处理 |
|---|---|---|
| 模型发现 | `NetworkModels.discover` 当前固定全网与六区域；简表不提取业务模型 | 保持轻量，新增注册表接口层；首期仍只登记已有七范围，不宣称已接任意新模型 |
| 原始接线 | `topology_views.py` 有连接节点、源连接、线路端子及绕组归属 | 新契约区分电气连接与构成关系，不能沿用普通边渲染语义 |
| 站点视图 | `level=station` 删除连接节点及关联边 | 仅称站内设备目录；不能当站内完整接线 |
| 站内设备读取 | `level=equipment, selected_object_id=station:<ID>` 保留连接节点 | 可先做兼容实测；受电压选择及当前抽取边界限制，不承诺完整站内接线 |
| 端序 | 原始 topology 行保存在 `source_records`；现有投影排序去重 FIRST/SECOND | 新适配器保留字段槽位与源行；FIRST/SECOND 不自动等于高/低压或潮流方向 |
| 分页 | 现有节点/边分别偏移，view_ref 拒绝版本不匹配 | 这是传输分页；内部仍抽取和组装范围，不能宣称有界按需源读取已完成 |
| SQLite版本 | cache_identity 使用本地文件路径及 inode/size/mtime | 仅供进程缓存失效，不直接作为跨部署模型修订；建立持久化清单和内容摘要 |
| 达梦版本 | cache_identity 只有连接目标身份，无数据修订；抽取分次开启会话 | 当前不能证明事务一致性，旧 view_ref 不足以证明在线数据未变化 |
| 模型构建 | 审阅时build只允许SQLite | 按用户D30调整：取消强一致前置限制，捕获结果与事务一致性分开；达梦真实环境待联网验收 |
| 用途 | 公开 build/inspect 接受 topology/power_flow/demo_power_flow；内部有 linear_opf 检查 | 内部检查不是正式优化契约；优化首期返回 unsupported |
| 结果映射 | 包内有 source-model、场景和 node_map；缺统一的引擎元素映射清单 | 新增完整可验证映射，不能以名称或 DataFrame 行位置猜源对象 |

Capstone 文档的华北页数、对象数和缺口数作为其已保存响应的证据保留。本次未重放这些调用，不将其数字声明为当前部署最新结果。

## 3. 方案选择

| 方案 | 优点 | 代价/限制 | 结论 |
|---|---|---|---|
| 继续扩充旧 nodes/edges | 改动少 | 设备端口、计算母线与显示分组语义易混淆 | 只用于兼容阶段 |
| 保留旧工具，增加统一的版本化模型读取契约 | 身份及版本统一，源接线与计算模型可明确区分，可独立演进 | 需要注册表、冻结读模型和映射清单 | 推荐 |
| 网关直接输出布局/图层或承接应用计算结果 | 可直接耦合某个界面 | 越过网关职责，强耦合应用 | 不采用 |

## 4. 核心数据模型

### 4.1 共同身份与修订

- `model_ref`：配置注册的逻辑模型身份；不含数据库地址、路径或凭据。适配器类型决定如何取得模型，不按名称/North 等字符串选择算法。
- `model_revision`：冻结模型基线引用，由源清单修订、选取规则/范围及适配规则修订确定。结构相同而来源不同的基线仍可区分。
- `source_snapshot_ref`：服务端保存的源清单引用。清单包含实际使用的表/批次摘要、导入版本、源采集时间范围、缺表及一致性说明，不冒称全库单事务快照。
- `selection_ref`：模型范围、工程筛选、电压策略、边界策略和规则版本的摘要。选择站点等下钻属于子视图过滤，不改写父模型选择基线。
- `view_ref`：共同基线 + 表示 + 子范围/过滤器 + 契约及投影版本生成的固定读取引用。
- `artifact_ref`：已有模型包引用；新增清单补充实际文件哈希、共同基线、场景修订、转换版本和实际引擎版本。

对象身份由源命名空间、来源表/类型和源主键产生。沿用现有稳定对象 ID 的地方保留 `legacy_object_ref`；新端口有独立规则版本。相同模型跨部署以清单摘要核对，不比较本机文件路径。

### 4.2 两种表示，独立于显示层级

1. `source_node_breaker`：源设备接线。含设备、端口、连接节点和构成关系；未知位置保留 unknown。不从未知开关状态生成运行电气母线或电气岛。
2. `calculation_bus_branch`：某个明确计算模型修订的母线、线路和变压器等结构。必须来自实际构建产物及其映射，不从源图布局、节点度数或电压排序猜算。

IEEE-39 一类模型若本来就是母线—支路模型，Capstone 直接使用该 Authority 的结构与身份。网关不为已有 IEEE-39 重建一份副本。由网关交付的模型则提供相同语义的结构与身份映射，供 Capstone 适配为自己的统一 scene。

首期读取契约支持 `source_node_breaker`；网关计算包的 `calculation_bus_branch` 随产物映射切片发布，要求带映射的就绪产物。Capstone 不须等待计算模型就绪才展示源设备接线。

### 4.3 源接线的记录流

| 流 | 数据及约束 |
|---|---|
| devices | id、kind、source_kind、name、source_ref；站点/电压层归属及依据；in_service 与开关位置独立 |
| ports | id、device_id、identity_origin、source_ref、source_slot、sequence、role、quality_ref；sequence/role 未核准为 null |
| connectivity_nodes | 原始连接节点身份、源记录、已知电压及归属证据；允许归属缺失和跨站冲突 |
| connections | id、port_id、connectivity_node_id、source_ref、quality_ref；只表达端口到源连接节点的关联 |
| device_relations | 绕组属于变压器、线路端子属于线路等构成关系；明确非导通边 |
| groups | 站点/已核准电压层等容器；父级、成员数及读取引用；不承诺缺少权威依据的间隔分组 |
| boundaries | 跨子范围对象/端口、原始两端引用、未加载或排除原因、继续读取引用 |
| issues | 对象级缺表、缺接线、重复、多值、冲突及源字段依据；独立分页 |

SG_DEV_ACLINEEND_B 的源线路端子保留源 ID，同时保留其属于线路的事实。其它设备没有源端子表时，只能从源关系字段产生 `identity_origin=derived_incidence` 的结构端口。端口稳定键包含设备身份、源关系身份和 FIRST/SECOND 字段槽位，不以排序后节点序号作端口身份。

同一节点出现在两个字段时保留两条有来源的关联及可能重复问题；不同源行也不得被 dict 覆盖。未知槽位语义不能解释为高/中/低压侧。变压器本体—绕组采用构成关系，绕组端口保留实际源接线；多端接线和异常均不任取第一条。

源行缺失不生成虚构的源端子。仅做结构引用时标明 missing_source_record，不声称已核实设备。接地隔离开关不生成“额外普通母线”或隐含导通关系。

开关位置：`value=open|closed|unknown`，附 `origin`、`verified`、`observed_at`、`source_ref`。场景提供值标记 client_scenario，演示假设标记 demo_assumption。RUNNING_STATE、带电状态、位置和质量分别表达。历史事件不能在无基准位置和冲突解决证据时补成全时点状态。

## 5. 版本化 MCP 接口约定（本机联调20261026-05已发布）

选择新增两个工具，保留现有工具及其默认参数、nodes/edges 语义。

### 5.1 open_network_model_view

输入：`model_ref`、`representation`、可选 `expected_model_revision`、`selection_ref`、`parent_view_ref`、`target`、`boundary_policy`、`selection_profile`、`refresh_source`。target 为模型根、已返回的组/站点/设备引用；不接受自选上游地址或任意 SQL。

输出：`schema=gateway-electrical-view/1`、`view_ref`、共同基线、表示、冻结时间、过期时间、一致性、选择范围、各流摘要与读取入口、能力/问题摘要。

- 根请求默认复用当前冻结读取结果，`refresh_source=true`显式重新读取源；下钻必须携带父视图给出的修订，首次子请求即检查。
- `source_node_breaker` 不依赖潮流准备度或 SDK 安装。
- `calculation_bus_branch` 额外必须指定已成功构建的 artifact_ref，校验共同基线。
- 未登记模型/不支持表示/错误父子范围明确返回错误，不退回全量网络或前 N 项。
- 首次准备索引需要较长时间时返回 preparing 和可轮询的 preparation_ref；使用 get_network_model_job 的扩展任务类型 view_preparation 查询，成功后获得 view_ref。任务状态不等于电气就绪，旧构建任务不改变。

### 5.2 read_network_model_view

输入：`view_ref`、`stream`、可选 `cursor`、`limit`（默认200，上限1000）。stream 为本契约公布的某一记录流；groups 支持服务端签发的成员过滤读取引用。

输出：共同基线、view_ref、stream、records、`returned_count`、`total_count`、`next_cursor`、`complete`。total_count 是此固定视图中该流的准确总量；不能立即计算时保持 preparing，不用估计值冒充准确总量。

- cursor 绑定视图、流、过滤器、排序及位置；服务端校验。limit 只控制本次响应大小；同一冻结视图、cursor、limit 重试得到相同记录。
- 每次请求只读一个流；应用可独立调度，避免多流预算不清。跨流引用允许指向尚未加载记录，不等于源缺失。
- 模型根默认读取分区/站点目录，设备数据需显式请求局部视图；不自动预取全网。
- 缺口只在 issues 流分页，各记录仅引用 issue_ref；兼容旧接口保留旧行为。
- `revision_mismatch`、`invalid_cursor`、`view_expired`、`unsupported_representation`、`source_not_connected`、`view_budget_exceeded` 为稳定错误码。错误响应提供可重试性和恢复动作，不通过错误文本推断类别。

现有 discover_network_models 增加可选版本化 capabilities；简表保留旧七范围及 next_actions。新增model_ref及electrical_views能力段，列出支持的表示及准确能力状态；尚未冻结的模型 model_revision=null，附 open 动作，不为轻量列表扫描和生成摘要。新工具须按实际 backend 配置发布并出现在标准 MCP tools/list 后才可调用。

## 6. 局部闭包、边界及大规模读取

源图局部闭包定义为：选定设备、构成依赖（含变压器绕组）、其明确关联端口与连接节点、必要关系和边界引用。不得递归扩成整个连通分量。

- 站点选择列出直接站点归属设备；线路保留本端和对端身份，对端未展开时为边界引用。
- 同一连接节点跨站时保留共享节点身份和各站证据，不静默归入任一站点。
- 电压筛选排除的设备明确计数并保留排除原因；“闭包完整”仅指声明选择下引用齐全，不代表全电压设备齐全或源接线无缺。
- 变压器被选中后读取其全部已知绕组，低电压依赖不因初始筛选静默消失。
- 当前工程门槛全网500kV、区域330kV会遗漏低电压设备。Capstone 按发现的可用选择 profile 决定范围，不能将默认结果称为完整站内电气模型。
- 未加载、筛选排除、源记录缺失、接线歧义分别表达；边界记录按稳定 ID 去重。

采用网关专用的可重建只读结构索引，存入模型缓存目录；不改源业务库。索引提供站点、设备、节点反向邻接、构成关系和问题索引。初始化允许后台有界扫描，之后局部读取不能每页再提取全部范围。设置字节、行数、超时、并发及TTL；超预算返回明确任务/错误，不截断后标 complete。

SQLite从当前只读导出基线生成冻结索引，记录实际选取源记录的内容摘要及本次读取时间；上游混合采集窗口沿用源快照资料，不假定一致时刻。一份冻结视图分页期间保留不变；源更新产生新修订，旧视图可在TTL内继续读。旧视图过期后明确重新打开。

用户明确：数据库当前低频更新，跨表一致性快照作为高级功能记录，不作为当前模型数据服务门槛。SQLite及达梦均可按实际读取结果形成固定模型，记录capture.read_started_at/read_completed_at和source_transaction_consistency_verified=false；这保证后续分页及映射使用相同内容，不声称读取期间事务一致。默认复用捕获结果，refresh_source=true使后续源视图/模型构建重新取源；历史视图在TTL内保留。达梦一致事务抽取或数据侧发布批次列入后续高级能力；连接目标、metadata_snapshot及时间戳不能代替内容修订。当前断网环境只验证SQLite实库及达梦策略的本地模拟，达梦在线实测待网络恢复。

## 7. 计算结果定位：网关必须提供的最小支持

应用侧截图中的“负载率最高三条线路”由应用计算及选择。网关负责让计算模型元素能准确定位，新增模型包文件 `element-map.json`，并在manifest记录版本、摘要及读取入口；大映射通过固定产物分块下载，不要求首屏返回全量。

映射逐条保存：共同基线、artifact_ref、representation、`engine`/版本、`element_table`、`element_key`（保留整数/字符串类型）、`element_ref`、源对象/连接节点/端口引用、关联种类与方向规则。键唯一性在构建后及原生格式回读后核验。

- 母线归并为多源节点→一个计算母线，明确 equivalence_members；归并依据必须来自该场景及转换版本。
- 同一源变压器生成多个计算元件时逐条映射，不把任意一条支路结果直接声明为整台变压器结果。
- from/to 方向以实际引擎模型端点为准，同时保存相应源端子引用；未知端序不能补造方向映射。
- 场景新建的负荷/平衡源没有源设备身份时标记 scenario_created，不能冒充源发电机或源负荷。
- PyPSA虚拟星点等合成节点标记 transformation_internal；不画成源母线条。
- 原生表索引是特定产物内部键；名称只作标签。Capstone 不能把 bus 名称“16”视为索引16，也不能把某包的 line 21 用于另一修订。

Capstone 保存结果至少绑定 calculation_model_ref/revision、artifact_ref（若来自网关）、scenario_revision、Authority/run_ref、求解状态、指标值/单位、element_ref 或 engine/table/key。图层复用前校验模型身份；不匹配则保留结果记录但拒绝套到当前图。运行未收敛时显示明确状态，不能标为已成功潮流。

source_node_breaker 上只叠加有明确映射的结果；多对一可追溯映射不等于所有源设备都有独立结果。未匹配、未计算、被省略、无效结果分别计数，不以0代替缺失。未给限值时可展示负载率和相对色阶，不能仅凭红色宣称越限。结果快照及界面状态由 Capstone 保存。

## 8. 用途与准备度的增量约定

首期用途描述：overview、electrical_topology；后续保留 power_flow、optimization。表示、用途、显示层级三者独立。

support 为 supported/unsupported；readiness 为 not_checked/ready/partial/blocked。ready 始终带检查范围、表示、规则版本和时间，不表示源库完整。electrical_topology 的 partial 表示可读取但存在已列明缺口；计算用途 blocked 不阻止读取结构。

准备度记录绑定共同基线、purpose、method、scenario_revision、目标引擎和检查规则修订。列清单只返回已有检查或 not_checked。演示场景保持 demo_only=true，不能升级为真实场景。

power_flow 后续显式声明 ac_power_flow 或 dc_power_flow 支持项；当前公开 power_flow 沿用现有 AC 路径，不宣称 DC 已支持。optimization 首期 unsupported；虽然内部有 linear_opf 维度，但仍需完整成本、容量、可控量、约束、工况及引擎转换检查，不能直接发布 ready。

当前源限制继续保留：开关事件仅单日且有同刻双状态/未匹配ID，已查实时量值为空；317条断面条件关联缺失、2条公式占位。断面符号字典已核准不等于动态约束可求值。源缺口不阻塞接线数据服务及SQLite有限收口，也不能被接口改造消除。

## 9. 交付顺序与共同验收

### A：立即可做的兼容联调

Capstone 继续现有 IEEE-39 Authority 及结果展示链。网关侧补充可复现的 station+equipment 请求证据、部署身份、selection和边界说明；Capstone 按现有 tools/list/schema 接入，保留 station 目录与设备接线不同标签。此阶段没有新端口契约或强一致版本承诺。

### B：首要研发——电气结构数据契约

网关实现冻结基线、源关系端口适配、两项新读取工具、站点局部闭包及质量分页；先以当前SQLite离线基线实测交付；达梦使用同一契约，在线实测待联网。Capstone 根据schema实现受保护适配、局部读取和自己的电气图，不等待优化契约。未来新登记模型仍走相同接口；先验证两个实际已登记范围及不同站型，不能仅凭不同名称声称适配了第二类模型。

### C：结果可定位的原生模型交付

网关补齐产物element-map和calculation_bus_branch表示；Capstone 完成Authority结果与模型身份绑定、线路/变压器/母线映射及保存重放。使用显式演示产物或小型确定模型验证可计算链；真实源结构另验，不能互相代替。已有 node_map 是迁移输入，不是统一映射验收完成证据。

### D：后续用途及在线后端

强一致抽取作为高级功能，与通用注册适配器、完整潮流/优化准备度及可计算输入完善分别交付。与 B/C 无必要依赖的项目不阻塞首期展示需求。

验收共同要求：

1. 单/双母线、母联、两/三绕组、接地开关、并行线路、孤立负荷/发电机，以及端序未知、多值、跨站节点均有确定样例；不补造连接。
2. 验证字段来源和源关系计数；旧投影排序丢失的信息从原始源行提取，未核准角色保持null。
3. 同视图跨流读全后引用和总量一致；重试幂等；错cursor、过期、首次子视图修订不符均返回明确错误。
4. 实际站点局部读取记录源查询量、字节数、冷准备/热读取耗时和峰值内存；热分页不再全范围抽取。大规模压力样例补容量证据，不替代实际接线语义验收。
5. 计算产物回读后映射全覆盖或逐项说明遗漏；验证整数索引与名称不同、母线归并、多支路变压器、场景新建元件及方向映射。
6. Capstone 以“执行潮流并显示最高负载三条线路”完成Authority结果→元素键→图中对象的独立应用验收；网关只验数据及映射正确性。
7. 网关交付实际schema、tools/list、gateway版本、源清单/规则修订、脱敏请求响应、错误样例及兼容说明；工具未发布、真实运行输入未就绪、性能未测试分别声明。

## 10. 当前可依赖与不可依赖事项

Capstone 现在可依赖：旧模型发现及模型包工作流、旧拓扑工具的公开schema、已有源关系类型、显式演示身份；精确部署行为以调用结果核验。

本机联调20261026-05已经发布两项新工具和gateway-electrical-view/1，Capstone可在刷新tools/list后按实际schema接入。远程旧版本尚未发布，能力不足时明确提示，不发送未发现的参数。契约破坏性变更必须升级版本，不静默改变旧图含义。

设计后的实现及验收记录见文末；Capstone以本文作为原交接提案的网关侧补充，B/C两阶段为优先事项。Capstone仓库仍未修改。

## 依据

- src/data_gateway/network_models.py：发现、当前范围解析、视图缓存、检查及任务/产物。
- src/data_gateway/network_model_source.py：源抽取、默认电压筛选、源记录及端点处理。
- src/data_gateway/topology_views.py：当前分层投影、关系和偏移分页。
- src/data_gateway/network_model_readiness.py、model_scenario.py：准备度及客户端场景。
- src/data_gateway/network_model_demo.py、network_model_export.py：计算转换、node_map及原生格式导出。
- src/data_gateway/database/backend.py、database/drivers.py：provenance及两驱动cache_identity。
- docs/status/DECISIONS.md：D21—D29边界；docs/validation/live-operating-inputs-2026-10-26/README.md：当前已查运行输入限制。


## 实现补充：本期可依赖的字段及边界

- `open_network_model_view`根请求支持model_ref、representation、selection_profile、boundary_policy、refresh_source；子请求使用parent_view_ref、expected_model_revision、target并继承选择。calculation_bus_branch根请求指定artifact_ref。返回preparing时用preparation_ref调用get_network_model_job，成功后可直接读取job.view_ref或再次open同一根请求（refresh_source省略/false）。
- `read_network_model_view`每次指定一个stream，沿next_cursor读取；所有记录id为稳定引用，legacy_object_ref用于关联旧工具。state=ready只表示冻结结构可读，readiness_scope限定为结构记录；实际计算输入检查见derivation.quality。
- 分组首期仅station，设备下钻保留其构成依赖和关联节点；尚未发布独立电压层/间隔分区。接口返回targets明确支持项，不宣称提案中全部层级已完成。
- `source_ref`给出source_instance/table/object_id；派生端口还含源字段槽位和源行摘要。`source_station_ids`保留视图外站点身份，station_refs只引用已知分组。
- `capture`说明冻结内容的读取起止及事务一致性未验证；`last_source_read`说明最近一次检查源的读取时间，即使内容摘要未变也可更新。`source_snapshot_ref`按选取数据内容确定，不是全库事务快照号。
- `build_network_model`增加refresh_source、expected_model_revision；前者显式让后续捕获重新取源，后者在提取后校验共同模型基线，不匹配则任务失败并给revision_mismatch。已有默认调用仍有效。
- 模型包增加element-map.json及calculation-structure.json；manifest.element_map给出摘要、实际引擎键覆盖、缺失源映射数量。calculation_bus_branch要求power_flow_ready且具备映射的产物，显式保留demo_only。旧拓扑包仍可下载，不被称为可计算模型。
- element-map中的element_key保持整数/字符串类型；endpoints.role属于实际引擎端点，source_port_mapping_status分别声明mapped或unavailable_or_ambiguous。没有源端口证据时列表为空，不补造高低压端序。
- 当前固定的是网关取得的内容；源数据库事务一致性、高频更新协调和真正同一采样时刻工况均不作为本期已完成能力。达梦后端代码已解除一致性门槛，但本次断网期间未做真实达梦复测。

机器可读数据schema：`docs/api/gateway-electrical-view-v1.schema.json`，用于MCP Result.data；标准工具输入以tools/list及`docs/api/mcp-tools.database.json`为准。实际脱敏样例与验证记录在`docs/validation/electrical-views-2026-10-26/`。


## 本次交付记录

- 本机联调：`runtime/integration/releases/20261026-05`，SQLite，实际52工具；MCP仍为本机18001、容器host.docker.internal:18001，工作台18787。继续使用原runtime/connections连接JSON及认证，应用重连刷新工具即可。
- 自身研发：18003/18789已更新；远程联调本轮未更新，不能按本地新契约推断其能力。
- 新数据schema：docs/api/gateway-electrical-view-v1.schema.json；实际联调工具schema：docs/api/mcp-tools.database.json。
- 两区域真实源分页、局部引用闭包及修订错误验收通过；实际华东演示计算产物3310元素映射通过，共同基线一致。详细证据：docs/validation/electrical-views-2026-10-26/README.md。
- 本机真实联调可开始；真实达梦新增路径待联网复测。强一致快照仍是高级功能，不是Capstone开展接入的前置要求。

## 六区域验证与上层模型补充

华中、东北、西北、西南已补齐结构读取、局部八流分页、引用闭包与错误版本拒绝验收。六区域均有本地SQLite验收；不代表真实潮流就绪。证据：`docs/validation/electrical-views-2026-10-26/remaining-regions/report.json`。

组合范围及分层展示设计见 [多层电网模型设计](2026-10-26-multilevel-grid-model-design.md)。三个组合模型及新overview数据流是拟议扩展，当前仍发布7个模型入口和v1契约；应用按能力发现开展研发，不提前依赖候选接口。

工作台省/地级范围选择改用已验证国网目录，按区域逐级选择，修复全表占位名称干扰。最新本机联调版本为20261026-06，仍52工具；地址及认证保持。远程本轮未更新。

## 分层接口实施更新（替代此前“拟议扩展”状态）

三个组合范围已注册，当前10模型入口。显式view_schema=gateway-electrical-view/2启用源模型概览：summary_nodes/summary_edges、grid下钻、摘要边实际线路成员读取，均绑定父版本与筛选。默认v1保持；计算产物表示继续用v1。

Capstone请按 [分层电网接入契约](2026-10-26-capstone-multilevel-grid-integration.md) 开展研发，机器schema见docs/api/gateway-electrical-view-v2.schema.json。不能仅按早期7入口/未实现说明判断当前能力，以实际discover_network_models和tools/list为准。源图形布局与计算结果聚合仍由Capstone实现。

最新固定本机联调版本：20261026-08（替代前述05/06），52工具/10模型，地址和认证保留；支持opt-in v2。具体参数及容量边界见上述分层接入契约。远程仍未更新。

最终发布更新：20261026-09替代08，纯ID窗口50000、完整记录页仍5000，避免稀疏电压筛选及过多小窗口的准备开销。单次查询和600秒准备预算未提高。最新接入方式仍见分层契约。
