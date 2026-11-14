# 通用 MCP Provider 注册实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development to implement this plan task-by-task.

**Goal:** 独立 HTTP MCP 服务通用注册 provider，在主网关发现、验证和调用。
**Architecture:** 复用 mcp_refresh 和现有运行时，增加服务登记到 provider 的预览/应用桥接与工作台入口，保留原生代理。
**Tech Stack:** Python/MCP SDK/Starlette/JSON Schema、原生工作台 JavaScript。

## Global Constraints

- 不写目录/查询专用业务映射；独立部署保留。
- 缺失可选 outputSchema/annotations 不虚构业务语义；只放宽 native MCP。
- 稳定身份、原子发布、保留分类、显式开通、私有凭据、名称冲突拒绝、刷新失败保留原注册。
- 不提交当前共享脏工作区；不回滚其他改动；修改前写行为回归测试。

### Task 1: 原生 MCP 可选契约

**Files:** registration.schema.json、registration_contract.py、toolset_registry.py、toolset_runtime.py、toolset_import.py、mcp_adaptation.py；相关测试。
**Interfaces:** draft 接受缺失outputSchema/annotations；output_schema=None 表示上游未声明。mcp_refresh 原签名保留。
- [x] 写失败测试：无输出Schema的文本/多内容结果原样返回；上游声明Schema仍校验；非MCP缺失拒绝。
- [x] 实现仅MCP允许空输出契约及可选注解，原生缺失不推断只读；tools/list不发布虚假outputSchema。
- [x] 运行注册/导入/刷新/运行时/原生调用聚焦测试并审查。

### Task 2: 服务注册到 provider 的通用预览/应用

**Files:** 新建mcp_provider_registration.py；server.py（root整合）、mcp_services.py（如需私有已登记连接访问）；新API测试。
**Interfaces:** POST /admin/toolsets action preview_mcp_provider，参数service_id或url/authorization、provider_id、provider_name、可选classification。返回status=preview、ticket、document、preview、refresh、generation；使用现有apply_mcp_refresh确认，执行前重验上游快照。
- [x] 写失败测试：无本地环境也可注册、服务私有凭据不泄漏、分类保留、身份/重名冲突无副作用。
- [x] 复用prepare_mcp_connection/inspect_mcp/refresh_contract，稳定connection_id/provider_id；secret只持久私有引用；原代理生命周期与provider独立。
- [x] 应用后新工具集待开通，开通后主tools/list与调用可见；记录provider_type=mcp_service和source service_id。
- [x] 运行服务端集成、管理授权/范围隔离测试。

### Task 3: 工作台与指导

**Files:** assets/mcp-services.html/js、workbench.html、workbench-contracts.js；集成文档与浏览器验证。
**Interfaces:** 上述preview_mcp_provider与apply_mcp_refresh统一toolsets管理API；原服务list/register API不变。
- [x] MCP服务页增加注册为provider入口和清晰预览、确认、名称冲突/刷新失败提示；凭据永不回显。
- [x] 解释主网关工具集调用与独立原生资源/提示词入口；保留已下线provider灰底/边框及达梦功能归属。
- [x] 用真实浏览器验证预览/应用/开通/工具验证，不在正文展示原始JSON。

### Task 4: 验收发布

- [x] 对最终修改做跨文件审查；运行相关聚焦测试，按影响决定扩大验证。
- [x] 冻结wheel，候选注册目录/查询11+5，主入口调用各至少一条真实有界读取。
- [x] 同步本地/63/66，同版本；备份身份/凭据/策略，其他provider开关不变，无缓存构建。
- [x] 更新实际自描述、指导与会话状态，提供用户先看的主入口连接JSON；不自动安装Capstone全局资源。

实际发布与客户端运行边界见 ../../releases/2026-11-06-mcp-provider-registration.md。Capstone兼容源码已验证、其运行实例未部署，不能互相替代。
