# 通用独立 MCP 服务注册为 provider

用户已确认：独立目录、结构化查询是网关必备工具集；推广为任意 HTTP MCP 服务注册 provider，独立部署与主入口工具暴露分开。现有原生服务透传保留。

注册从工作台 MCP 服务页发起，选择已登记服务或填写完整地址/认证；填写稳定 provider 标识和名称。服务端读取真实工具与可选 data-gateway://toolsets 分类，预览工具增删/变化/冲突/待补信息。无上游分类采用网关现有分类；新源默认一个工具集，可由网关提供分类。上游完整合法分类才允许更新。确认预览后原子发布，新增工具集默认待开通，由现有 provider/工具集开通入口控制。不要让独立服务代理开关暗中改变已导入 provider 的发布；管理界面明确两个生命周期。

复用 toolset_import/mcp_refresh/ToolsetManagement/现有 MCP 执行，不实现第二套业务调用。provider 类型在元数据显式标记 mcp_service，service_id（已有登记来源）用于追溯。输入、输出、行为注解来自上游；outputSchema 与 annotations 均为 MCP 可选字段，缺失时按未声明保留，不能伪造业务 Schema 或声称只读。仅 mcp execution 支持空输出 Schema，其他执行类型的严格契约不放宽。原生 CallToolResult content/structuredContent/isError 保留，存在输出 Schema 时继续校验。契约变化拒绝执行直到刷新确认。

凭据仅服务器私有 secret store；不返回上游认证、不继承客户端或管理令牌、不把网关代理地址回注册造成递归。工具公开名冲突明确报错，不静默覆盖。没有本地数据库/data_environment 的实例也可以导入独立服务工具。toolsets/catalog/provider授权沿用既有机制，mcp_services grants 仅针对原生透传，不授予provider工具。

客户端只需主网关会话，tools/list 返回已开通工具，discover_gateway 返回提供方与工具集，describe_gateway_contract 提供上游工具参数与组合约定。原生资源/提示词仍可由独立入口访问，不声称自动合并到provider。工具注册不证明数据质量/在线性。对目录/查询11+5工具，在三环境分别预览、注册、开通并通过主入口真实有界读验收；保留其他provider策略与凭据、无缓存重建。
