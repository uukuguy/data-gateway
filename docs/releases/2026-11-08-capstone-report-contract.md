# Capstone指导与报告流程验收发布

2026-11-08。本机联调已部署 `20261108-capstone-report-final`，源码SHA256 `5f2d4843799ca1da36d20e6eb4cc63dc0f22ee24cc5bf02363081f18dc9d96f8`。仍为18001/18787，46公开工具（5平台、41bus）；bus九组48登记、测试7关闭。实例身份、凭据、配置与策略保留；源环境historical_copy保留。63/66未同步本轮。

本轮交付：[接入约定](../integration/Capstone数据网关接入与执行约定.md)、[迎峰度夏任务指导](../integration/Capstone迎峰度夏分析任务指导.md)、[可选示范skill](../../examples/capstone-skills/epri-investigation-orchestrator/SKILL.md)、自包含编码的[参考客户端](../../scripts/progressive_mcp_client.py)及[流程验收记录](../validation/Capstone迎峰度夏流程验收.md)。未安装或修改Capstone工作区。

整季流程发现UTC日桶无法直接表述当地自然日，故新增AggregateOptions.bucket_origin，直接及检查点聚合共用固定秒宽锚点；默认UTC兼容旧调用，不自动处理日历/DST。精确Schema、工具说明及两份集成指引已同步。

验证：

- provider108项、网关聚焦145项、夹具2项通过；生成契约检查一致；示范skill验证通过。
- 源码和安装包各105次真实MCP调用，两个会话、零tools/list；92天132480点，14查询引用与92日片预算、会话/进程重建后恢复、跨片持续时间/积分、records转换及失败不重取均验证。
- 全部业务输入为隔离合成；IP网络与DNS禁止，不读取联调真实业务库、量测或凭据。
- 实际本机HTTP MCP验证46公开、两个聚合入口bucket_origin Schema、说明及historical_copy；工作台200。切换回执policy_preserved=true，并由部署程序核对身份和凭据。
- 证据：runtime/validation/season-report-acceptance-20261108/installed-final/，本机部署核对local-deployment.json。

尚未验证模型自主编排、Capstone实际适配器、真实历史副本全季覆盖和全报告业务结论；合成流程与本机元数据检查不能替代它们。
