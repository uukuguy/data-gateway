# Current State

## Project Snapshot

- Project: 电网智能体数据网关。
- Current branch: main。
- Theme-level focus: 统一数据工具注册、数据源隔离、合成离线研发及迎峰度夏应用验证。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: P07工具集统一注册与应用验收；完整智能体任务、真实团队接入及部署验收仍属未闭环范围。

## Current Architecture

- 数据网关向智能体应用提供数据工具；Capstone负责研究任务、工具编排、求解及报告。工具集是工具的内聚组织，不使用“业务包”作为正式组件。
- `server.py`提供平台入口；`toolset_runtime.py`统一加载和分发；`registration_contract.py`校验契约；`toolset_management.py`管理修订及发布；`registered_contracts.py`从运行注册目录提供自描述。
- 默认契约共 20 个工具集文件、64 个工具条目，外加 5 个平台接口。主提供方 `grid-default`（显示名电科院达梦数据库）有 14 个工具集、52 个数据工具，缺省开通。扩展提供方 `epri-service-bus`（电科院服务总线）有 6 个工具集、12 个工具，`enabled` 为 false。默认集与扩展集使用同一注册契约。客户端可见目录以 `discover_gateway` 为准。`check_gateway_contract` 只返回本实例的 `instance_id` 和 `contract_updated_at`；该时间只在对外契约变化时更新。
- 契约以registration_id、工具集id、工具id标识归属。支持完整/部分/批量导入、差异预览、移除确认、不可变修订、回退、反向导出及实例开关。公开工具名称唯一，不覆盖其他提供方的贡献。新导入的工具集默认未开通，不进入可调用目录。
- 一个实例接纳一家主提供方和零到多个扩展提供方。`PROVIDER_RELATIONS` 中 `grid-default` 的 role 是主，`epri-service-bus` 的 role 是扩展且 `same_data` 为 false。互斥提供方不在同一实例开通。选择策略是 `provider-selection/1`。同一请求优先主提供方的业务工具，不同时调用两边，也不合并结果。
- 执行绑定为 local、http、mcp。进程内实现目前使用 Python，HTTP 服务语言不限。电科院服务总线走扩展提供方契约，默认关闭，达梦工具不调用它的数据集目录或 CSV 路径。注册传输按连接复用上游 MCP 会话，传输失败重连一次并重新核对契约；发现导入仍是一次性会话。工作台的开通、禁用和已开通工具集的契约更新由收到请求的网关进程立即生效，不必重启。另一进程不会热加载这次变更。MCP 地址可导入整个服务，不要求对方提供工具集划分。未提供或划分不完整时，整个服务作为一个工具集；仅当 data-gateway://toolsets 完整覆盖全部工具时才按其划分。
- 异步任务、分页和后续读取以当次返回的 `data.next_action` 或 `provenance.agent_guidance.next_actions` 为准。任务状态是 preparing、queued、running、succeeded、failed。视图载荷 `state=ready` 是 `gateway-electrical-view/1` 和 `/2` 的终态，读取入口在 `streams` 和 `next_actions`。
- 每个默认工具集有独立`implementation.py`和`operations.py`及随软件契约。`service.Gateway`保留提供方兼容与共享资源；平台最小上下文是`InstanceContext`。`tool_profiles.py`仅为默认提供方能力要求的兼容入口，不决定整个网关的工具集。
- 平台独立维护diagnostics约定，零工具集时也可发现。五个平台接口回传关联字段；数据工具集只引用通用约定，不能替换。Capstone需在调用适配层一次实现元数据注入，不能靠自描述自动修改客户端代码。
- 实例拥有数据源配置与惰性共享适配；独立MCP/API服务拥有自己的数据库连接。实例区分历史、合成和生产环境，不跨环境自动补齐。注册存在、配置就绪、源端连通、数据覆盖分别表达。
- 数据库公共库提供目录、记录、时序及统计，达梦与本地快照复用适配和工具契约。元数据可独立配置，来源、单位、时间口径及缺口随结果返回。统计统一queries，使用有界按月缓存、显式刷新/绕过及请求预算。
- 电气模型由结构、参数、准备度、产物映射和异步作业组件组成；源结构、计算输入、demo与实测工况分开。模型捕获和分页绑定版本，事务一致性未自动获得保证；求解和专业结果归应用侧。
- 合成研发由`scripts/build_synthetic_suite.py`统一生成模型、业务表、元数据和场景；包含省级、区域、经营区及8类专项。合成模型/业务数据不能被描述为真实生产覆盖，SYN扩展表不是生产接口承诺。
- 离线启动器使用明确合成来源和网络隔离。只放行既有回环TCP响应所需的sendmsg；UDP、外部DNS及非许可新连接仍拒绝。
- 非root容器镜像支持gateway/client/workbench等角色，依赖及两个模型引擎隔离。数据与凭据外置只读；状态按实例/后端管理。部署包不含真实业务库或私有凭据。

- 数据库工具允许省略时间边界：开始取已登记来源最早记录，结束取执行时当前时间；实际边界随provenance返回。查询预算不变。工作台使用日期控件并按结束当天包含解释，静态脚本带内容版本与no-store。

- 断面/路径/厂站连接工具通过provenance.result_assessment分开执行状态与数据发现；工作台已知完整读取显示执行成功，保留原partial/gaps。未知及执行错误不提升，异常根因不自动归为源数据。

## Runtime Boundaries

- 本机联调：18001 / 18787，Capstone 使用的入口，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`。保留实例身份和连接令牌。不把联调当作实验场。
- 本机研发：18003 / 18789，实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。网关验证入口。保留实例身份、认证和数据源配置。
- 常用合成：18005 / 18791，实例 `a81a7876-4cf4-4021-b159-2b1177a73901`。数据是虚构电网。不改成北京电网，不更换令牌，未经授权不重建研究夹具。
- 隔离注册范例：18007 / 18793，数据方MCP18009、API18019；与现用应用入口分开。
- 临时离线安装及研究测试实例按需运行，结束后关闭，保留验证材料。
- 研发服务器内网联调：192.168.72.63:18001 / 18787。已部署 `0.1.0-20261101-3ea82196`；55工具/19工具集，达梦后端；部署记录 `runtime/releases/rd-deployment-20261101/deployment-status.json`。旧版及状态备份保留。
- 真实业务内容及详细诊断留内网，不传本机或外网模型。历史快照留存路径不代表允许读取或外发；离线测试使用生成的合成数据。

## Open Problems

- 全量回归641项中22失败17出错，待逐项归因；部署里程碑不等于全量测试通过。

- 完整Capstone研究任务与应用侧任务关联元数据尚未联合验收。
- 电科院真实MCP、华东生产服务总线接入尚未验收。电科院内部数据库不是共享资源。
- 服务总线内网接入研发程序需仅使用dsv4flash；与实际生产调用适配分开，尚未实施。
- 真实模型数据覆盖、完整计算工况及源事务一致性不能由合成验收替代。

## Key Files

- `docs/architecture/工具集契约与发布设计.md`、`数据网关架构设计.md`：现行架构依据。
- `src/data_gateway/assets/toolsets/registration.schema.json`：统一注册机器契约。
- `src/data_gateway/assets/toolsets/defaults/`、`default_toolsets/`：默认契约及内聚实现。
- `src/data_gateway/platform_contracts.py`、`assets/platform/concepts.json`：平台通用约定。
- `src/data_gateway/gateway_contracts.py`：`PROVIDER_RELATIONS` 与工具选择层级。
- `src/data_gateway/contract_publication.py`：对外契约指纹和 `contract_updated_at`。只在说明、Schema、提供方选择或运行规则变化时更新。
- `src/data_gateway/instance_context.py`、`instance_data_sources.py`：实例资源和数据源配置边界。
- `examples/table-data-provider/README.md`：可独立运行的三种接入范例。
- `scripts/validate_capstone_local_architecture.py`：真实客户端本地验收。
- `docs/validation/2026-10-29-registration-architecture.md`：新架构验收范围及证据。
- `docs/Capstone任务执行链诊断接入要求.md`：应用侧一次性协议适配要求。
- `docs/研发联调与离线验收环境.md`、`runtime/connections/`：实例分工及受限连接文件。
- `docs/WORKLIST.md`：唯一工作包清单。
- `docs/releases/2026-11-02-intranet-integration.md`：内网部署里程碑、源码指纹及全量回归边界。
- `docs/status/INDEX.md`、`DECISIONS.md`、`JOURNAL.md`、`RESUME-NEXT-SESSION.md`：索引、决策、事件和交接。
- `CLAUDE.md`、`MEMORY.md`：当前仓库无这两个文件，不假定自动加载。

## Resume Instructions

1. 先读INDEX，再读本文件、RESUME及JOURNAL最新记录。
2. 按WORKLIST活动包恢复，当前发布状态以RESUME及机器回执为准。
3. 检查git status和最近提交；保留工作区已有修改，禁止整体提交或回退。
4. 不输出凭据、不读取真实业务基线，不把接口测试称为完整智能体或真实源验收。
