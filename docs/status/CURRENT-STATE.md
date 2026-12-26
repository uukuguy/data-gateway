# Current State

## Project Snapshot

- Project: 业务数据网关（BUSINESS DATA GATEWAY）。
- Current branch: main
- Theme-level focus: 智能体协同与业务验证，重点是 Capstone 通过网关原生工具取数、查证与独立复算。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: P07、P10
- P07 沿用 P04 的 Capstone 业务验证边界。P10.1–P10.3 与 AKG 的工程联调范围为 `synthetic`，非空真实样本、同窗对拍和 S07 签认仍待内网验收。

## Current Architecture

- 实例画像、目录和工具回执按[同一来源和业务版本](../validation/2026-12-27-p0-release.md#实例知识与离线快照)发布。离线 SQLite 快照和在线 Atlas 各自校验。指标全名与显式口径在冷启动时可命中唯一登记，目录就绪后不能沿用过期默认项。
- [国调发现与发布](../integration/2026-12-26-gateway-navigation-v1.md)将口径、历史来源、窗口覆盖和可见动作分开。`navigation_policy.py` 决定业务可行性，`data_gateway/navigation.py` 在发布时收窄建议。`access_guard.py` 按进程和通道限制回源，`execution.py` 以持久化预留与原子页提交管理查询，`daily_features.py` 生成日特征回执 v2。
- [验证套件](../../tools/gateway_verification/README.md)中的 Lean 规则与 Python 对照。TLC 检查导航、回源、分页、发布和切换。集成版及容器版制包前执行 `check-gateway-release`，另用 `check-gateway-verification` 核对 Capstone 适配。见[P0 离线验收](../validation/2026-12-27-p0-release.md)。

- [历史算例库](../integration/2026-12-22-national-case-workbench.md)区分[线路端观测](../integration/2026-12-21-national-grid-cases.md)、单线实验、断面复算与站级等值算例。局部复算通过不能证明已具备完整省网真实潮流的计算条件。

- 数据库指标引用、每日覆盖报告和覆盖索引共用来源版本。数据与元数据快照进入序列标识和统计月缓存键。原始序列始终直读。见[同一来源的统计复用](../integration/Capstone数据网关接入与执行约定.md#同一来源的统计复用)。

- [时序工具](../validation/2026-12-12-series.md)支持时序发现、分片计划和基于留存输入的复算。工具可见性由实例发布配置和调用授权决定。

- [AKG 双仓协作与验收](../integration/2026-12-12-akg-cooperation.md)。平级仓库 application-knowledge-gateway 管理业务知识。网关在 `controlled_read.py` 提供单依赖与多步只读接口。多步接口预检全部固定依赖，共享预算，逐步记录回执摘要。`read_admission.py` 在构建候选目录时暂缓不兼容的组合工具。准入回执随契约发布事务保存，管理目录可查。常驻联调未安装 AKG。后续协同取决于 AKG 独立项目进展。

- 网关向智能体提供数据工具。Capstone 负责任务编排、求解和报告。工具集是工具的组织单位。
- `server.py` 提供平台入口与装配；`platform_execution.py` 约束组合工具的授权、代际和预算，`slice_tools.py` 装配独立的绑定、目录、准备、验证、读取和存储模块；`admin_routes.py` 处理管理、调查与调试路由；`http_middleware.py` 提供鉴权与访问控制中间件；`toolset_runtime.py` 加载、校验（含缓存 Schema 校验器）和分发；`registration_contract.py` 校验契约；`toolset_management.py` 管理修订和发布；`registered_contracts.py` 提供运行注册目录自描述；`instance_context.py` 提供显式上下文与策略切换接口。
- 契约以 registration_id、工具集 id、工具 id 标识归属。新导入的工具集默认未开通。公开工具名称在实例内唯一。执行绑定为 local、http、mcp。
- 来源身份来自当前已发布且获授权的 provider。`metadata.data_environment` 声明连接环境。实例 UUID 独立持久保存。`serverInfo.name` 固定为 `sgai-grid-data-gateway`。
- 网关公共规则与 provider 业务声明分离。标准发现只组合当前可见声明。规范见 `docs/integration/provider-self-description.md`。

### 国调提供方

- [电网模型与算例](../integration/2026-12-21-national-grid-cases.md)由国调总线与 Atlas 单源提供。grid_model.py 逐件组装原码接线与参数。grid_case.py 仅开放真实线路端拓扑及资料核对。36 个拓扑已通过 Capstone HTTP 客户端传输、导入及重载，未验收聊天自动调用。历史资料按日或时刻回放，支持按指标向前查找并报告时差。两端同一批 28 个省网已增加机组、抽头量测及绕组接线核查，36 网 2026-12-20 汇总记录已验证，缺少历史开关初态及节点负荷时不发布真实潮流。

- [Phase 4 真实指令复核](../validation/2026-12-18-atlas-instruction-review.md)仍开放。17 项结构化检索不能代表整题通过，26 条已核历史轨迹，待当前版本复跑。
- [国调数据导图](../design/2026-12-17-national-data-atlas-plan.md)由网关提供。目录同步按代切换指标分面和表族索引，模型按当前代解析对象别名。指标归属按 OBJ_ID 与 MEAS_ID 联合定位，有对象码时登记表不改变归属。网关提供 metric_owner、business_scopes 与 object_relations，接入电网、调度关系和父网分开。见[实测](../validation/2026-12-18-national-atlas.md)。实际窗口覆盖仍由 RPC 验证。
- 量测任务库按来源指纹、方法、对象、指标和数据源记录实证。历史键只作候选。业务入口用 `choice_points` 暴露重名、口径和来源选择，显式偏好只可推荐已验证来源。AKG 维护专题业务规则。

- 代码在 `providers/epri-national-dispatch-bus`。ID 为 `epri-national-dispatch-bus`。显示名为“国调总线 · 电科院”。与内网总线的来源、引用和状态互相独立。
- `epri-national-dispatch-bus` 注册 6 个工具集、27 个工具（4 个默认开启原生工具集 17 个业务工具 + 2 个默认关闭交付工具集 10 个交付工具；66 三区试用 `18007` 对外共发布 40 个工具，含平台/切片/字典/元数据工具；66 三区研发 `18001` 仍保留既有 14 业务工具基线）。组织模型未授权。
- SDK 桥接是提供方内部辅助进程，只读，监听 Docker 宿主 `172.17.0.1:19021`。它不是对外 MCP 数据源。
- 工具结果 `provenance.service_bus_calls` 记录本次实际调用。任务 `data.service_bus_calls` 记录累计业务取数，并排除准备期目录。两组计数分开。明细最多 10 条。未知历史保持未知。
- SQL 预算按元数据、普通模型、历史明细、普通聚合、历史聚合分级，默认 10/30/60/60/120 秒。长查询走后台，并与交互通道隔离。失败或未知不自动重发。
- 总线查询不设网关表白名单或黑名单。`allowed_tables` 只作旧配置兼容并忽略。只读、字段校验、扫描、时间窗、行数和超时预算仍然有效。实际可读性由源端响应决定。
- 四字典服务于业务导航，并保持完整索引。电网等小名录可以自动全量。大设备名录按需直查并使用正页缓存。未完成代不算完整索引。
- `CATEGORY` 只表示源对象属性。主题和业务地图是网关导航，并标明校核边界。
- 索引完整且新鲜时用于加速。索引缺失、未完整、过期或零命中时回源。新代只有完整成功后才切换。失败保留旧代。
- 原始量测已接入。SDK 的 `isNull` 只表示数值存在。`time` 使用 `create_time`。`collectTime` 单独保留。国调源未显式返回单位时按独立内建的 `MEAS_TYPE`/物理量业内缺省单位表生效（`basis="grid_industry_default"`，显式返回为 `"source_declared"`），不再输出 `unit_unknown`；工程质量保持未知。指标按国调对象表校验。
- 渐进式实例认知契约（v1）已落地：提供 `gateway://instance-profile/v1`（≤8 KB，含一致的 `active_source` 与 `source_instance`）、工具回执 `provenance.semantic_notes`（≤2 KB）、补全单位及跨表兼容标注的 `gateway://directory-facts/v1`、`revalidation_required` / `schema_changed` 失效信号，以及 `gateway-slice-view-proposal/1` 受控审核工作流（`src/data_gateway/slice_proposals.py` 与 `/admin/toolsets`）。SQLite 仅作本地离线联调辅助，不参与或污染国调逻辑。
- 历史明细的对象 ID 不是唯一观测键。唯一键未知时按页位置保留全部源返回行，并标明 `row_identity_unverified`。
- 单个源查询的保护上限是七天。同年长窗口使用显式 `split_long_range`，查询段互不重叠。跨年不猜测表名。
- 公开源码已覆盖目录、模型、持久结构化查询、源聚合、有界任务、年度批量 CSV 交付（新增交付契约默认关闭）及版本化业务指标缺省映射（`metric_defaults`，示例 `national-metric-defaults-example-v8` 共 34 条，含抽蓄双向有符号 `30022001`/`00002001`、直流输送能力 `00002005`、频率 `00001001`、含低压分布式口径光伏 `51112001`、负荷/风电/光伏口语别名与断面限额）。`discover_national_bus` 与 `discover_national_measurements` 均可在未传 `business_scope` 时零指标目录请求解析 `metric_defaults`（显式传 `business_scope` 或 `metric_id` 时保留原口径），支持 `discover_national_bus(business_goals=...)`（1–6 项批量解析）、`discover_national_measurements(metric_ids/business_metrics=..., lookup_source=True)`（1–8 项单 SQL 批量查绑定，且来源回溯上限 `max_pages=16, max_evidence_per_source=3`、空白指标归一化）、`sample_national_measurement_windows(data_source_ids=..., points_limit=0)`（1–3 源并列试查，`readOnlyHint=True` 且默认裁剪明细点仅返回计数与聚合统计）；短窗（`<= 10` 分片）引导通过只读 `prepare_national_measurement_query(..., wait_seconds=15, background_if_incomplete=True, inline_limit=20)`（`readOnlyHint=True`）单步完成准备/取数与首屏样本，北京时间 `hourly_summary`（`<= 72h`、`1..20000` 点）默认关闭、显式传 `include_hourly_summary=True` 按需返回；对象类型冲突提示已彻底清除 `search_national_directory` 与 `discover_national_measurements` 中的历史宽表诱导文案，统一返回 `next_actions=[]`、零额外总线调用全分页剥离修饰词排序的 `same_table_alternatives`，并前置拦截 `0101*` 电网码误传非电网设备方法（`object_id_method_mismatch`）；新增纯本地只读多序列对齐派生统计工具 `analyze_national_measurement_series`（`readOnlyHint=True`、`source_requests=0`，支持 `1–8` 个已完成任务按时间戳 `Decimal` 精确计算 `sum`/`diff`/`linear`/`product`/`ratio` 极值、精确时刻及同期分量，兼容 `add`/`sub`/`mul`/`div`/`aliases` 并在校验错误附 `expected_format`）；下一阶段[国调内生数据导图与元数据检索实施方案](../design/2026-12-17-national-data-atlas-plan.md)已定版待实施；`QueryEngine` 持久化 `evidence_dir_stats` 与 `shard_bindings` 索引加速本地证据校验与绑定复用，链路覆盖对象/来源发现、分片、检查点、预算、缺口与下载，并在 `192.168.72.66:18007` 与隔离真源容器完成 S01–S10 / Q01–Q44 全量核对及有界 1 日交付实测闭环。
- P10 独立总线访问服务与双语言客户端（`services/national-bus-access/`、`src/data_gateway/bus_access_delegation.py`、`src/data_gateway/bus_access_binding.py`、`scripts/bus_access_lifecycle.py`）与旧 `/call` 桥接物理隔离：提供纯 JDK 8 客户端/访问核心（`ReflectionSdkInvoker` 异步限时、兼容现场 Fastjson 非严格对象键 `ret_body` 并从 `getErr_info()`/`ret_code`/内层 `code` 映射源错误，在转换前无损采集）与纯标准库 Python 3.12 wheel、显式类型标签 JSON、`2,162,688` 字节上限、`complete`/`partial`/`unknown` 三态完整性、网关发布准入检查与自动短期委托签发、原子撤销、共享预算、兼容矩阵冻结与进程级部署回退；已完成离线契约/隔离治理、`192.168.72.66` 现场 SDK 直调对照（并在 `66` 同级补充归档新版 `manifest.json`）及 AKG 去原应用/厂商 JAR 的合成工程链路联合复验（MCP 自动委托与越权/撤权阻断均通过；非空真实业务样本与 S07 签认仍开放）。

### 动态切片、调查绑定与调试源码

- 动态切片与参数化视图（`dynamic_slice.py`、`slice_tools.py`、`derived_trial.py`、`semantic_slice_source.py`）统一覆盖字典/清单（含国调 `kind="dictionary"` 及 `dc`/`converter` 映射）、变电站归属语义视图 V2（同时支持数据库 `query_source_records` 与国调 `query_national_model_records`）与时序请求（国调 `电网` 后缀自动重试）。准备阶段只做目录解析与访问计划检查并签发临时 `plan_ref`，支持来源引导、参数化试读、视图保存、渐进目录自动修订刷新与按回执续页/聚合引用，同时适配数据库、内网总线（生产量测工作流）与国调总线。
- 内网模型分页在源端报告总数时校验每页行数并拒绝提前短页；动态切片跳过并拒绝已停用的内网来源；两类总线均检查聚合准备、执行与结果读取工具是否齐备；数据库容器环境在缺少 `config/gateway.database.dameng.json` 时回退读取当前生效 `gateway.dameng.json` 达梦配置。
- 调查绑定与调试源码契约（`investigation.py`、`investigation_evidence.py`、`investigation_logs.py`、`debug_source.py`）提供授权调用查回、跨工作空间隔离、重复派发防重、`POST /investigations/v1/logs` 脱敏日志分页、离线发布源码身份摘要与 MCP 调试源码分块读取 v1（换版拒绝旧块、回滚复用）。

### 运行实例

- 66 三区研发是既有用例实例：`192.168.72.66:18001` / `18787`，实例 `0c266ac6-bf86-4137-ab7c-0e283331ab1f`。完整 Compose 列表在 `/opt/data-gateway/releases/national-business-map-20261110/compose-files.json`。提供方挂载在 `/opt/data-gateway/releases/national-provider-20261109/epri-national-dispatch-bus`。基础镜像为 `data-gateway:0.1.0-20261109-task-guidance-a37c8407f22d-amd64`，其上叠加后续挂载。
- 66 三区试用新实例：`192.168.72.66:18007`（MCP） / `18793`（工作台），实例 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，网关发行 `1.1.0-20261224-national-features-r41b`（46 个公开工具，已撤下返回 `4005` 的专用月度工具，保留电网、电厂、交流线路、输电断面四类日特征表查询）；工作台 `18793` 保持 `r38`（原 `r38` 部署指纹与回滚基线见[三区试用部署记录](../releases/2026-12-05-sanqu-trial-18007.md)）。部署目录 `/opt/data-gateway/releases/sanqu-trial-18007-20261205/`（挂载字典 `dictionary-20261207-coverage.sqlite`）；登记三方提供方并仅发布国调总线（对外 46 工具、5 资源，含 `gateway://instance-profile/v1`、`gateway://directory-facts/v1`、`provenance.semantic_notes`、国调业内缺省单位与 `/admin/toolsets` `slice_proposals` 审核工作流），加载 `metric_defaults` v8（34 条），启用 `directory-catalog` 四类字典及 `SG_CON_PWRGRID_B` 本地周期同步（153,080 字段 / 1,241 指标 / 4,362 表 / 577 类型 / 2,610 电网）与 `DATA_GATEWAY_ACCESS_FILE`（`debug_source_read`）。`18793` 工作台已按确认显式开启远程管理（`DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1` / `DATA_GATEWAY_ALLOW_REMOTE_CACHE_MANAGEMENT=1` / `DATA_GATEWAY_ALLOW_REMOTE_MCP_REFRESH=1`）。66 三区研发升级与回退演练已取消。
- 66 活跃三区试用存储位于独立 XFS 分区 `/data/bak`。系统挂载单元将 `/data/bak/data-gateway-live/deployment` 映射到共用的 `/opt/data-gateway`，将 `/data/bak/data-gateway-live/trial-18007` 映射到原 Docker 命名卷 `data-gateway-sanqu-trial-18007-state` 的 `_data`。启动或升级前用 `findmnt` 检查两处均来自 `centos02-home`，保留原卷及挂载，避免删除卷。Docker 镜像层仍使用共享的 `/data/docker`。国调桥接目录由原路径链接到 `/opt/data-gateway-bridge`，没有复制活动桥接状态。
- 66 旧试用 `18005` 只运行网关，状态卷已挂载 `/data/bak/data-gateway-live/trial-18005`。研发 `18001 / 18787` 的两个活动卷仍在 `/data`，新分区的 dev-state、dev-models 只是预复制，不能当作当前数据。迁移记录、挂载单元和切换前试用备份位于 `/data/bak/data-gateway/migration-20261219`，与运行目录同盘。恢复时需先停相关实例并保留切换后写入，不可直接用旧副本覆盖。
- [国调 Atlas r15 验收](../validation/2026-12-18-national-atlas.md)中，301 条无原生方法的声明已有 39 条小时记录及 37 条日前交易记录通过精确回读，余 225 条。0421 节点成交和未成交分别核验，0416 市场的 6 条声明仍待查证。
- 63 既有实例：`192.168.72.63:18001` / `18787`，实例 `714e7a93-2670-4e27-b729-32834a5e0dee`。仅接入内网总线的 63 新实例暂缓部署。
- 本机独立 MCP 已于 2026-12-13 09:43 依次重启，加载 533dc7c 目录代码及 028074f 查询代码。两端均为 historical_copy / SQLite，require_read_constraints 关闭，查询端 require_query_ref 关闭。16 个原生工具契约与重启前一致。管理目录 73 个工具均在 Capstone 可见目录中，另有切片及字典等 18 个工具，共 91 个。
- 本机联调实例 `3db5bb96-2c27-4d97-8584-346bc4a18656` 供 Capstone 连接。MCP 使用 `127.0.0.1:18001/mcp`，工作台使用 `127.0.0.1:18787`。当前发行版为 `r40`（自 `r39` 演进，已挂载 [SGAI-AH4 四站等值实验](../integration/2026-12-22-capstone-ah4.md)），**已切换为纯国调单源发布**（仅发布 `epri-national-dispatch-bus` 及平台/字典/切片共 49 个工具，停用 `grid-default`、`epri-catalog`、`epri-query`），接入 `runtime/atlas-replay/` 私有历史回放并暴露 `gateway://instance-profile/v1` 与 `gateway://directory-facts/v1`。[国调离线导图](../integration/2026-12-17-national-offline-atlas.md)独立连接与本机目录 MCP 18021 / 结构化查询 MCP 18023 仍可按需独立联调。早期 `r28` 发行含国调执行链瘦身优化（`include_hourly_summary` 按需开启、`points_limit=0`、`readOnlyHint=True` 并发、`observed_bindings` 扫描上限）、冲突去噪与同表替代、`analyze_national_measurement_series`、P10 网关准入委托集成与 SGAI 统一前端资源。人工操作见[工作台说明](../MCP工作台与自主探索.md)。[早期 P07 验收记录](../releases/2026-12-12-local-integration-p07.md)对应 `20261212-p07-4368e1b`。
- 本机研发使用 `18003` / `18789`，实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。
- 常用合成实例使用 `18005` / `18791`，实例 `a81a7876-4cf4-4021-b159-2b1177a73901`。隔离注册范例使用 `18007` / `18793`。合成数据保持虚构电网身份。
- 各实例的代码指纹、公开工具数和提供方开关以该实例的运行发现为准。真实业务内容留在内网。

### 目录、工作台与缓存

- 工作台管理目录显示全部已注册 provider 和工具集。MCP 发布目录只包含已发布工具。已上线 provider 按最近上线事件倒序分块。未上线 provider 集中在下方。
- 工作台通过 `workbench_layout.render_page` 复用 SGAI 导航、品牌区和主题。页签标题为“业务数据网关 · <部署标签>”，部署环境和当前页名显示在面包屑中。
- 本机联调提供[运行监视](../validation/2026-12-12-monitor.md)页面 `/monitor` 和报表接口 `/api/monitor`。监视数据来自管理快照和本机诊断日志，存入实例运行目录下的 `.monitor/monitor.sqlite`。
- 主界面把未就绪显示为未就绪及原因。配置检查、目录发布和实际调用是三项独立事实。
- 数据库提供方在 `providers/grid-database`。达梦与本地 SQLite 复用适配和工具契约。实例级 `data_backend` 不阻止总线发布。
- 聚合缓存按来源分开。SQLite 使用快照身份。达梦使用精确计数和自然月分组，有索引的时间戳约 60 秒核对一次，24 小时未变化则保留缓存。缓存不是实时事务快照。
- 统计缓存默认保留一年，按 LRU 和容量淘汰。客户端用 `use`、`refresh`、`bypass` 控制读写。刷新失败不返回旧成功结果。
- 独立目录 MCP 与独立查询 MCP 位于 `services/`，进程、连接和认证都与网关分开。66 当前不发布这两个提供方。

### 仍有效的结构边界

- HTTP 可用 `DATA_GATEWAY_ACCESS_FILE` 按 provider ID 限制发现、读取和调用。stdio 保持本机完整调用。已在 66 三区试用（18007）启用调试源码只读作用域凭据。
- 内网 `epri-service-bus` 登记九组 49 个工具。生产、通用和自主查询占 42 个。独立测试组 7 个，默认关闭。工具开关按实例持久化。
- 内网量测批量入口保留逐片结果和失败原因，单页共享扫描、输出和时间预算。它不替代国调公开 MCP 的文件交付链。
- 总线历史环境由各源的 `data_environment` 声明。本机总线是历史副本。数据库的 `local-business-copy` 标签只描述数据库副本。
- 业务 SQLite 基线由 `config/gateway.database.sqlite.json` 指向 `runtime/sqlite/offline-baseline-20261026`。合成库只补边界测试。
- 使用 `serve_network` 的实例以 `gateway.<backend>.json` 和 `launcher.json` 为人工输入。`.gateway.applied.json` 与 `.launcher.applied.json` 是生成检查点。
- 异步任务状态为 preparing、queued、running、succeeded、failed。后续读取以当次 `data.next_action` 或 `provenance.agent_guidance.next_actions` 为准。
- 渐进发现使用 `data-gateway/progressive-discovery`。发布修订（`publication_revision`）、单工具版本和摘要版本互相分离；`publication_revision` 仅反映工具契约、提供方、网关规则、实例身份与 `access_view_id` 变更，已与运行时可变切片视图状态（`views_revision`、`verified_view_summary`、`view_search_aliases`）解耦。提供方自描述变化会使旧的精确发布快照失效。
- 工作台默认绑定 `127.0.0.1` 并拒绝远程管理（须显式 `DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1`），支持 `DATA_GATEWAY_WORKBENCH_TOKEN` 校验 `/api/*` 与 `/runs/*`（`/api/config` 与 `/health` 放行），并输出 CSP / X-Frame-Options / X-Content-Type-Options / Referrer-Policy 安全响应头。
- 出站 `headers_env` 经 `connection_secrets.py` 校验阻断控制面与宿主敏感环境变量（宿主环境仅开放 `MCP_AUTH_*`、`TABLE_MCP_AUTH`、`API_EXAMPLE_AUTH`，其余从实例凭据库读取）；`normalize_mcp_url()` 拦截链路本地 SSRF；`MCPSessionPool` 强制 `max_lanes=64` 硬上限与空闲清理。
- 凭据、数据库绑定与工具集管理经 `atomic_files.py` 使用文件锁与 `0600` 原子写盘；`providers/grid-database`、`services/epri-catalog-mcp`、`services/epri-query-mcp` 三份达梦驱动统一强制 `SET TRANSACTION READ ONLY`、连接键白名单与 `Asia/Shanghai` 时区。
- `GatewayContracts.guidance()` 禁止源记录与查询类结果经 `data.next_action` 穿透提升任意动作；`bus_query.py` 在配置存在已废弃 `allowed_tables` 时记录 `WARNING` 日志并继续忽略。

## Open Problems

- 跨实例国调总线访问保护尚未实施；多进程或网关实例合计访问压力仍无统一上限。
- 构建门禁不覆盖直接复制源码、运行中刷新或跨机切换。实际发布仍需回读指纹、授权与版本，并演练已有作业的恢复。
- 内网总线的量测、模型和目录查询仍有超时或数据源错误。Capstone 真实业务会话的端到端验收尚未完成。内网总线接入工作暂缓。
- 任务结果缓存的 TTL 和命中匹配未闭合；变更标记不能可靠判断全部表的缓存失效。
- S03 动态水库水位量测、S10 直接弃风/弃光指标、Q41 基建投产计划版本与 Q10/Q30 降温模型属源端数据/应用算法边界；部分指标对象表定义冲突（如 `13052001`/`11032024` 目录登记在发电机表而实际电网数据在 `SG_CON_PWRGRID_H1_MEA_*`/`STA_PLAN_*`）以及最大开机能力、可用容量、单位和工程质量语义缺口仍开放。
- 严格真实模型的参数、工况和源事务一致性仍有缺口。
- Linux 达梦驱动（已于 2026-12-06 实测确认 `SET TRANSACTION READ ONLY` 生效）缺少语句级超时与连接池；三份数据库驱动尚未抽离为共享包。
- 部分早期测试的断言和夹具与 P07 契约不一致。
- 历史重导出兼容模块和工作台 DOM 安全改造仍有遗留问题。

## Key Files

### State / handoff

- `docs/status/RESUME-NEXT-SESSION.md`：会话交接。
- `docs/status/CURRENT-STATE.md`：本结构快照。
- `docs/status/JOURNAL.md`：正式事件日志。
- `docs/status/DECISIONS.md`：边界和选型。
- `docs/status/INDEX.md`：状态文件索引。
- `docs/status/2026-11-30-design-code-review-handoff.md`：设计与代码评审及修复基线。
- `docs/WORKLIST.md`：唯一工作包清单。

### Implementation entry points

- `providers/epri-national-dispatch-bus/README.md`：国调执行、源适配和验收边界。
- `docs/architecture/数据网关架构设计.md`：总架构。
- `docs/architecture/工具集契约与发布设计.md`：注册和发布格式。
- `src/data_gateway/assets/toolsets/registration.schema.json`：统一注册契约。
- `docs/integration/国调工具服务总线调用信息.md`：调用信息的字段和计数边界。
- `docs/releases/2026-11-09-national-provider.md`：国调提供方发布边界。
- `docs/releases/2026-11-10-national-query-budgets.md`：分级 SQL 预算。
- `docs/superpowers/specs/2026-11-09-national-bus-query-engine-design.md`：可靠查询设计。
- `src/data_gateway/monitor_routes.py`、`src/data_gateway/runtime_monitor.py`、`src/data_gateway/monitor_store.py`：运行监视路由、采集与存储。
- `src/data_gateway/workbench_layout.py`、`src/data_gateway/assets/sgai-tokens.css`、`src/data_gateway/assets/sgai-shell.css`、`src/data_gateway/assets/sgai-shell.js`：共享布局、样式与交互。
- `src/data_gateway/series_tools.py`、`src/data_gateway/series_store.py`、`src/data_gateway/series_analysis.py`：时序工具、输入留存与复算。
- `docs/superpowers/specs/2026-11-25-derived-data-tools-design.md`、`docs/superpowers/specs/2026-11-26-dynamic-slice-workflow.md`：派生数据工具与动态切片设计规范。
- `src/data_gateway/aggregate_management.py`、`src/data_gateway/database/aggregate_cache.py`：聚合缓存和后台作业。
- `src/data_gateway/dynamic_slice.py`、`src/data_gateway/slice_tools.py`、`src/data_gateway/derived_trial.py`、`src/data_gateway/semantic_slice_source.py`、`src/data_gateway/semantic_slice_contract.py`：动态切片、参数化视图、切片视图 V2 与试读。
- `config/providers/epri-national-dispatch-bus.example.json`、`docs/releases/2026-12-05-sanqu-trial-18007.md`：国调缺省指标映射示例与 66 三区试用 `18007` 部署基线。
- `src/data_gateway/admin_routes.py`、`src/data_gateway/http_middleware.py`、`src/data_gateway/atomic_files.py`：管理/调查路由、鉴权中间件与原子安全写盘。
- `src/data_gateway/investigation.py`、`src/data_gateway/investigation_logs.py`、`src/data_gateway/debug_source.py`：调查绑定、脱敏日志与调试源码读取 v1。
- `services/national-bus-access/README.md`、`src/data_gateway/bus_access_delegation.py`、`src/data_gateway/bus_access_binding.py`、`scripts/bus_access_lifecycle.py`、`scripts/build_bus_access_release.py`：P10 总线访问服务、双语言客户端、网关准入与自动委托、进程生命周期与版本化发行打包。
- `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/unit_conventions.py`、`src/data_gateway/semantic_notes.py`、`src/data_gateway/instance_profile.py`、`src/data_gateway/slice_proposals.py`：国调业内缺省单位、轻量 `semantic_notes`、`gateway://instance-profile/v1` 与 `gateway-slice-view-proposal/1` 受控审核工作流。
- `tools/gateway_verification/README.md`、`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/access_guard.py`、`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/daily_features.py`、`src/data_gateway/national_grid.py`：形式化验证套件、回源访问护栏、日特征回执 v2 与国调电网算例网关入口。

### BI 研究参考

- [BI实践与服务总线探索设计](../research/2026-11-06-BI实践与服务总线探索设计.md)、[bi-automatic-discovery](../research/2026-11-06-bi-automatic-discovery.md)、[bi-progressive-scale](../research/2026-11-06-bi-progressive-scale.md)、[bi-semantic-exploration](../research/2026-11-06-bi-semantic-exploration.md)。

## Resume Instructions

先读[下一次交接](RESUME-NEXT-SESSION.md)，按[索引](INDEX.md)核对实际分支、变更和实例回执。上方分支指项目主线。本地可在其他分支开发。不同客户端共用[仓库指引](../../AGENTS.md)。
