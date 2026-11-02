# 给 Capstone：全网关 MCP 自发现与错误恢复

网关已将接入语义放入 MCP 服务，不要求智能体预读外部交接文档。原分层电网数据契约仍适用；绘图、求解与结果展示由 Capstone 自行实现。

## 发现和组合

1. 读取 initialize instructions 和 tools/list，获得本连接实际工具与输入输出 schema。
2. 调用 discover_gateway，获得发布能力、语义概念和 schema 查询入口。
3. 按当前任务调用 describe_gateway_contract：tool_name 查看参数、输出边界和输入来源；concept 查看身份、时间、质量、区域、量测等组合条件；schema_ref 查看版本化机器 schema。
4. 自主选择和组合工具。provenance.agent_guidance.next_actions 是有界的可选建议，不是强制流程或完整候选集。

同一内容也通过 gateway://guide、gateway://contracts/{tool_name}、gateway://schemas/{schema_ref} 提供；只支持工具调用的客户端可使用两个发现工具。当前SQLite配置发布54工具；不同后端只描述其实际发布能力。contract_revision 是接口/语义修订，不是源数据或模型版本。

## 客户端必须保留错误内容

工具执行失败返回 MCP isError=true，仍带 structuredContent 的 Result。客户端应把结构化错误交给智能体，不能只转换成“调用失败”后丢弃详情。

- gaps[].reason：错误码；message：具体原因；scope：适用上下文。
- provenance.request_id：关联网关日志，供排查。
- provenance.agent_guidance.recovery：按错误码给出 retry_policy 与 instruction。
- recovery_actions：可直接调用的契约查询，帮助重新理解参数及质量边界。

retry_policy 区分 after_correction、rediscover、alternative_or_prerequisite、operator_required 和 unknown。不得把所有错误自动重试；不得在引用失效时强行拼接新旧模型。参数纠正应依据具体错误消息和发现结果，不从错误文字猜测对象身份。错误响应不附带成功数据分页动作。

MCP协议或输入schema校验错误仍可能仅含isError文本；客户端需保留该文本并参考tools/list纠正。部分结果partial、不具备能力unavailable与执行失败error保持区分，不能统一改成空数据或零。

## 验证与边界

开发及固定本地联调进行真实HTTP验收：全量工具契约/schema、对象身份错误恢复、源表与结构化查询对照、同版区域分页、模型schema发现。客户端只读地址和认证，不读取仓库契约。

这些测试验证可发现性与确定性组合调用，不证明任意模型的自主推理质量。源事务一致快照仍为后置高级功能；未据此宣称真实达梦在线或潮流工况完整。

证据：docs/validation/agent-discovery-2026-10-27/。运行时契约是智能体接入依据，本文仅供团队了解实现边界。
