# docs/status INDEX

## 如何接手

1. 先读[下一次交接](RESUME-NEXT-SESSION.md)的 TL;DR。在仓库根目录用 `git status -sb`、`git log -5 --oneline` 核对分支和本地改动。根据本次请求选择要继续的任务。
2. 怀疑交接滞后时，查看 `git log -1 -- docs/status/RESUME-NEXT-SESSION.md` 之后的提交、未提交差异和[日志](JOURNAL.md)末尾。重检目标实例后再引用运行状态。文件修改时间会随检出变化。
3. 有新证据或排除的路径，在日志末尾按日期追加短条目，纠错也另记。交接时更新同一份 RESUME，写清目标、已验证的版本与范围、阻塞项、下一步和复验入口。长任务中断前标记为检查点。并行工作按主题合并，保留其他人未完的事项。
4. 结构或工作包变化时更新[结构快照](CURRENT-STATE.md)，长期取舍写入[决策](DECISIONS.md)，增删专题时维护本索引。按需查阅下方资料，无需在每次会话加载全部历史。

直接读写 Markdown 即可交接。原有 `project-state` 和可选的 `project-handoff` 沿用相同文件，一次会话只需一种方式。跨仓只同步契约、版本和待对方验证的事项，各仓独立记录结果。

工作包归[研发清单](../WORKLIST.md)。内网交付包和私有快照只记用途与保管位置，不将原件带入云端。

状态：🟢 active 为当前依据；🟡 decision-history 为决策历史；🔴 superseded 为已替代资料；⚫ scratch 为临时资料。

## Active

- [组合工具、采样窗与跨仓复验](../validation/2026-12-27-sample-window.md)记录 `272dfa7` 的候选边界、摘要计算、证明范围和升级检查。
- [P0 发布验证和内网复验清单](../validation/2026-12-27-p0-release.md)汇总新旧四种组合、快照身份、回源与作业状态机、已知限制和回退条件。协议见[国调业务导航](../integration/2026-12-26-gateway-navigation-v1.md)。

| File | Status | Purpose |
|---|---|---|
| [CURRENT-STATE.md](CURRENT-STATE.md) | 🟢 active | 结构快照与恢复入口 |
| [JOURNAL.md](JOURNAL.md) | 🟢 active | 只追加的事件记录 |
| [RESUME-NEXT-SESSION.md](RESUME-NEXT-SESSION.md) | 🟢 active | 活动会话恢复检查点或最终交接 |
| [INDEX.md](INDEX.md) | 🟢 active | 文件索引 |
| [DECISIONS.md](DECISIONS.md) | 🟢 active | 当前边界、选型与实现决策。含公开 MCP 批量交付与一次性导出的分界。 |
| [2026-11-30-design-code-review-handoff.md](2026-11-30-design-code-review-handoff.md) | 🟢 active | 设计与代码评审、修复及验证边界 |

## External anchors

- 三区 `r41b` 完整交付目录仅在本地保留，入口为 `deliverables/2026-12-25-sanqu-r41b-handoff/README.md`。包含四份双格式指南（11 张图）、同主机共存部署套件（`18009`/`18795`/`19023`）和 `data-gateway-sanqu-r41b-handoff.tar.gz`（158 MB）。

- [形式化验证设计及实施记录](../../tools/gateway_verification/README.md)记录 Lean 4、TLA+ 与回归测试联动检查入口（`make check-gateway-verification`）。
- [国调特征值服务核验](../integration/2026-12-24-national-precomputed-features.md)与[Capstone 协作交接说明](../integration/2026-12-24-capstone-national-features-handoff.md)记录四类日特征表、专用月度接口 `4005` 及回执 v2 边界。
- [国调 CASE 管理与文件服务接入评估](../integration/2026-12-24-national-case-file-service.md)记录 CASE/文件服务接口差异与三区 `4005`/注册中心实测。
- [国调电网回源保护协议 v1](../integration/2026-12-23-gateway-source-access-v1.md)与[三区国调总线访问核查](../reviews/2026-12-23-sanqu-national-access.md)记录单实例护栏与调用核查口径。
- [国调历史算例工作台](../integration/2026-12-22-national-case-workbench.md)、[SGAI-AH4](../integration/2026-12-22-capstone-ah4.md)、[SGAI-AH5](../integration/SGAI-AH5.md)与[SGAI-AH13](../integration/SGAI-AH13.md)记录 70 个历史站级等值算例及复算边界。

- [国调电网算例与 Capstone 接入](../integration/2026-12-21-national-grid-cases.md)记录国调单源模型、研究算例、原生下载与双引擎计算边界。

- [Capstone 渐进式实例数据认知协同回复](../integration/2026-12-20-capstone-progressive-knowledge-response.md)确认 P0–P2 四项契约落地（`r32`、`gateway://instance-profile/v1`、`provenance.semantic_notes`、国调 `grid_industry_default` 单位与 `gateway-slice-view-proposal/1` 审核入口）及单源会话对齐要求。

- [国调历史回放与本地联调验收](../validation/2026-12-19-grid-replay.md)记录安徽/河北电网离线回放、本地 `18001` 接入与原题复验。

- [国调 Atlas 在线归属与同窗对拍](../validation/2026-12-18-national-atlas.md)记录 1,241 条声明、十路方法、模型关系、原题回归和 验收边界。

- [Capstone 离线导图联调说明](../integration/2026-12-18-capstone-offline-atlas-handoff.md)记录安徽电网两次实测、长响应预览、缺失分区处理与自主会话验收。

- [国调离线导图与快照交换契约](../integration/2026-12-17-national-offline-atlas.md)记录本机三工具、快照边界及第二阶段交换格式草案。

- [国调内生数据导图与元数据检索实施方案](../design/2026-12-17-national-data-atlas-plan.md)（本地和三区 r28 已同步，[Phase 4 真实指令验收仍开放](../validation/2026-12-18-atlas-instruction-review.md)，见 [r28 验收](../validation/2026-12-18-national-atlas.md)）：基于 66 全量日志与 `SG_SYS_MEAS_B` 现场实证，明确 Data Gateway 与 AKG 分工、废除 `TABLE_NAME_ENG` 硬门禁放行 84.6% 电网指标、构建离线多维数据导图索引及实证覆盖画像，并定义多选项暴露契约 `choice_points`。
- [Capstone 国调执行链协同调优说明](../integration/2026-12-17-capstone-national-execution-tuning.md)拆解端到端与网关服务端耗时口径（76.18s vs 9.83s），明确两轮优化能力及 Capstone 侧并行/批量/一步参数/小时汇总调优规范。
- [AKG 双仓协作与验收](../integration/2026-12-12-akg-cooperation.md)记录 P07 与独立 AKG A02/A03 的接口、回归入口和现场边界。

- [总线访问服务需求 v0.1](../integration/2026-12-14-bus-access-service.md)与[v0.2 评审确认](../integration/2026-12-14-bus-access-service-v0.2.md)记录 P10 / AKG A03.5 的跨仓离线契约与分步验收口径。
- [P10 国调总线访问服务离线验收记录](../validation/2026-12-14-bus-access-p10.md)记录 P10.1 与 P10.2 的双语言一致性、隔离治理验证及制品 SHA-256 清单。
- [P10.3 内网国调 SDK 实测对照记录](../validation/2026-12-15-bus-access-p10-3-intranet.md)记录 `192.168.72.66` 真实 SDK 签名、Fastjson 非严格对象键与 `getErr_info()` 适配，以及直调与双语言访问服务对拍结论。
- [国调总线待补充接入清单](../integration/2026-12-08-国调总线待补充接入清单.md)记录国调模型与量测待补接口范围。

- [本机联调验收](../releases/2026-12-12-local-integration-p07.md)记录 `4368e1b` 的部署、运行对照及回退边界。

- [P07 评审改进与验证记录](../validation/2026-12-12-p07-review-improvements.md)记录 H1–H5、M1–M8 的代码落点、合成验证及上线边界。

- [Data Gateway 产品定位与演进路线](../architecture/2026-12-12-data-gateway-product-roadmap.md)记录 AKG 分工、S07 候选试点及准入条件。本文为产品建议，工作包状态以 WORKLIST 为准。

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

- ../superpowers/plans/2026-11-05-dameng-cache-release.md：达梦缓存、工作台操作与内网发布验收。

- ../releases/2026-11-05-intranet-cache.md：内网a8a5d8b7发布、缓存验证及后台构建边界；DECISIONS.md D37为更新规则。

- `DECISIONS.md` D38/D39：24小时先核对再决定重建；所有后续工作台页面复用固定侧栏与标题区。

- `DECISIONS.md` D40：中断持久化、防重复尝试、按规模预算和名字空间分组。

- `DECISIONS.md` D41：源修改时间、失效高亮、无时间列计数及聚合/原始取数能力边界。

- `DECISIONS.md` D42：自动核对能力边界、分钟级倒计时及工作台独立更新。

- ../releases/2026-11-05-sanqu-development.md：三区服务部署、Capstone连接及数据源网络待解决边界。

- `DECISIONS.md` D43及../releases/2026-11-05-sanqu-development.md：三区路由根因、持久化修复与独立客户端验证，旧网络阻塞已解除。

- `DECISIONS.md` D44：内网服务总线显示名、稳定provider_id及未来生产提供方独立命名。

- ../releases/2026-11-05-integration-latest.md：本机及内网联调统一5eda83b5，缓存兼容迁移与实际MCP验收。

- ../releases/2026-11-05-mcp-refresh-integration.md：分类刷新、缺契约原生验证、远程工作台与三环境同版本。
- ../integration/电科院MCP服务接入操作说明-2026-11-05.md：协议报文、分类交接及当前协同分工。

- `DECISIONS.md` D45：独立目录/查询MCP的运行与依赖边界，目录直读与总线量测分离；总线复用原provider。

- ../superpowers/specs/2026-11-05-independent-catalog-query-mcp.md：目录与结构化查询两个独立服务及 Capstone 三入口设计，已实施；取代旧离线目录路径。

- ../integration/独立目录与查询MCP接入.md：三区三入口、连接总包及受管资源接入步骤、实际只读边界与验收。
- ../validation/independent-mcp-2026-11-05/：独立服务18项测试、真实组合和Capstone适配器脱敏证据。

- `DECISIONS.md` D46：provider后端解耦但依赖网关运行；独立MCP保留services/，各项目提供Makefile。
- 验证：`../validation/provider-coexistence-2026-11-05/`，原三区网关复用及三环境版本一致证据。

- DECISIONS.md D47：总线不保留旧工具兼容，Capstone场景采用skills；本轮仅示范及实现指南，未安装。

- ../releases/2026-11-06-bus-server-analytics.md：首批四项服务端计算、本机发行与未实现边界。
- ../superpowers/plans/2026-11-06-bus-server-analytics.md：已批准P0首批实施及源页/P1后续。

- [总线客户端契约三环境发布](../releases/2026-11-07-bus-client-contracts.md)：当前发行、来源指纹、目录构建、路由、验收与剩余边界。

- [本机离线契约与总线故障验收](../releases/2026-11-07-local-offline-contract-validation.md)：本机部署版本、真实客户端响应性与失败诊断证据。

- [渐进式契约发现评审](../integration/2026-11-07-progressive-disclosure-review.md)：Capstone提案核对、版本语义及建议协议，尚未实现。

- [渐进发现v1实际协议](../integration/Capstone渐进契约发现协议-v1.md)与[本机验收](../releases/2026-11-07-progressive-discovery-v1.md)：握手轻量目录、批量分段、派发前版本绑定及首次业务调用零tools/list。

- [迎峰度夏能力核查与长时段处理](../integration/迎峰度夏工具能力核查与长时段分析.md)：历史副本来源、Grok误读根因、整季分片预算、records显式转换及分析边界。

- [历史副本与整季分析本机发布](../releases/2026-11-08-season-analysis-support.md)：46公开工具、显式长范围、records转换、回归和HTTP MCP元数据验收。

- [Capstone接入与执行约定](../integration/Capstone数据网关接入与执行约定.md)：短入口、版本缓存、环境、引用、预算和材料导航。
- [Capstone迎峰度夏任务指导](../integration/Capstone迎峰度夏分析任务指导.md)：章节证据矩阵与长范围编排。
- [Capstone流程验收](../validation/Capstone迎峰度夏流程验收.md)：105次合成MCP调用、92天、重连/特征/失败及分层未验收项。
- [Capstone报告契约发布](../releases/2026-11-08-capstone-report-contract.md)：bucket_origin、独立参考客户端、本机实际发布与验收边界。
- ../superpowers/plans/2026-11-08-capstone-entry-and-report-acceptance.md：已确认三层指导方案、隔离流程验收及执行范围。

- [66三区研发优先发布与真实源验收](../releases/2026-11-08-sanqu-capstone-report.md)：网关/工作台同版、62工具分布、权限写回故障修复及一条路由的有界成功；63未切。

- ../releases/2026-11-08-source-discovery.md：66优先量测键发现、表访问策略、真实源有界验证及未完范围；P07继续。

- ../integration/生产服务总线全景探索与数据视图验收-2026-11-08.md：25服务、1496表分类、1021有界遍历、72历史表记录及现有目录完整性。
- ../releases/2026-11-08-bus-directory.md：独立服务总线目录页、首页概况、六字侧栏、66实际周期/暂停续跑与统一发行。
- ../superpowers/specs/2026-11-08-bus-catalog-sync-workbench.md：按源目录对齐、代际维护、管理边界及完整目录工作台设计。

- ../releases/2026-11-08-bus-directory.md：目录密集浏览、20视图同步、停用服务隐藏及首页按接口计数的当前发行；首页无独立目录概况面板。

- ../superpowers/specs/2026-11-08-bus-table-query-design.md：服务总线目录每表同页结构化查询与权限/计划/分页交互。

- DECISIONS.md：2026-11-08用户明确当前总线查询全开放，移除自建表级黑白名单，覆盖此前维护名单/可选收窄建议。

- ../releases/2026-11-08-bus-directory.md：当前数量展示统一称表，全源1496与服务已整理15范围区分，保持查询全开放。

- ../superpowers/specs/2026-11-08-bus-query-results-layout.md：紧凑查询/结果数量，用户最终位置要求为目录页底部展开、保留上方目录。

- ../integration/provider-self-description.md：所有现有与未来provider的自描述归属、声明格式、组合及版本约定。
- ../superpowers/specs/2026-11-08-provider-description-boundary-design.md：用户已确认的公共/提供方边界。
- ../superpowers/plans/2026-11-08-provider-description-boundary.md：边界调整及验证清单。

- ../releases/2026-11-08-provider-description-local.md：本机自描述边界部署、47工具与身份策略保留验收。

- ../releases/2026-11-08-overview-speed-local.md：总览目录重复校验优化及本机耗时验收。

- ../releases/2026-11-08-bus-presence-local.md：配置存在、目录状态和连通性分层，中文显示及断开保留目录。

- ../releases/2026-11-08-query-draft-local.md：服务栏标题布局与离开返回后的表查询草稿恢复。

- ../releases/2026-11-09-mcp-identity.md：66/63同镜像更新、MCP命名、身份策略保留及验收边界。

- ../integration/服务总线数据探索指令集.md：11条单项及9条组合指令，含无索引探索、源端核实、离线缓存及差异调查。

- ../releases/2026-11-09-uncached-search.md：空索引直查、auto/source/cache语义、预算与验证。

- ../architecture/数据网关架构设计.md：2026-11-09完整总架构，合并实例命名、自描述、有界源端直查、缓存分层及双实例部署。

- ../reviews/2026-11-09-generator-exploration-failure.md：local-dev发电机任务失败诊断，当前源60点反证、网关发现缺口及客户端执行成本。

- ../integration/已验证发电机量测查询指令-2026-11-09.md：准确query/dataset引用，发电机有功及电网旋转备用，多种问法与未知类型边界。

- ../integration/Capstone发电机量测失败修复指导-2026-11-09.md：执行链修复建议及bounded-investigation提案8项补齐意见。

- ../releases/2026-11-09-measurement-samples.md：量测非空样本键与时点发现，空结果结论边界、测试和部署。

- ../integration/已验证量测查询用户指令.md：18条无技术引用指令，3厂站机组有功/无功及华东福建6种指标，12组实际60点验证。

- ../integration/Capstone指定设备查询候选交接-2026-11-09.md：指定厂站/机组唯一定位、Schema与引用、614bca120481正式66/63部署及local-dev逐调用源回执，使用原地址，无需候选转发。

- ../releases/2026-11-09-device-lookup.md：614bca120481已部署66/63，Capstone原三区入口实测、契约刷新与正式交接。

- ../integration/Capstone量测查询效率联调反馈-2026-11-09.md：按效率报告修复provider条件导航，a37正式部署及新publication修订，模型效率仍未验收。

- ../integration/电科院国调总线数据供应与提供方就绪评估-2026-11-09.md：国调真实在线入口目录、模型/量测有界探查，与内网对比及独立提供方未闭环条件。

- ../superpowers/specs/2026-11-09-national-bus-query-engine-design.md、../superpowers/plans/2026-11-09-national-bus-query-engine.md：国调可靠查询执行及真实源模型桥接；公开工具和量测语义未闭环。

- ../validation/2026-11-09-national-bus-query-engine.md：39定向及3共存测试、三年1578240点合成恢复/统计实验、66真实源4请求模型适配；整体provider未发布。
- DECISIONS.md：2026-11-09国调独立提供方、可靠取数优先、用户指令形态与实际国调值的边界。

- ../releases/2026-11-09-national-provider.md：66国调提供方3组8工具、正式MCP与工作台实操验收，原身份/注册/策略保持。
- ../integration/国调总线工作台操作说明.md：入口、4保存案例及准备/推进/读结果步骤，组织和量测边界。
- ../validation/national-provider-20261109/：脱敏部署指纹及提供方卡片截图；实际业务明细仅在66。

2026-11-09：DECISIONS.md补充国调主量测数值标记、时间轴、指标对象校验及未知单位决策；现场证据见 ../releases/2026-11-09-national-measurements.md。
2026-11-09：DECISIONS.md补充国调提供方自描述、工具参数出处、next_actions及证据绑定边界；正式验收见../releases/2026-11-09-national-agent-guidance.md。
2026-11-09：DECISIONS.md补充总览/目录provider范围、国调直查优先及未知统计口径；验收见../releases/2026-11-09-provider-scoped-workbench.md。

- ../releases/2026-11-09-unified-bus-directory.md：统一成熟目录UI、索引加速与自动回源当前发布。

- ../validation/national-business-chain-20261110/中断与续查核验.md：发布中断、25秒source_timeout及错误透传修复证据。
- ../integration/国调总线业务回归基线-20261110.md：六条已有成功执行链及后续断言。
- DECISIONS.md：新增长任务发布快照与桥接错误透传边界。

- ../releases/2026-11-10-national-query-budgets.md：当前SQL分级预算、后台执行、98项回归与234分组正式验证；DECISIONS新增一刀切上限禁止规则。

- ../releases/2026-11-10-summer-history-query-fix.md：当前66来源身份/历史明细修复发布。
- ../validation/summer-incident-20261110/协查报告.md：原研究纠错、关联span与实际数值验证；同目录仅脱敏摘要。

- [国调核心负荷/气象、业务地图与对象索引协查](../validation/core-load-weather-20261110/协查与修复.md)
- [国调业务地图修复发布](../releases/2026-11-10-national-business-map.md)
- [业务导航修复设计](../superpowers/specs/2026-11-10-national-business-navigation.md)

- [国调工具服务总线调用信息](../integration/国调工具服务总线调用信息.md)：本次/任务累计、耗时和错误口径、66验收。

- [近三年客户端业务验证数据支撑](../validation/instruction-data-support-20261110/README.md)：66真实有界核查、41小时/14气象日/18量测任务、路径与口径缺陷；对应两份更新的客户端指令集。

- ../releases/2026-11-14-v1.1.0.md：v1.1.0 源码整理、版本范围和本次验证。

- [切片视图 V2 本地集成验收](../integration/2026-12-04-slice-view-v2-acceptance.md)

- [192.168.72.66 三区试用新实例部署与内网实测记录](../releases/2026-12-05-sanqu-trial-18007.md)：66 新实例（`18007`/`18793`）标准包发布、仅国调在线策略、国调实测回执及 63 仅内网总线后续待部署记录。

- [网关设计与代码实现评审](../reviews/2026-12-12-gateway-review.md)与[离线复现脚本](../reviews/2026-12-12-probes.py)记录 a306bef 的关键风险、回归和同口径复算建议。
