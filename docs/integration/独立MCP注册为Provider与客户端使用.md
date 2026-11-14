# 独立 MCP 注册为 provider：管理操作与连接说明

独立部署和统一调用是两件事。目录、结构化查询等服务继续独立运行；注册为 provider 并开通后，工具通过主网关发布，客户端只需连接主网关。原生服务地址仍保留，用于直接连接以及资源、提示词等原生能力。

## 操作流程

1. 打开工作台「MCP服务」。已登记服务可点击「注册为 provider / 更新预览」；也可直接填写完整上游 MCP 地址和认证信息。
2. 确定稳定的 provider ID 和显示名称。已有注册会自动回填身份；同一来源刷新保留其身份，不能通过刷新偷换为另一提供方。
3. 点击「读取并预览」。页面展示原生工具名、网关调用标识、增删变化、待分类和分类校验信息。此步读取服务能力与契约，不执行工具的业务查询。
4. 核对后确认发布。新增业务和补充工具集默认待开通；提供方的全局工具随已开通能力提供。在能力总览或工具集管理开通所需工具集，外部客户端才可调用。
5. 在「工具验证」验证已注册工具。后续通过提供方的「从上游预览刷新」，或服务页的更新预览检查变化。工具删除须明确确认；读取失败、过期预览或契约冲突不会替换当前注册。

服务页的「停用」控制原生服务代理入口。provider 的下线、工具集的开通分别控制主网关发布；它们各自保留状态，不隐式互相切换。上游进程真正停止时，两条访问路径都可能失败。

## provider ID 就是名字空间

例如 provider `epri-catalog` 和 `epri-query` 都能提供原生工具 `describe_service`。主网关的完整调用标识分别是：

- `epri-catalog__describe_service`
- `epri-query__describe_service`

不再引入另一套前缀配置。工作台在 provider 下展示原生名称，完整调用标识作为技术说明。调用转发到上游时使用原生名称，上游实现无需为网关重命名工具。工具集身份也限定在相应 provider 下。

工具名必须符合网关的名称和长度约束；过长、非法或冲突名称在预览/发布时拒绝，不随机改名或覆盖已有工具。稳定 provider ID 不应在开发迭代中随意更换。

## 分类与刷新

上游可以提供 `data-gateway://toolsets` 分类资源。它必须完整分配工具，分类层级使用 `business`、`provider_global` 或 `provider_fallback`；`global` 不是合法层级。

没有上游分类的新来源默认形成一个工具集。后续上游没有提供分类或返回空工具集列表时，保留网关已有分类；新工具进入待分类。网关可以通过管理 API 的 `classification` 参数提交完整本地分类；已有来源的有效本地分类可重新分配工具。上游提供完整有效分类时，可以在预览中采用；非法分类会显示拒绝原因并保留现有分类。

预览绑定上游工具快照与网关注册版本。确认前工具或网关注册变化，必须重新预览，不能跳过版本检查。新增工具集不因刷新而自动开通，既有开关继续保留。

## 可选契约与原生结果

标准 MCP 的 `outputSchema` 和行为注解是可选字段。缺少输出 Schema 的工具仍可注册、开通和调用；网关明确表示未声明输出结构，不伪造业务 Schema，也不把未知行为认作只读。存在输出 Schema 时继续验证结构化输出；上游输入、输出 Schema 或行为注解变化时，需要重新刷新确认。

调用结果保留原生内容块、`structuredContent` 和 `isError`。因此原生 MCP 工具的返回不保证采用网关其他 provider 的 `status/data/gaps/provenance` 格式；客户端应先读取实际契约。非 MCP 本地、HTTP 等既有工具仍遵守原有严格注册要求。

认证只保存在服务器私有凭据中，契约和页面不回显。当前已有来源的凭据修改会明确拒绝，不会因预览而悄悄更换正在运行的连接。客户端使用网关读取凭据，无需获得上游令牌。provider 范围授权与原生服务范围授权各自生效，不相互提升。

客户端业务使用见[Capstone目录与结构化查询工具集使用指引](Capstone目录与结构化查询工具集使用指引.md)。下述内容补充连接和标识细节。

## 客户端连接与标识

1. 使用现有主网关连接调用 `discover_gateway`，从已发布的 providers、toolsets 和 tools 中选择能力，不写死部署状态。
2. 用 `describe_gateway_contract(tool_name=完整调用标识)` 读取输入、输出与来源。MCP 工具的 `_meta` 同时给出 `data-gateway/provider-id` 和 `data-gateway/native-tool`，可据此明确名字空间与原名。
3. 在主会话调用所选工具，无需为这些 provider 工具另建 MCP 会话。目录查询用于定位对象、表及字段，结构化查询用于契约支持的有界查询，总线工具用于其支持的业务数据操作。
4. 上游服务说明或结果中的关联工具名属于同一 provider；将工具名解析到该 provider 的名字空间。业务参数里的对象标识、查询引用和数据内容保持原样，不做字符串替换。
5. 跨 provider 的标识兼容性以来源和契约验证，不能把同名对象或同一底层数据当成独立证据。研究任务规划、数据切片、结果组合与长程推理由 Capstone 自行组织。
6. 需要原生资源或提示词时，再从 `discover_gateway.data.mcp_services` 获取原生服务访问地址并另建会话。这个原生目录不等于主工具目录；导入的工具已在主网关工具数量中计算。

网关注册不证明数据在线、覆盖完整或质量合格；实际状态依据每次调用。达梦 provider 的高级自主探索、预处理缓存仍只属于该 provider，不因目录工具被导入而扩展给其他 provider。

## 管理 API

工作台使用 `POST /api/toolsets/manage` 的服务端管理桥接；直接管理入口为 `POST /admin/toolsets`，需独立管理凭据。

预览：

```json
{
  "action": "preview_mcp_provider",
  "service_id": "epri-catalog",
  "provider_id": "epri-catalog",
  "provider_name": "电科院目录 MCP"
}
```

若没有登记原生服务，使用 `url` 和可选 `authorization` 替代 `service_id`。普通独立 MCP 注册不要求本地数据库或 `data_environment`。确认使用返回的 `ticket`、`generation` 调用 `apply_mcp_refresh`；需要删除工具时显式提供 `allow_removals: true`。后续刷新可继续使用 `refresh_mcp` 和其 `connection_id`。

协议依据：[MCP 工具定义与可选字段](https://modelcontextprotocol.io/specification/2025-11-25/server/tools)、[MCP Schema](https://modelcontextprotocol.io/specification/2025-11-25/schema)。
