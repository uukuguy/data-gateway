# docs/status INDEX

状态：🟢 active 为当前依据；🟡 decision-history 为决策历史；🔴 superseded 为已替代资料；⚫ scratch 为临时资料。

## Active

| File | Status | Purpose |
|---|---|---|
| CURRENT-STATE.md | 🟢 active | 结构快照与恢复入口 |
| JOURNAL.md | 🟢 active | 只追加的事件记录 |
| RESUME-NEXT-SESSION.md | 🟢 active | 活动会话恢复检查点或最终交接 |
| INDEX.md | 🟢 active | 文件索引 |
| DECISIONS.md | 🟢 active | 当前边界、选型与实现决策 |

## External anchors

- ../reviews/2026-10-27-tianjin-shanghai-gateway-acceptance.md：天津/上海与五省回归、SQLite时间索引优化、固定20261027-05。

- ../reviews/2026-10-27-hubei-zhejiang-gateway-acceptance.md：湖北/浙江220kV独立省级模型、业务与渐进取数验收，固定20261027-04。

- ../superpowers/specs/2026-10-27-progressive-grid-view-loading.md：顶层概览先显示、细节异步分页、三类进度及冷构建边界。

- ../validation/provincial-2026-10-27/：湖北/浙江独立省级模型及业务验收、北京并发热读回归。

- ../reviews/2026-10-27-beijing-model-gateway-acceptance.md：北京源结构/业务验收、固定发布20261027-03及应用接入。

- ../superpowers/plans/2026-10-27-prebuilt-model-cache.md：北京优先分批验收、双后端共享缓存与有界异步检查。
- ../validation/model-inspection-2026-10-27/：冷检查耗时、共享缓存与真实HTTP验收证据。

- ../WORKLIST.md：唯一工作包清单。
- ../数据网关总体设计与推进思路.md：总体设计。
- ../迎峰度夏总体运行分析最小贯通方案.md：应用验收场景。
- ../数据服务接入清单.md：数据服务契约收集。

- ../迎峰度夏业务问句与数据接口覆盖分析.md：44组问句、覆盖缺口与统一访问模块设计。

- ../coverage/README.md：扫描更新流程、职责与评价轴。
- ../coverage/迎峰度夏覆盖扫描.md：当前自动生成四层矩阵。
- ../superpowers/plans/2026-10-21-coverage-tracker.md：覆盖扫描实现计划。

- ../MCP数据服务语义与接口契约.md：完整范围、已实现十二工具与缺数据返回契约。

## Decision history

无独立历史文件。

## Archived

无归档。新增状态文件须同时登记索引。

## Implementation anchors

- ../../README.md：运行、接入与验证说明。
- ../superpowers/plans/2026-10-21-mcp-gateway.md：网关实现计划与完成项。
- ../api/mcp-tools.json：实际导出的MCP schema。
- ../evidence/2026-10-21-epri-mcp.json：真实研发网MCP验证证据。

- ../元数据接入与设备量测.md：字典交接、导入和设备服务接入。
- ../evidence/2026-10-21-epri-device-mcp.json：一次设备真实空数据验证。
- ../evidence/2026-10-21-service-inventory.json：当前服务目录快照。

- ../全国用电分析数据能力实现方案.md：当前queries统计与缓存依据。
- ../网关联调与capstone接入.md：离线、本机HTTP与外部应用对接。
- ../validation/summer-statistics-synthetic/report.md：当前统计与缓存合成验证。
- ../validation/national-demand-offline/report.md：全国数据未接入时的离线契约验证。

- ../validation/discovered-synthetic/report.md：标准MCP发现驱动的数据请求验收（合成）。
- ../validation/discovered-demand-offline/report.md：全国未映射/未接入时的数据请求支撑检查。
- ../validation/monthly-cache-synthetic/report.md：92天分钟级输入的辅助缓存基线。

- ../validation/application-requests-synthetic/report.md：标准应用请求逐项验收的合成测试记录。
- ../validation/application-requests-demand-offline/report.md：全国请求按发现能力核对及数据缺口记录。

- ../离线智能体验收与研发网复测.md：独立MCP client、五项离线推进、重放与交接包。
- ../validation/agent-demand-session/report.md：模型代入MCP执行与应用计算复核。
- ../validation/agent-demand-session/今夏用电分析.html：用户要求的单文件图表回答。
- ../validation/agent-demand-session/ui-checks.json：实际浏览器布局和交互检查。
- ../design/离线分析报告视觉说明.md：ui-ux-pro-max采用的视觉与可访问性规则。

- [任务要求入口与自主验证客户端设计](../任务要求入口与自主验证客户端设计.md)
- [自主客户端验收](../validation/自主客户端验收.md)
- [真实模型HTML](../validation/autonomous-report/report.html)
- [真实模型300字符Markdown](../validation/autonomous-brief-limited/report.md)

- ../validation/epri-retest-2026-10-22/report.md：研发网恢复后的真实短窗口MCP与缓存复测，隔离旧缓存，业务语义未核准。

- ../validation/epri-online-acceptance-2026-10-22/report.md：真实源七天、跨月、缓存及设备空数据复测，含首次采样误差记录。

- ../superpowers/plans/2026-10-22-online-manual-workbench.md：真实源人工工作台实施与验证计划。
- ../MCP工作台人工验收.md：启动、人工查询、模型分析、验收和证据操作说明。
- ../validation/online-workbench-2026-10-22/report.md：整夏真实源、三次真实模型、人工操作及109项回归证据。

- ../编码业务指向核查.md：文档已知对象类别、低置信指标候选、用户负责元数据映射及目录边界。

- ../数据侧元数据与服务接入设计.md：源视角保留、CSV/生产DB读取边界、MCP源访问与缓存职责。
- ../evidence/2026-10-22-source-metadata-audit.json：四个原始CSV哈希、正确行数、明确映射与源字段差异。

- ../validation/source-metadata-2026-10-22/report.md：源目录、真实量测、原生MCP模型报告及缓存边界验收。

- ../validation/source-offline-2026-10-22/report.md：研发网断开下真实MCP超时、目录可读、缓存与源访问状态验收。
- ../superpowers/plans/2026-10-22-offline-source-validation.md：P04离线状态实施边界。

- ../validation/source-reconnect-2026-10-23/report.md：研发网重连后的真实源与统计缓存复测。

- ../validation/real-source-matrix-2026-10-23/report.md：24组真实窗口、228项统计核对与模型语义复核。
- ../validation/real-source-agent-bypass-2026-10-23/report.md：显式bypass真实模型Markdown原始输出，有一处状态概括错误。
- ../superpowers/plans/2026-10-22-autonomous-validation-client.md：任务要求与自主验证客户端实施计划。

- ../数据服务扫描与MCP发现.md：独立配置扫描及完整源能力发现/调用契约。
- ../superpowers/plans/2026-10-23-measurement-discovery.md：量测完整发现、原生调用及扫描实施范围。
- ../validation/data-service-scan-2026-10-23/report.md：独立stdio网关与直接源的事实对齐。
- ../validation/data-service-scan-http-2026-10-23/report.md：当前运行HTTP MCP的事实对齐。
- ../validation/data-service-scan-stale-http-2026-10-23/report.md：旧HTTP缺发现入口的失败证据，后续实例已更新。
- ../validation/measurement-native-agent-2026-10-23/report.md：模型自主发现及原生调用原报告，秒级末时刻有文本错误，不替代扫描事实。

- ../validation/zero-service-sync-2026-10-23/report.md：真实源、同一HTTP进程从0/0扫描自动同步为4/52及取数证明。

- ../../deploy/README.md：amd64/arm64离线容器部署包及运维说明。
- ../superpowers/plans/2026-10-23-container-deployment.md：容器范围、配置/状态边界与验收计划。
- ../validation/container-deployment-2026-10-23/report.md：双架构真实运行、失败复现与实际离线包Compose演练。

- ../本地capstone网关部署.md：已运行的离线包网关地址、认证文件位置、网络与运维。
- ../validation/capstone-local-gateway-2026-10-23/report.md：capstone四后端容器内MCP发现及真实源取数验证。

- [达梦数据库客户端](../达梦数据库客户端.md)：本机及容器安装、SOCKS 绕过直连、验证入口。
- [达梦客户端验证](../validation/dameng-client-2026-10-23/report.md)：macOS/ARM64/AMD64 真实只读查询证据。

- [达梦数据库内容初查](../达梦数据库内容初查.md)：93 个有表模式、20125 张表及真实抽样，统计值与已验证数据分开。
- [双后端网关整体设计](../superpowers/specs/2026-10-23-dual-backend-gateway-design.md)：数据库优先、服务总线并行保留的统一契约设计稿。

- [SQLite本地快照容量评估](../SQLite本地快照容量评估.md)：明确业务首批逐表取舍；2025—2026窗口预算约78GB，2024—2026约149GB，保留不确定性与待补表。

- [达梦业务数据导出](../达梦业务数据导出.md)：基础1042表本地下载校验完成；2026五表补导与离线格式。
- [2021至2023历史数据量核查](../2021至2023历史数据量核查.md)：较早年度数据稀疏，表名与实际日期不一致的证据。

- [数据库后端与本地SQLite](../数据库后端与本地SQLite.md)：统一驱动、命令、快照与验证边界。
- [数据库MCP schema](../api/mcp-tools.database.json)：数据库配置的实际工具schema。

- [统一数据库后端验收](../validation/database-backend-2026-10-24/report.md)：全量快照建库、双驱动与容器证据及未完成边界。

- [业务能力服务整体设计](../业务能力服务整体设计.md)：用户确认的八类服务、共用机制与应用边界。
- [业务服务实施计划](../superpowers/plans/2026-10-24-business-services.md)：对象—模型—运行主线及首切片。
- [区域模型深化设计](../superpowers/specs/2026-10-24-regional-model-service.md)：设备连接、电气母线、参数与边界验收。
- [业务对象在线验收](../validation/business-services-2026-10-24/README.md)：完整SQLite上的业务对象HTTP MCP链。

- [区域范围与模型边界](../区域范围与模型服务边界.md)：实际父子归属核查、默认pandapower、预设/动态范围、远程交付及缓存边界。
- [业务服务实施顺序](../业务服务实施顺序.md)：模型收束后其余服务的依赖顺序与下一切片。

- [业务区域语义核查](../业务区域语义核查.md)：一级组合、六区字典、经营区/直调统计口径与历史调整证据。

- [模型元件选择初定规则](../模型元件选择初定规则.md)：可编辑电压层级规则、调度/位串缺口及实库预览边界。

- [研发网恢复后补导清单](../研发网恢复后补导清单.md)：DCC业务字段白名单补导及统计类候选核查；模型补导依赖与当前数据缺口。

- ../业务服务完成情况与缺口.md：八类当前实现、实测证据和数据/语义/研发/部署缺口。

- [MCP工作台与自主探索](../MCP工作台与自主探索.md)：语义数据目录、受控关联/聚合、覆盖索引与独立验证入口。
- [语义探索与工作台验收](../validation/semantic-exploration-2026-10-25/README.md)：完整SQLite HTTP及浏览器证据。

- [工作台参数获取验收](../validation/workbench-parameters-2026-10-25/README.md)：选择式必填参数、真实日期/来源、失效清理和无JSON查询。

- [网络部署与连接](../网络部署与连接.md)：HTTP默认、网络地址、认证文件、运行/研发入口及验证边界。

- [后端工具发布隔离验收](../validation/backend-isolation-2026-10-25/README.md)：后端配置统一决定工具注册、能力说明和客户端发现；SQLite41工具及网络/浏览器回归。

- [全网与六区域模型服务设计](../superpowers/specs/2026-10-25-grid-model-service-design.md)：P06双引擎模型、任务、MCP产物获取及真实验收范围（已实施，源缺口保留）。

- ../superpowers/plans/2026-10-25-grid-model-service.md：P06实施与验证步骤。

- ../validation/network-models-2026-10-25/source-audit.json：模型源字段、单位与状态缺口证据。

- ../电网模型MCP服务.md：模型工具、双格式、七范围、获取步骤及拓扑/计算边界。
- ../validation/network-models-2026-10-25/：实际七范围双格式MCP交付证据及模型数据审计。

- ../用户电力Skill核查与复用.md：用户脚本复核、线路参数表历史有数、隔离/接地刀闸及口径差异。

- ../validation/model-demo-2026-10-25/：显式演示模型的SDK对齐、MCP下载及客户端计算验证。
- ../validation/topology-views-2026-10-25/：可选分层、原始视图、稳定ID与完整分页的真实HTTP证据。

- ../superpowers/plans/2026-10-25-model-input-completion.md：场景输入、用途准备度及源参数转换实施与验收。

- ../validation/model-inputs-2026-10-25/：自定义场景HTTP获取/求解、合成严格输入及用途准备度验收；D24为当前契约。

- ../superpowers/plans/2026-10-25-agent-exploration-audit.md：SQLite/MCP自主探索审查范围与修补计划。
- ../validation/agent-exploration-audit-2026-10-25/：实际目录、元数据/数据差异、MCP探索前后对照证据。

- ../智能体表级自主探索与SQL取数.md：三条取数路径、原生SQL接口与客户端编程示例、实际类型/索引/布局边界。
- ../superpowers/specs/2026-10-25-native-readonly-sql-design.md：D25原生SQL执行与无LLM网关设计。

- ../validation/missing-business-subset-2026-10-25/：2764声明差集分类、26业务候选及3项有效声明之外的旁路核查；历史统计不是当前COUNT。

- ../superpowers/plans/2026-10-25-offline-dual-backend-release.md：最新amd64/arm64双后端离线交付、启动参数与验收计划。

- ../validation/offline-dual-backend-2026-10-25/：最新双架构离线包、后端切换、SDK实际隔离、本机完整快照部署与现场边界。

- ../validation/business-supplement-2026-10-26/README.md：30表补导、1077表新版快照、模型简表及固定本机连接验收。

- ../validation/dameng-primary-2026-10-26/：达梦主后端与SQLite辅助对照验证（进行中）。

- ../研发联调与离线验收环境.md：D27三环境及在线/断网切换命令。

- ../validation/dameng-primary-2026-10-26/rd-deployment.json：服务器最新离线包内网联调轻量验收通过（D28）。

- ../validation/business-completion-2026-10-26/README.md：73候选源端复核、48表第二次补导、1130表快照与状态语义搜索证据。

- ../validation/live-operating-inputs-2026-10-26/README.md：开关/机组/边界实际关联链与跨模式运行值完整性核查。

- ../validation/sqlite-offline-baseline-2026-10-26/README.md：D29有限收口验收；1131表基线、221绑定和双后端轻量对照。

- ../superpowers/specs/2026-10-26-purpose-grid-model-capstone-response.md：回复Capstone的模型数据契约设计稿，优先接线数据与计算结果身份映射；新增接口未发布。

- ../superpowers/plans/2026-10-26-electrical-model-data.md：P06版本化电气结构及元素映射实施与验证计划。

- ../validation/electrical-views-2026-10-26/：新MCP工具schema、两区域真实局部接线及版本错误证据；开发验收。

- `docs/superpowers/specs/2026-10-26-multilevel-grid-model-design.md` — 组合范围及同版分层展示建议，含当前支持边界和工作台目录修复。
- `docs/validation/electrical-views-2026-10-26/remaining-regions/` — 其余四区域结构验收、组合目录成员核验及工作台修复证据。

- `docs/superpowers/plans/2026-10-26-multilevel-grid-implementation.md` — 组合与v2分层电网实施计划。
- `docs/superpowers/specs/2026-10-26-capstone-multilevel-grid-integration.md` — Capstone可执行接入契约：10模型、opt-in v2、摘要成员、同版下钻。
- `docs/validation/multilevel-views-2026-10-26/` — 组合/国网实际HTTP分页及分层验收，保留初次查询超时证据。

- `docs/superpowers/plans/2026-10-27-gateway-self-description.md` — 全网关MCP自描述实施计划。
- `docs/validation/agent-discovery-2026-10-27/` — 仅地址/认证客户端验收证据，含初次非结构化错误发现。

- `docs/superpowers/specs/2026-10-27-capstone-mcp-self-discovery.md` — Capstone自发现及结构化错误保留约定；无应用代码改动。

- `docs/superpowers/plans/2026-10-27-workbench-contracts.md` — 工作台实时指引、工具契约与错误恢复适配计划，无旧版兼容。
- `docs/validation/workbench-contracts-2026-10-27/` — 工作台模块/路由测试、真实浏览器流程及固定联调MCP复验。

- `docs/调控业务数据能力与测试指令.md` — 面向调控用户的业务能力说明、14条独立指令及5套20条递进指令；基于固定联调实际数据。
- `docs/validation/dispatch-guide-2026-10-27/` — 编写指令时的MCP原始取数、复算对照值和复测脚本。

- ../superpowers/specs/2026-10-28-gateway-call-diagnostics-design.md：调用日志、跨层关联、耗时归因及运维查询方案，待实施。

- ../superpowers/plans/2026-10-28-gateway-diagnostics.md：任务关联诊断第一阶段实施及远端验收。

- ../Capstone任务执行链诊断接入要求.md：应用调用层_meta注入、交互修订/重试/复用/取消、用户进度及联合验收要求。

- ../superpowers/specs/2026-10-28-synthetic-grid-library-design.md：用户批准的合成经营区、8专项、业务配套设计。
- ../superpowers/plans/2026-10-28-synthetic-grid-library.md：合成研究库实施与验证进度。
- ../synthetic-model-fixtures.md：合成电网生成、运行、计算与覆盖边界。
- ../confidential-offline-development.md：保密离线开发入口、隔离与真实数据处置边界。
- ../reviews/synthetic-grid-library-generator-report.md：研究26/专项36次数值证据和实现说明。
- ../reviews/synthetic-production-contract-map.md：实际工具/表契约与模拟扩展能力边界。
- ../reviews/synthetic-suite-review.md：统一入口与业务数据审查及修复。
- ../reviews/synthetic-model-library-review.md：模型/专项来源校验、同步区与计数审查。
- ../reviews/synthetic-business-review.md：业务功率平衡、维护容量与对照口径审查。

- ../superpowers/specs/2026-10-28-research-report-data-contract.md：三年迎峰度夏/天气/台风报告用例的MCP、数据与应用职责调整评估，新增需求尚未实施。

- [统一业务工具集实施](../superpowers/plans/2026-10-28-stable-tool-catalog.md)：65项稳定契约、源能力分离、独立合成验收。

- [数据源适配与团队MCP级联设计建议](../superpowers/specs/2026-10-28-source-adaptation-and-mcp-federation.md)：稳定核心、扩展包、交叉来源、路由与追踪；设计未实施。

- [网关准备与外部接入工作记录](../superpowers/specs/2026-10-28-gateway-readiness-and-collaboration.md)：P07优先准备；P08 MCP协作、P09内网dsv4flash接入研发程序暂记录。
- [Capstone网关实例标识](../Capstone网关实例标识.md)：握手扩展、持久UUID和兼容读取。

- [提供者适配边界第一切片](../design/provider-adapter-boundary.md)：显式身份/渠道、records.query绑定、来源与诊断，外部协议尚未接入。
- [第一切片实施](../superpowers/plans/2026-10-28-provider-boundary-first-slice.md)：P07范围与验证。

- [提供者映射时序切片](../superpowers/plans/2026-10-28-provider-series-slice.md)：显式时序绑定、缓存与错误兼容；独立临时验收。

- [数据网关架构设计（实施依据）](../architecture/数据网关架构设计.md)：工具集注册、唯一归属、数据环境、开关配置及首阶段边界；替代此前业务包中心方案。

## 当前注册架构与发布锚点

- ../architecture/工具集契约与发布设计.md：统一契约、默认预注册、持续发布和数据源边界。
- ../validation/2026-10-29-registration-architecture.md：579项回归与真实客户端本地验收。
- ../integration/capstone-toolset-registration.md：动态发现、契约接纳及应用配合边界。
- ../../runtime/releases/rd-deployment-20261029/README.md：已验收离线包，远端尚未部署。

- `DECISIONS.md` D35：验证日期粒度、省略边界及查询预算；当前有效。

- `DECISIONS.md` D36：工具执行状态与数据完整性分开；未知/执行错误不提升成功。

- [内网联调部署里程碑](../releases/2026-11-02-intranet-integration.md)：源码tag、部署指纹、验收与未关闭边界。
