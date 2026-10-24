# Current State

## Project Snapshot

- Project: 电网智能体数据网关。
- Current branch: main。
- Theme-level focus: 通用数据能力经 MCP 接入内网智能体应用。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: P04（优先量测服务完整发现及独立事实扫描；正式capstone验收仍待完成）；P02 complete，P01源CSV目录已接入，单位/生产数据库待补，P03归capstone外部负责；P05双架构容器交付complete

## Current Architecture

- 数据库核心：单一 DatabaseBackend + DamengDriver/SQLiteDriver，元数据来源独立配置；共用目录、记录、时序和统计，数据库当前配置41项适用MCP工具（含对象、区域、量测、资源、气象、配网事件、输电计划及断面定义），EPRI服务总线当前配置15项工具。SQLite采用同版metadata.sqlite/data.sqlite，构建与在线读取目录分离；CSV保留兼容。

- 业务映射：resource_services/resource_scope提供11类电源与区域清单；source_semantics核准指标单位和方向；transfer_plans提供市场路径成员；database/coverage按来源计算窗口覆盖；observations支持停电重叠。region_inventory提供10类区域设备，RegionMembers支持省/地级源引用；database/availability提供实际年度记录首末；储能单元/线路端点计入六个量测映射族。完成及缺口以docs/业务服务完成情况与缺口.md为准。

- 本地capstone服务：离线包部署的data-gateway-capstone项目，宿主18000、capstone_default网络别名capstone-data-gateway:8000；源CSV只读挂载，连接凭据位于被忽略runtime/capstone，状态位于独立命名卷。

- 容器：同一非root镜像支持gateway/scan/check/client/workbench角色；Linux amd64/arm64各自镜像归档组成离线包，Compose共享外置配置和状态卷。源数据与密钥不进入镜像；工作台为可选本机入口，正式应用仍由capstone负责。

- 数据侧：按自身权责、数据域和既有服务维护数据及权威口径。
- 网关：语义数据服务与通用统计，底层统一量测历史访问；完整覆盖两份总体情况的数据需求，缺数据按契约返回。
- 应用侧：capstone项目负责正式专题需求、跨源组合、智能体编排和业务报告；本仓库只提供测试驱动。
- 迎峰度夏是应用侧验证场景；专题规则和工具不进入网关。
- 实现语言：用户指定缺省 Python，后续考虑 Java。
- 模块化Python实现：源CSV元数据目录与配置语义目录 → 十二项MCP工具 → 统一量测访问/本地来源；统计分段计算，不沿用展示抽样。
- MCP支持stdio和Streamable HTTP；统计统一queries列表，分组同时输出多统计量及summary，时序只提供原始序列。
- 原始取数直接访问源服务，不缓存量测；元数据采用可刷新快照。统计缓存默认SQLite持久化、默认保留1年，按数据映射/口径/版本与自然月区分，保存原始采样及已读区间，跨统计参数和重叠窗口复用，有界LRU、可配置保留期、刷新/绕过及并发合并；真实研发网量测链路已有历史证据。未知含义及单位保留partial，非量测远端未接入。
- 容器和一次设备接口共用量测适配；CSV字典批量导入以template_ref继承语义路由，metadata_source保留核准出处。
- 覆盖扫描可指定部署配置，区分目录映射与真实业务验证；不因导入字典自动提升环境状态。
- 验证客户端：问题与任务预设驱动真实模型，通过标准MCP自主发现、取数、引用计算并生成HTML/Markdown；生产专题链路仍属capstone。
- 原生源访问记录本次适配器尝试/成功/失败次数；目录快照、仅缓存、成功空记录与源请求失败分开呈现，不作为全局连通判断。
- 服务原生层：读取扫描登记的量测提供者类型化方法、DTO与约束；准确源编码可调用原始量测及源预计算特征，无需CSV或语义引用绑定。秒级与特征字段原样保留，不缓存/重采样。
- 独立扫描：scripts/scan_data_services.py按配置从真实提供者原子发布服务发现目录、刷新元数据；运行网关自动加载，初始未扫描为0服务。--check-only保留只检查。分别采集直接提供者、实际stdio/HTTP MCP与配置元数据快照，对齐方法、DTO、调用契约和目录哈希；可选样本与目录/能力事实分开记录。
- 工作台支持本机网页、CLI、要求覆盖及草稿导出；人工经标准MCP发现/按schema调用，查看数据质量、导出请求、下载证据并记录验收。模型运行支持进度、取消、历史恢复与重复启动隔离。
- 交付检查覆盖引用、格式、章节与结构化字数，不等于完整业务事实审稿。
- 四层链路：业务问句 → 应用组合逻辑 → 网关数据语义 → 数据侧服务。研发网数据不全独立记录。

## Open Problems

- 研发网连通依赖运行环境；历史真实样本与缓存复用已有MCP证据，当前源访问以实际请求核对。
- 已收到 data/epri_data 的量测接口、调用代码和历史结果；正式总线 SDK 依赖不完整。
- 数据侧长期维护团队、内网部署与客户端支持情况尚不明确。
- 源CSV已确认北京电网及电网发电有功等名称，工作台保留源字段，不将业务分类强加在网关。单位、数据源机构及生产元数据DB连接仍待补齐；历史样本不能证明2026年窗口可用。

## Key Files

- docs/本地capstone网关部署.md：已运行网关的接入地址与运维入口。

- Dockerfile、.dockerignore：多架构镜像及受限构建上下文。
- deploy/compose.yaml、deploy/config/、deploy/README.md：部署角色、外置配置和操作说明。
- scripts/build_container_package.py、deploy/install.sh：双架构归档及离线包导入。
- scripts/validate_containers.py、validate_offline_package.py：运行与实际交付包验证。
- src/data_gateway/container_cli.py：镜像多角色启动入口。

- Makefile：默认HTTP及独立stdio数据服务扫描入口，可覆盖扫描配置。

- src/data_gateway/service_manifest.py：扫描目录的源身份校验、原子发布和请求时读取。
- scripts/validate_service_discovery_sync.py：独立HTTP进程0服务到自动同步的真实源重放。
- src/data_gateway/measurement_api.py：完整原生能力发现与有界源查询。
- scripts/scan_data_services.py、src/data_gateway/service_scan.py：独立事实扫描入口与差异计算。
- config/scans/epri.json、epri-http.json：stdio及实际HTTP扫描配置。
- docs/数据服务扫描与MCP发现.md：扫描操作与应用侧完整发现/调用契约。
- docs/superpowers/plans/2026-10-23-measurement-discovery.md：本切片设计与验收范围。

- docs/数据网关总体设计与推进思路.md：总体方案和职责边界。
- docs/迎峰度夏总体运行分析最小贯通方案.md：应用场景及联合验收。
- docs/数据服务接入清单.md：现有服务资料收集模板。
- docs/WORKLIST.md：唯一工作包清单。
- docs/MCP数据服务语义与接口契约.md：当前完整范围和接口契约设计依据。
- config/coverage/summer.json：覆盖评估唯一维护源。
- scripts/scan_coverage.py：离线扫描及Markdown/JSON生成。
- docs/coverage/README.md：更新流程及评价边界。
- docs/迎峰度夏业务问句与数据接口覆盖分析.md：需求覆盖和当前接口设计讨论依据。
- docs/status/INDEX.md：状态文件索引。
- docs/status/DECISIONS.md：已确认边界及待定选型。
- docs/status/JOURNAL.md：事件记录。
- docs/status/RESUME-NEXT-SESSION.md：用户确认的会话交接。
- docs/2026年迎峰度夏电力保供总结报告.pdf：第一部分参考。
- docs/2024年迎峰度夏期间电网运行总结.pdf：第一部分参考。
- data/epri_data/：本地忽略目录，含服务文档、诊断客户端、JAR 和同事联调记录。
- pyproject.toml、uv.lock：Python3.12+、MCP1.x与Pydantic，锁定可安装依赖。
- src/data_gateway/：契约、目录、统一量测适配、统计、语义服务与MCP入口。
- config/gateway.example.json、gateway.epri.json：语义模板及研发网配置。
- examples/synthetic/：明确标识的合成数据与配置。
- src/data_gateway/client.py、agent_runner.py、agent_documents.py、task_requirements.py、task_ui.py：自主验证客户端及工作台。
- docs/任务要求入口与自主验证客户端设计.md：任务要求与模型循环设计。
- docs/validation/自主客户端验收.md：实际模型运行、边界与验证记录。
- README.md：启动、接入、工具和验证说明。
- scripts/start_workbench.sh、docs/MCP工作台人工验收.md：真实源人工工作台启动与用户操作。
- src/data_gateway/workbench.py：标准MCP人工发现、参数验证和调用证据。
- docs/validation/online-workbench-2026-10-22/report.md：真实源/模型/人工验证证据。
- src/data_gateway/cache.py与monthly_cache.py：SQLite持久化、有界LRU、按月区间补取、可配置保留期及并发补取协调。
- docs/全国用电分析数据能力实现方案.md：统计请求与缓存设计。
- docs/网关联调与capstone接入.md：测试驱动和本机HTTP接入。
- examples/validation/：合成、全国需求缺口及真实样本请求场景。
- docs/api/mcp-tools.json：实际工具schema。
- docs/evidence/2026-10-21-epri-mcp.json：真实MCP联调结果。
- tests/：统计边界、源协议、MCP stdio/HTTP、字典导入和覆盖扫描测试（纳入Git）。
- src/data_gateway/metadata.py：CSV字典导出、批次验证和原子导入。
- docs/元数据接入与设备量测.md：数据侧填写、网关导入、部署扫描及设备路径说明。
- config/metadata/：数据侧字典表头及待填写的当前目录。
- docs/evidence/2026-10-21-epri-device-mcp.json：设备服务的真实空数据响应。
- docs/evidence/2026-10-21-service-inventory.json：服务目录与提供者登记快照。
- CLAUDE.md、MEMORY.md：当前仓库不存在，不假定自动加载。

## Resume Instructions

1. 先读 INDEX，再读本文件、RESUME 和 JOURNAL 最近记录。
2. 读 WORKLIST 的活动包，按需读设计和数据服务清单。
3. 检查 git status --short 与 git log --oneline -5。
4. 保留用户已有修改，不把未确认建议当作决策。

### 达梦客户端运行环境

Linux 镜像通过锁定的 dameng extra 提供 dmPython/DPI，macOS 开发环境通过官方 JDBC 与 JayDeBeApi 调试。`make dameng-check` 使用受保护配置直连数据库，并对 JDBC 目标设置精确 SOCKS 绕过。安装说明：docs/达梦数据库客户端.md。数据库表的 MCP 发布仍需单独适配。

- src/data_gateway/regions.py：版本化国调区域与组合认知，MCP直接发现/解析，不依赖运行时猜测。

语义探索与验证工作台：见[说明](../MCP工作台与自主探索.md)。共享DatabaseBackend；持久化覆盖证据与只读业务库分离。

工作台参数获取由assets/workbench-parameters.js负责：真实对象/指标/区域/表字段/来源选择、上海时区日期、依赖失效清理；原生动态DTO保留高级模式。

部署默认Streamable HTTP并监听网络接口；scripts/serve_network.py监督网关与HTTP工作台。stdio仅显式研发；对外PUBLIC_URL与内部MCP URL分开，令牌只在服务端和受限连接文件中。

MCP发布统一由tool_profiles.py决定，能力说明与实际清单一致；总线原生入口、数据库映射/记录、元数据-only、预登记数据目录各有配置条件。数据行覆盖/源端连通性仍由查询核验。
