# Current State

## Project Snapshot

- Project: 电网智能体数据网关。
- Current branch: main。
- Theme-level focus: 国调独立提供方的可靠取数、大表聚合与跨年执行；公开 MCP 批量文件交付已完成离线研发验收；本机联调程序已更新至20261113-architecture-improvements，现有工具开通策略保持。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: 本轮架构改进P07-R1–R4已完成源码与离线验收；P07整体仍独立管理。完整智能体任务、真实团队接入及部署验收仍属未闭环范围。

## Current Architecture

- 网关向智能体提供数据工具。Capstone 负责任务编排、求解和报告。工具集是工具的组织单位。
- `server.py` 提供平台入口。`toolset_runtime.py` 加载和分发。`registration_contract.py` 校验契约。`toolset_management.py` 管理修订和发布。`registered_contracts.py` 提供运行注册目录的自描述。
- 契约以 registration_id、工具集 id、工具 id 标识归属。新导入的工具集默认未开通。公开工具名称在实例内唯一。执行绑定为 local、http、mcp。
- 来源身份来自当前已发布且获授权的 provider。`metadata.data_environment` 声明连接环境。实例 UUID 独立持久保存。`serverInfo.name` 固定为 `sgai-grid-data-gateway`。
- 网关公共规则与 provider 业务声明分离。标准发现只组合当前可见声明。规范见 `docs/integration/provider-self-description.md`。

### 国调提供方

- 代码在 `providers/epri-national-dispatch-bus`。ID 为 `epri-national-dispatch-bus`。显示名为“国调总线 · 电科院”。与内网总线的来源、引用和状态互相独立。
- 66 只发布该提供方的 4 个原生工具集、14 个业务工具，以及 5 个平台工具。组织模型未授权。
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
- 公开源码已覆盖目录、模型、持久结构化查询、源聚合、有界任务及年度批量 CSV 交付，新增交付契约默认关闭且未部署。链路支持业务指标解析、显式全口径优先、来源发现、分片、检查点、预算、缺口和下载。原始采样与独立小时均值导出已分开，支持有效/未知/无效计数、空桶及不完整窗口标记，年度合成与恢复验收已通过。一次性真实年度直连导出不替代公开能力验收。

### 运行实例

- 66 三区研发是首要部署与验收实例：`192.168.72.66:18001` / `18787`，实例 `0c266ac6-bf86-4137-ab7c-0e283331ab1f`。
- 66 的完整 Compose 列表在 `/opt/data-gateway/releases/national-business-map-20261110/compose-files.json`。提供方挂载在 `/opt/data-gateway/releases/national-provider-20261109/epri-national-dispatch-bus`。基础镜像为 `data-gateway:0.1.0-20261109-task-guidance-a37c8407f22d-amd64`，其上叠加后续挂载。
- 63 保持既有实例策略：`192.168.72.63:18001` / `18787`，实例 `714e7a93-2670-4e27-b729-32834a5e0dee`。它可以构建，当前不作为首要切换目标。
- 本机联调使用 `18001` / `18787`，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`，供 Capstone 连接。本机研发使用 `18003` / `18789`，实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。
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

- HTTP 可用 `DATA_GATEWAY_ACCESS_FILE` 按 provider ID 限制发现、读取和调用。stdio 保持本机完整调用。这项访问控制尚未部署到内网。
- 内网 `epri-service-bus` 登记九组 49 个工具。生产、通用和自主查询占 42 个。独立测试组 7 个，默认关闭。工具开关按实例持久化。
- 内网量测批量入口保留逐片结果和失败原因，单页共享扫描、输出和时间预算。它不替代国调公开 MCP 的文件交付链。
- 总线历史环境由各源的 `data_environment` 声明。本机总线是历史副本。数据库的 `local-business-copy` 标签只描述数据库副本。
- 业务 SQLite 基线由 `config/gateway.database.sqlite.json` 指向 `runtime/sqlite/offline-baseline-20261026`。合成库只补边界测试。
- 使用 `serve_network` 的实例以 `gateway.<backend>.json` 和 `launcher.json` 为人工输入。`.gateway.applied.json` 与 `.launcher.applied.json` 是生成检查点。
- 异步任务状态为 preparing、queued、running、succeeded、failed。后续读取以当次 `data.next_action` 或 `provenance.agent_guidance.next_actions` 为准。
- 渐进发现使用 `data-gateway/progressive-discovery`。发布修订、单工具版本和摘要版本互相分离。提供方自描述变化会使旧的精确发布快照失效。

## Open Problems

- 公开 MCP 年度批量 CSV 已完成离线验收；真实团队及部署验收仍未闭环。
- 运行监视只有设计和计划。运行实例没有该页面。
- 任务结果缓存的 TTL 和命中匹配未闭合。
- 频率等指标的专表路由，以及部分指标的对象定义冲突，仍开放。
- 变更标记不能可靠判断全部表的缓存失效。
- 通用重型取数缺少异步执行和原始记录分页。
- 全量回归仍有失败项和错误项。部署记录与全量测试通过互相独立。
- 最大开机能力、可用容量、单位和工程质量仍未确认。空白保持缺口。
- 完整 Capstone 研究任务、应用侧任务关联和真实团队接入未联合验收。
- 严格真实模型的参数、工况和源事务一致性仍有缺口。

## Key Files

### State / handoff

- `docs/status/RESUME-NEXT-SESSION.md`：会话交接。
- `docs/status/CURRENT-STATE.md`：本结构快照。
- `docs/status/JOURNAL.md`：正式事件日志。
- `docs/status/DECISIONS.md`：边界和选型。
- `docs/status/INDEX.md`：状态文件索引。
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
- `src/data_gateway/aggregate_management.py`、`src/data_gateway/database/aggregate_cache.py`：聚合缓存和后台作业。

仓库根目录没有 `CLAUDE.md` 或 `MEMORY.md`。

## Resume Instructions

1. 先读 `INDEX.md`，再读本文件、`RESUME-NEXT-SESSION.md` 和 `JOURNAL.md` 的最新记录。
2. 按 `docs/WORKLIST.md` 的活动包恢复。运行状态以交接和实例回执为准。
3. 检查 `git status` 和最近提交。保留工作区已有修改。
4. 正式日志只使用 `docs/status/JOURNAL.md`。
5. 真实业务内容留在内网。接口测试、合成验收和部署记录分别记账。
