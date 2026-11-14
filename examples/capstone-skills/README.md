# Capstone调查指导材料

这些文件是本仓库的接入与编排示范，不表示已经安装到Capstone。

最小交接顺序：

1. [接入与执行约定](../../docs/integration/Capstone数据网关接入与执行约定.md)：适配器开发者与执行者必读。
2. [迎峰度夏任务指导](../../docs/integration/Capstone迎峰度夏分析任务指导.md)：执行对应任务时按需读取，不固定生产年份或ID。
3. [调查编排skill](epri-investigation-orchestrator/SKILL.md)：可选资源。交付时一并提供关联文档并适配资源路径，不自动安装。
4. [渐进发现协议](../../docs/integration/Capstone渐进契约发现协议-v1.md)与[独立参考客户端](../../scripts/progressive_mcp_client.py)：开发适配器时读取。参考客户端使用mcp、pydantic、jsonschema、referencing，不依赖网关服务端包；移植需保留版本、授权视图及精确Schema校验。
5. [流程验收记录](../../docs/validation/Capstone迎峰度夏流程验收.md)：了解已验证路径与未验收部分，不把合成流程当真实业务或模型自主编排。

细节指引、两份架构和BI研究稿供解释与开发排障，不要求每个任务全部加载。其它旧场景示范需按当前契约复核后再使用。
