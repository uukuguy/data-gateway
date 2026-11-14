# National Agent Guidance Implementation Plan

**Goal:** 智能体从实际发现、自描述、工具schema和next_actions获得准确国调业务操作指导。

**Architecture:** 保持14工具；提供方声明集中维护；量测发现扩展为限定范围的已有证据绑定发现。执行/覆盖、后台追踪在provider内部修复，不改公共平台流程。

- [x] 先写失败测试：发现到下一步、绑定证据、空结果、诊断继承及契约传播。
- [x] 增加provider self_description.json及guidance.py，统一生成契约的描述/schema；参数标注值来源。
- [x] 实现有界源内成功证据绑定查询，扩展discover_national_measurements并生成完整prepare参数；多候选/缺证据明确停止。
- [x] 状态/读取补数据状态、预期点数及gaps；禁止已知来源标签作为业务数据源。
- [x] 后台复制诊断上下文，source span/evidence记录job及shard；异步计数不混入启动请求。
- [x] 定向测试、构建、契约一致性；66备份挂载组件后更新并保持注册、策略和原job。
- [x] 正式MCP验证self_description、schema、公开next_actions及北京原时段60点，保留原0点job；工作台观察，记录证据与边界。
