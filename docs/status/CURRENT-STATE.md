# Current State

## Project Snapshot

- Project: 电网智能体数据网关。
- Current branch: main。本轮评审基线为 `a306bef`，后续本地改进见 [P07 验证记录](../validation/2026-12-12-p07-review-improvements.md)。部署状态与源码进度分别记录。
- Theme-level focus: 动态切片与参数化视图取数、国调及内网总线可靠分页与聚合、调查诊断/调试源码契约及网关安全基线收敛。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: P07（R1–R4 源码、非可编辑 wheel `release_check` 与国调全链路实测收口完成；66“三区试用”`18007`/`18793` 已升级至 `1.1.0-20261206-sanqu-trial`，完成 `metric_defaults` v5 33 条、S01–S10 / Q01–Q44 全量实测、有界年度交付、调查/调试源码与达梦真库只读验收；按用户 2026-12-06 指示取消 66 升级/回退演练并继续暂缓 `epri-service-bus` 与 63 新实例部署）。

## Current Architecture

- 网关新增可选[时序发现、分片计划与留存输入复算](../validation/2026-12-12-series.md)，以及[网关运行监视](../validation/2026-12-12-monitor.md)。工作台按秒采集管理快照和本机诊断日志。当前为源码及隔离验证，常驻实例保持原版本。

- [AKG 双仓协作与验收](../integration/2026-12-12-akg-cooperation.md)。平级仓库 application-knowledge-gateway 管理业务知识。网关在 `controlled_read.py` 提供单依赖与多步只读接口。多步接口预检全部固定依赖，共享预算，逐步记录回执摘要。`read_admission.py` 在构建候选目录时暂缓不兼容的组合工具。准入回执随契约发布事务保存，管理目录可查。常驻联调未安装 AKG。

- 网关向智能体提供数据工具。Capstone 负责任务编排、求解和报告。工具集是工具的组织单位。
- `server.py` 提供平台入口与装配；`platform_execution.py` 约束组合工具的授权、代际和预算，`slice_tools.py` 装配独立的绑定、目录、准备、验证、读取和存储模块；`admin_routes.py` 处理管理、调查与调试路由；`http_middleware.py` 提供鉴权与访问控制中间件；`toolset_runtime.py` 加载、校验（含缓存 Schema 校验器）和分发；`registration_contract.py` 校验契约；`toolset_management.py` 管理修订和发布；`registered_contracts.py` 提供运行注册目录自描述；`instance_context.py` 提供显式上下文与策略切换接口。
- 契约以 registration_id、工具集 id、工具 id 标识归属。新导入的工具集默认未开通。公开工具名称在实例内唯一。执行绑定为 local、http、mcp。
- 来源身份来自当前已发布且获授权的 provider。`metadata.data_environment` 声明连接环境。实例 UUID 独立持久保存。`serverInfo.name` 固定为 `sgai-grid-data-gateway`。
- 网关公共规则与 provider 业务声明分离。标准发现只组合当前可见声明。规范见 `docs/integration/provider-self-description.md`。

### 国调提供方

- 代码在 `providers/epri-national-dispatch-bus`。ID 为 `epri-national-dispatch-bus`。显示名为“国调总线 · 电科院”。与内网总线的来源、引用和状态互相独立。
- `epri-national-dispatch-bus` 提供 4 个原生工具集、16 个业务工具（66 三区试用 `18007` 对外共发布 33 个工具，含 5 平台工具与 12 切片/视图工具；66 三区研发 `18001` 仍保留既有 14 业务工具基线）。组织模型未授权。
- SDK 桥接是提供方内部辅助进程，只读，监听 Docker 宿主 `172.17.0.1:19021`。它不是对外 MCP 数据源。
- 工具结果 `provenance.service_bus_calls` 记录本次实际调用。任务 `data.service_bus_calls` 记录累计业务取数，并排除准备期目录。两组计数分开。明细最多 10 条。未知历史保持未知。
- SQL 预算按元数据、普通模型、历史明细、普通聚合、历史聚合分级，默认 10/30/60/60/120 秒。长查询走后台，并与交互通道隔离。失败或未知不自动重发。
- 总线查询不设网关表白名单或黑名单。`allowed_tables` 只作旧配置兼容并忽略。只读、字段校验、扫描、时间窗、行数和超时预算仍然有效。实际可读性由源端响应决定。
- 四字典服务于业务导航，并保持完整索引。电网等小名录可以自动全量。大设备名录按需直查并使用正页缓存。未完成代不算完整索引。
- `CATEGORY` 只表示源对象属性。主题和业务地图是网关导航，并标明校核边界。
- 索引完整且新鲜时用于加速。索引缺失、未完整、过期或零命中时回源。新代只有完整成功后才切换。失败保留旧代。
- 原始量测已接入。SDK 的 `isNull` 只表示数值存在。`time` 使用 `create_time`。`collectTime` 单独保留。单位与工程质量保持未知。指标按国调对象表校验。
- 历史明细的对象 ID 不是唯一观测键。唯一键未知时按页位置保留全部源返回行，并标明 `row_identity_unverified`。
- 单个源查询的保护上限是七天。同年长窗口使用显式 `split_long_range`，查询段互不重叠。跨年不猜测表名。
- 公开源码已覆盖目录、模型、持久结构化查询、源聚合、有界任务、年度批量 CSV 交付（新增交付契约默认关闭）及版本化业务指标缺省映射（`metric_defaults`，示例 `national-metric-defaults-example-v5` 共 33 条，含抽蓄双向有符号 `30022001`/`00002001`、直流输送能力 `00002005`、频率 `00001001` 与断面限额）。`discover_national_bus` 与 `discover_national_measurements` 均可在未传 `business_scope` 时零指标目录请求解析 `metric_defaults`（显式传 `business_scope` 或 `metric_id` 时保留原口径），链路覆盖对象/来源发现、分片、检查点、预算、缺口与下载，并已在 `192.168.72.66:18007` 与隔离真源容器完成 S01–S10 / Q01–Q44 全量核对及有界 1 日交付实测闭环。

### 动态切片、调查绑定与调试源码

- 动态切片与参数化视图（`dynamic_slice.py`、`slice_tools.py`、`derived_trial.py`、`semantic_slice_source.py`）统一覆盖字典/清单（含国调 `kind="dictionary"` 及 `dc`/`converter` 映射）、变电站归属语义视图 V2（同时支持数据库 `query_source_records` 与国调 `query_national_model_records`）与时序请求（国调 `电网` 后缀自动重试）。准备阶段只做目录解析与访问计划检查并签发临时 `plan_ref`，支持来源引导、参数化试读、视图保存、渐进目录自动修订刷新与按回执续页/聚合引用，同时适配数据库、内网总线（生产量测工作流）与国调总线。
- 内网模型分页在源端报告总数时校验每页行数并拒绝提前短页；动态切片跳过并拒绝已停用的内网来源；两类总线均检查聚合准备、执行与结果读取工具是否齐备；数据库容器环境在缺少 `config/gateway.database.dameng.json` 时回退读取当前生效 `gateway.dameng.json` 达梦配置。
- 调查绑定与调试源码契约（`investigation.py`、`investigation_evidence.py`、`investigation_logs.py`、`debug_source.py`）提供授权调用查回、跨工作空间隔离、重复派发防重、`POST /investigations/v1/logs` 脱敏日志分页、离线发布源码身份摘要与 MCP 调试源码分块读取 v1（换版拒绝旧块、回滚复用）。

### 运行实例

- 66 三区研发是既有用例实例：`192.168.72.66:18001` / `18787`，实例 `0c266ac6-bf86-4137-ab7c-0e283331ab1f`。完整 Compose 列表在 `/opt/data-gateway/releases/national-business-map-20261110/compose-files.json`。提供方挂载在 `/opt/data-gateway/releases/national-provider-20261109/epri-national-dispatch-bus`。基础镜像为 `data-gateway:0.1.0-20261109-task-guidance-a37c8407f22d-amd64`，其上叠加后续挂载。
- 66 三区试用新实例：`192.168.72.66:18007`（MCP） / `18793`（工作台），实例 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，发行 `1.1.0-20261207-sanqu-trial`（`source_sha256=f215be33eac03f38e7a28ae7e5675333022bc635b1f722041a680bc4224c8096`），部署目录 `/opt/data-gateway/releases/sanqu-trial-18007-20261205/`；登记三方提供方并仅发布国调总线（对外 33 工具），加载 `metric_defaults` v5（33 条），启用 `DATA_GATEWAY_ACCESS_FILE`（`debug_source_read`）。（早期 `18005` 临时试装容器及 `18001`/`18787` 三区研发保留未动；Capstone 已全面升级，按用户 2026-12-06 指示不再对三区研发做升级/回退演练。）
- 63 既有实例：`192.168.72.63:18001` / `18787`，实例 `714e7a93-2670-4e27-b729-32834a5e0dee`。后续需在 63 另建新网关实例且仅接入电科院内网服务总线（`epri-service-bus`），当前暂未实施。
- 本机联调使用 `18001` / `18787`，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`，供 Capstone 连接。当前本机发布 [`20261212-p07-4368e1b`](../releases/2026-12-12-local-integration-p07.md)，字典修订 `f6063e96661589de3a05eccc87bc0e487bbfd5ad1c3e92f2f6798405bdfcea69`。MCP 发布 76 个工具，保留 4 个已验证视图。标准字典已实测，单查未开放的国调目录返回 `error`。本机研发使用 `18003` / `18789`，实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。
- 常用合成实例使用 `18005` / `18791`，实例 `a81a7876-4cf4-4021-b159-2b1177a73901`。隔离注册范例使用 `18007` / `18793`。合成数据保持虚构电网身份。
- 各实例的代码指纹、公开工具数和提供方开关以该实例的运行发现为准。真实业务内容留在内网。

### 目录、工作台与缓存

- 工作台管理目录显示全部已注册 provider 和工具集。MCP 发布目录只包含已发布工具。已上线 provider 按最近上线事件倒序分块。未上线 provider 集中在下方。
- 固定侧栏和标题区由 `workbench_layout.render_page` 共享。缓存、诊断和后续辅助页复用该布局。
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

- 内网服务总线（`192.168.40.32:20880` 2026-12-06 复测 `active: 26` 但 `ConModel`/`OrgModel` RPC 仍 10–25s 超时；`40.232:2030` 报 `spring/datasource ERROR`）真实量测与模型/目录 RPC 超时阻塞、63 仅内网总线新实例待部署及完整 Capstone 业务会话端到端验收未闭环（按用户 2026-12-06 指示暂缓 `epri-service-bus` 与 63；三区研发升级回退演练已取消）。
- 运行监视只有设计和计划，运行实例无该页面。
- 任务结果缓存的 TTL 和命中匹配未闭合；变更标记不能可靠判断全部表的缓存失效。
- S03 动态水库水位量测、S10 直接弃风/弃光指标、Q41 基建投产计划版本与 Q10/Q30 降温模型属源端数据/应用算法边界；部分指标对象表定义冲突（如 `13052001`/`11032024` 目录登记在发电机表而实际电网数据在 `SG_CON_PWRGRID_H1_MEA_*`/`STA_PLAN_*`）以及最大开机能力、可用容量、单位和工程质量语义缺口仍开放。
- 严格真实模型的参数、工况和源事务一致性仍有缺口。
- Linux 达梦驱动（已于 2026-12-06 实测确认 `SET TRANSACTION READ ONLY` 生效）缺少语句级超时与连接池；三份数据库驱动尚未抽离为共享包。
- 主仓 `tests/` 中部分早期 P07 前旧测试存在断言/夹具漂移（2026-12-06 逐文件巡检发现若干旧测试失败，其中 `test_execution_reliability.py` 死锁已修复；核心 `make test-fast` 246 项、国调 198 项、pytest 48 项及容器非可编辑 wheel `release_check` 均已通过闭环）。
- `slice_tools.py` 内部细分、44 个历史重导出 shim 下线与工作台前端 DOM 安全改造仍未完成。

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
- `docs/superpowers/specs/2026-11-10-gateway-monitor-design.md`：运行监视设计。
- `docs/superpowers/plans/2026-11-10-gateway-monitor.md`：运行监视计划。
- `docs/superpowers/specs/2026-11-25-derived-data-tools-design.md`、`docs/superpowers/specs/2026-11-26-dynamic-slice-workflow.md`：派生数据工具与动态切片设计规范。
- `src/data_gateway/aggregate_management.py`、`src/data_gateway/database/aggregate_cache.py`：聚合缓存和后台作业。
- `src/data_gateway/dynamic_slice.py`、`src/data_gateway/slice_tools.py`、`src/data_gateway/derived_trial.py`、`src/data_gateway/semantic_slice_source.py`、`src/data_gateway/semantic_slice_contract.py`：动态切片、参数化视图、切片视图 V2 与试读。
- `config/providers/epri-national-dispatch-bus.example.json`、`docs/releases/2026-12-05-sanqu-trial-18007.md`：国调缺省指标映射示例与 66 三区试用 `18007` 部署基线。
- `src/data_gateway/admin_routes.py`、`src/data_gateway/http_middleware.py`、`src/data_gateway/atomic_files.py`：管理/调查路由、鉴权中间件与原子安全写盘。
- `src/data_gateway/investigation.py`、`src/data_gateway/investigation_logs.py`、`src/data_gateway/debug_source.py`：调查绑定、脱敏日志与调试源码读取 v1。

仓库根目录没有 `CLAUDE.md` 或 `MEMORY.md`。

## Resume Instructions

1. 先读 `INDEX.md`，再读本文件、`RESUME-NEXT-SESSION.md` 和 `JOURNAL.md` 的最新记录。
2. 按 `docs/WORKLIST.md` 的活动包恢复。运行状态以交接和实例回执为准。
3. 检查 `git status` 和最近提交。保留工作区已有修改。
4. 正式日志只使用 `docs/status/JOURNAL.md`。
5. 真实业务内容留在内网。接口测试、合成验收和部署记录分别记账。
