# 语义探索与数据能力补齐实施清单

用户授权本会话直接实施，沿用单后端双驱动；不修改部署。

- [x] tests/test_semantic_exploration.py先验证精确中文元数据绑定、关系证据、未知/歧义解释。
- [x] src/data_gateway/semantic_catalog.py实现search/describe，复用OBJECTS与配置映射；仅读取描述所需字段。
- [x] tests/test_exploration_query.py验证生成式查询、参数绑定、连接/聚合/限制/指纹和样本剖析。
- [x] src/data_gateway/database/exploration.py实现prepare/query/profile/check_relation，不暴露物理文件或任意SQL。
- [x] src/data_gateway/service.py及server.py接入，更新capabilities和服务指引：业务工具与自主探索同等可用，不再限定探索仅用于技术排障。
- [x] 补已知关系反向查询和批量覆盖服务，逐项结果保留来源和失败。
- [x] 单元回归、真实SQLite MCP验证、schema与状态/缺口文档更新。其余大型持久化索引/多频率重采样单独标明状态，不宣称全部完成。

额外完成：多指标时间桶对齐与可检索持久化覆盖证据。自动全库索引调度仍未实现，按需索引有明确边界。工作台按用户追加要求重做，设计见../specs/2026-10-25-workbench.md。
