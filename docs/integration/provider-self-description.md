# Provider 自描述边界

所有现有与新增 provider 均遵守本约定。

网关公共自描述只定义连接、身份、鉴权可见性、发现、契约读取、版本和名字空间。不得包含某个 provider 的业务概念、状态机、预算、固定工具名或默认主扩展关系。

Provider 在注册契约 metadata.self_description 声明 version（provider-description/1）、purpose 与 runtime_rules。业务探索、数据范围、执行流程、引用、错误恢复及限制归 provider。工具的精确输入输出仍归工具契约。selection 和主扩展关系必须显式声明；未声明保持未知，不能按工具名称或 provider ID 推断。

客户端先读取网关公共规则，再读取当前授权且已发布 provider 的说明。discover_gateway 的 providers 和渐进目录均返回这些声明。没有发布工具的 provider 不进入结果。公共规则不覆盖 provider 业务规则，provider 规则不扩散到其他 provider。

Provider 说明随契约版本变化；客户端按版本失效缓存。注册文件中的说明随交付携带，不能依赖网关导入特定 provider 的模块。自描述不得包含凭据、生产记录或实际连通性保证。

当前 bus 与数据库的说明源分别位于各 provider 的 self_description.json，默认注册文件携带相同内容。修改时必须同步，测试核对一致性。导入旧契约没有此字段时保持缺失，不补造业务语义。
