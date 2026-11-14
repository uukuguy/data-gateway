# Capstone 独立 MCP 接入核查

本核查只读 Capstone 工作区源码，未修改 Capstone、登记表或运行实例，也未读取凭据。以下是源码能力，不代表当前部署版本或网络策略已验证。

## 结论

Capstone 存在独立于 data-gateway registry 的通用受管远程 MCP 接入：`mcp_remote` 安装、受保护头绑定、MCP initialize / tools/list、版本固定和调用路径均有实现。应把 18021 目录和 18023 查询作为两个独立受管资源登记，不能作为普通 data-gateway 实例登记；后者专用客户端要求 `discover_gateway` 等平台契约。18001 现有网关继续使用其现有 registry。三者是并列连接，不意味着已有跨资源业务编排或任务授权。

## 源码支持的接入步骤

1. 确认目标部署包含当前源码的 managed-resource HTTP 路由和执行器，且 workspace 权限、网络策略允许访问对应地址。`GET /api/v1/managed-resources` 返回资源、操作契约和允许动作；如果执行器不支持该接口会返回 `resource_management_unavailable`。这一步应由 Capstone 运维以其已有认证执行，不能据源码推断部署已生效。
2. 运维配置受保护资源绑定，分别将两个资源的 Authorization 头绑定到后端私有文件。绑定按 workspace、resource_id、source_locator、kind 精确限定；文件须为执行器所属用户拥有的普通文件、权限不向组或其他用户开放，内容为完整头值，不能带换行。不要把认证值放进 install JSON、模型上下文或仓库。
3. 调用 `POST /api/v1/managed-resources/operations/install` 分别安装两个 `mcp_remote`。以下为请求体模板，两个请求独立提交；地址路径须以实际部署公告为准，revision 占位为非秘密的发布标签，安装器会以发现的 catalog revision 固定版本。安装会真实连接并发现工具；此前须由用户确认连接参数并通过所需授权。

```json
{
  "request_id": "directory-install-01",
  "resource_id": "gateway-directory",
  "request": {
    "kind": "mcp_remote",
    "source": {"locator": "http://192.168.72.66:18021/mcp", "revision": "initial"},
    "runtime": {"secret_refs": ["secret:gateway-directory"]}
  }
}
```

查询入口同结构，将 request_id、resource_id、secret_refs 换为独立标识，locator 换成 `http://192.168.72.66:18023/mcp`。模板不是已验证的在线接入收据；具体认证、端点路径及网络授权需由服务方提供。安装进度可用 `GET /api/v1/managed-resources/operations/{request_id}` 查询。
4. 在应用认可的 profile 中启用和授予资源，验证实际角色能发现并调用各自工具，确认版本和来源回执；先目录查询准确编码，再调用源查询工具。安装成功不自动证明任务角色已获授权，也不证明业务数据或单位可用。

## 边界和缺口

- 独立 MCP 的传输、安装和受保护认证在源码中已有；部署是否包含该版本、资源管理权限、网络放行和资源绑定均未实测。
- 当前 data-gateway registry 的实例切换和会话绑定机制只适用于网关契约，不能直接用于这两个独立资源。若产品要求把它们作为一个聚合网关在原有选择器中统一发现、绑定和展示，需要 Capstone 客户端或服务端增加明确聚合契约；现有受管资源接入不自动提供该体验。
- 本核查未验证业务任务能同时使用两个受管资源，也未编写或提交任何 Capstone 配置。模板先交用户审阅，不自动登记。

源码依据：`packages/capstone-agent/src/capstone_agent/managed_resource_http.py`、`managed_resource_contract.py`、`managed_resource_installation.py`、`managed_resource_secrets.py`、`managed_resource_mcp.py`、`data_gateway_mcp.py`；运行约束见 Capstone `docs/RUNBOOK.md`。
