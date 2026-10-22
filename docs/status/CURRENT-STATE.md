# Current State

## Project Snapshot

- Project: 电网智能体数据网关。
- Current branch: main。
- Theme-level focus: 通用数据能力经 MCP 接入内网智能体应用。
- Project route: managed
- Canonical worklist: docs/WORKLIST.md
- Active work package: P04（本地验证已完成，真实样本已复测，业务映射及capstone验收仍待完成）；P02 complete，P01源CSV目录已接入，单位/生产数据库待补，P03归capstone外部负责

## Current Architecture

- 数据侧：按自身权责、数据域和既有服务维护数据及权威口径。
- 网关：语义数据服务与通用统计，底层统一量测历史访问；完整覆盖两份总体情况的数据需求，缺数据按契约返回。
- 应用侧：capstone项目负责正式专题需求、跨源组合、智能体编排和业务报告；本仓库只提供测试驱动。
- 迎峰度夏是应用侧验证场景；专题规则和工具不进入网关。
- 实现语言：用户指定缺省 Python，后续考虑 Java。
- 模块化Python实现：源CSV元数据目录与配置语义目录 → 十项MCP工具 → 统一量测访问/本地来源；统计分段计算，不沿用展示抽样。
- MCP支持stdio和Streamable HTTP；统计统一queries列表，分组同时输出多统计量及summary，时序只提供原始序列。
- 原始取数直接访问源服务，不缓存量测；元数据采用可刷新快照。统计缓存默认SQLite持久化、默认保留1年，按数据映射/口径/版本与自然月区分，保存原始采样及已读区间，跨统计参数和重叠窗口复用，有界LRU、可配置保留期、刷新/绕过及并发合并；真实研发网量测链路已有历史证据。未知含义及单位保留partial，非量测远端未接入。
- 容器和一次设备接口共用量测适配；CSV字典批量导入以template_ref继承语义路由，metadata_source保留核准出处。
- 覆盖扫描可指定部署配置，区分目录映射与真实业务验证；不因导入字典自动提升环境状态。
- 验证客户端：问题与任务预设驱动真实模型，通过标准MCP自主发现、取数、引用计算并生成HTML/Markdown；生产专题链路仍属capstone。
- 原生源访问记录本次适配器尝试/成功/失败次数；目录快照、仅缓存、成功空记录与源请求失败分开呈现，不作为全局连通判断。
- 工作台支持本机网页、CLI、要求覆盖及草稿导出；人工经标准MCP发现/按schema调用，查看数据质量、导出请求、下载证据并记录验收。模型运行支持进度、取消、历史恢复与重复启动隔离。
- 交付检查覆盖引用、格式、章节与结构化字数，不等于完整业务事实审稿。
- 四层链路：业务问句 → 应用组合逻辑 → 网关数据语义 → 数据侧服务。研发网数据不全独立记录。

## Open Problems

- 研发网连通依赖运行环境；历史真实样本与缓存复用已有MCP证据，当前源访问以实际请求核对。
- 已收到 data/epri_data 的量测接口、调用代码和历史结果；正式总线 SDK 依赖不完整。
- 数据侧长期维护团队、内网部署与客户端支持情况尚不明确。
- 源CSV已确认北京电网及电网发电有功等名称，工作台保留源字段，不将业务分类强加在网关。单位、数据源机构及生产元数据DB连接仍待补齐；历史样本不能证明2026年窗口可用。

## Key Files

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
