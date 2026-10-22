# docs/status INDEX

状态：🟢 active 为当前依据；🟡 decision-history 为决策历史；🔴 superseded 为已替代资料；⚫ scratch 为临时资料。

## Active

| File | Status | Purpose |
|---|---|---|
| CURRENT-STATE.md | 🟢 active | 结构快照与恢复入口 |
| JOURNAL.md | 🟢 active | 只追加的事件记录 |
| RESUME-NEXT-SESSION.md | 🟢 active | 用户确认的最终会话交接 |
| INDEX.md | 🟢 active | 文件索引 |
| DECISIONS.md | 🟢 active | 当前边界、选型与实现决策 |

## External anchors

- ../WORKLIST.md：唯一工作包清单。
- ../数据网关总体设计与推进思路.md：总体设计。
- ../迎峰度夏总体运行分析最小贯通方案.md：应用验收场景。
- ../数据服务接入清单.md：数据服务契约收集。

- ../迎峰度夏业务问句与数据接口覆盖分析.md：44组问句、覆盖缺口与统一访问模块设计。

- ../coverage/README.md：扫描更新流程、职责与评价轴。
- ../coverage/迎峰度夏覆盖扫描.md：当前自动生成四层矩阵。
- ../superpowers/plans/2026-10-21-coverage-tracker.md：覆盖扫描实现计划。

- ../MCP数据服务语义与接口契约.md：完整范围、已实现十工具与缺数据返回契约。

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
