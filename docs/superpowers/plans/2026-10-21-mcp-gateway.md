# MCP 数据网关 Implementation Plan

**Goal:** 实现六类语义MCP工具、统一量测访问、网关通用统计及明确的数据缺口回应，覆盖全部44组问句的数据需求。

**Architecture:** 元数据目录解析业务名称和data_ref；运行服务选择量测访问或本地已登记数据源；统一量测模块处理Dubbo验证通道；统计分段增量计算。非量测记录、快照、文档具有明确契约，未配置来源返回unavailable。Python官方MCP SDK提供stdio与Streamable HTTP。

**Tech Stack:** Python >=3.12、Pydantic、官方MCP SDK、标准库网络及统计；uv锁依赖。

## Global Constraints

- 数据侧维持管理权责；应用侧负责专题组合。通用统计可在网关执行。
- 全部总体情况数据语义在设计范围，研发网数据不具备以契约回应。
- 例码仅参考，不运行时导入data目录；缺少单位或名称明确标识。
- 统计使用源粒度，绘图采样不能改变统计输入；缺测不补零。
- 不引入微服务、数据库或任意脚本执行。

## Task 1 契约与测试

Files: src/data_gateway/contracts.py、catalog.py；tests/test_gateway.py。
- [x] 定义六工具输入与统一status/data/gaps/provenance/calculation结果。
- [x] 先写失败测试：零值、缺测、空数据、未知指标、跨日聚合、历史极值、累计限制、数据量限制。

## Task 2 访问与计算

Files: src/data_gateway/measurement.py、statistics.py、service.py、catalog.py。
- [x] 统一测量访问模块与独立协议解析；只允许注册服务和方法。
- [x] 对长窗口分段查询，逐段累积统计；限定查询总量，失败与空数据分开。
- [x] 元数据查询、原始/聚合序列、统计，以及记录/模型/文档读取；未接入按契约回应。
- [x] 配置验证入口、测试夹具和本地可加载数据源分开标识。

## Task 3 MCP与集成

Files: src/data_gateway/server.py、__main__.py、pyproject.toml；tests/test_mcp.py。
- [x] 注册六工具；stdio及Streamable HTTP启动；网络服务默认loopback。
- [x] 通过真实MCP客户端初始化、发现、调用验证契约；TCP仿真验证Dubbo分片和错误。
- [x] 内网只读验证若可达则记录；不可达不伪装成功。

## Task 4 交付与恢复

Files: README.md、config/gateway.example.json、docs/MCP数据服务语义与接口契约.md、docs/coverage/*、docs/status/*。
- [x] 生成接口schema、覆盖问句至工具/数据要求映射、运行与内网接入说明。
- [x] 完成测试、覆盖扫描同步检查、差异检查和状态更新。

在当前会话内执行。用户已授权设计和实现。

## 验证记录

- 31项unittest通过，含真实MCP stdio/HTTP客户端与本机TCP协议模拟。
- 真实研发网MCP查询与统计通过，返回partial仅因业务元数据未核准，结果保存在docs/evidence/2026-10-21-epri-mcp.json。
- 覆盖44问句及MCP/目录引用校验通过；uv build生成sdist与wheel。
- 已自行复核并补回归测试；独立reviewer因环境Unknown model错误未启动，不声称已完成独立审查。
- 业务报告、元数据核准、大窗口压测及其他域远端适配未完成，分别记录在工作清单。
