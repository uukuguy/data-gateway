# 按 provider 授权的 MCP 连接

同一个网关实例可以同时运行数据库和服务总线。为 Capstone 提供总线专用连接时，使用独立读取令牌；无需新增网关实例，也无需关闭数据库 provider。

## 网关配置

由网关维护者在部署机器上创建私有 JSON 文件，例如 `/run/secrets/gateway-access.json`：

```json
{
  "替换为新生成的总线专用随机令牌": {
    "providers": ["epri-service-bus"]
  }
}
```

设置 `DATA_GATEWAY_ACCESS_FILE=/run/secrets/gateway-access.json`，重启网关使配置生效。容器部署需将文件只读挂载到该路径；文件权限设为 600，不提交仓库。无效配置会阻止启动，不会降级成无限制访问。

- `DATA_GATEWAY_TOKEN`：保留原来的整实例读取权限。
- `DATA_GATEWAY_MANAGEMENT_TOKEN`：保持独立管理权限，工作台继续使用现有配置。
- 文件中的令牌：只允许访问列出的 provider；不得与前两种令牌相同。
- 未知 provider ID 不授予任何业务工具权限。禁止使用通配符或空列表。
- 一个令牌可以列出多个 provider。授权不绕过工具集开关、工具开关、可用性与参数检查。

授权当前以 provider 为单位。该 provider 将来新增并开通的工具也在授权范围内；不支持按单工具或数据库行列授权。stdio 为本地进程调用，不使用 HTTP 令牌授权。

## 给 Capstone 的连接

仍使用标准 MCP 连接格式；只更换 Authorization，不添加虚构的客户端过滤字段：

```json
{
  "name": "电科院内网服务总线",
  "transport": "streamable-http",
  "url": "http://192.168.72.66:18001/mcp",
  "headers": {
    "Authorization": "Bearer 替换为总线专用随机令牌"
  }
}
```

`tools/list` 只返回平台工具及获授权 provider 的已发布工具。`discover_gateway`、操作绑定、契约与资源读取使用同一授权视图；知道其他工具名也不能绕过 `tools/call` 检查。管理接口不接受专用读取令牌。

选择规则只在当前获授权的提供方内适用。总线在实例中仍是扩展提供方；当连接没有数据库授权时，不要求智能体先调用不可见的主提供方。请求之间不共享授权范围，不改变实例的全局开关。

## 当前交付状态

此能力已在本地实现，使用合成 SQLite 数据及模拟总线验证。内网尚未恢复，未部署到 63/66，也未修改现有私有连接文件。恢复内网后，在原实例配置新令牌、验证实际发现和调用，再生成给用户审阅的 Capstone 连接文件。
