# 动态能力摘要与契约分段

依据Capstone报告及已授权的网关可用性补齐主线：只改网关与provider自描述，不改客户端规划器，不写业务名称分类器。

1. TDD：discover与tools/list发布有界、提供方声明的能力摘要；绑定稳定工具id/registration_id和契约修订，过滤未发布工具。缺失语义为unknown，不从名称猜。源小时分页、分钟采样、每查询与任务预算必须区别。
2. describe_gateway_contract增加section=complete/usage/input_schema/output_schema，complete默认保持原完整行为。分段返回同一稳定身份与revision，支持expected_revision检查；完整Schema精确读取，不截断。超长摘要标截断，usage详情仍可查完整契约。
3. bus所有45工具登记声明简明目的、适用问题、前提、引用输入输出、组合约束和预算范围；保留provider-owned语义。网关只通用投影与有界序列化。
4. 聚焦回归、真实MCP复核摘要/分段/旧调用兼容，测量返回字节而非凭空宣称模型更快；部署本机后66/63，同源版本、保留实例策略/凭据/目录。更新Capstone正式指南与发行记录，不向外发消息。
