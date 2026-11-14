# 2026-11-07 源分片获取与检查点聚合

本机已更新 `0.1.0-20261107-source-streaming-2d081c4007fb`，wheel SHA256 `2d081c4007fbd4594310cb656619e17a959154a0a8806545be92bf4aff37bb3b`。主入口127.0.0.1:18001/mcp，工作台18787保持。实际发布57工具；bus仍按用户策略下线，未强制上线。配置、启动参数、身份、读取及管理凭据、秘密、登记项和工作台策略核对保持。远端未访问/部署，未请求缓存重建。

## 实现

原prepare_measurement_aggregation新增query_refs，与dataset_refs互斥；工具数仍六组28，量测获取与调查任务组契约版本2.2。准确查询按已有batch.plan拆为不重叠的对象/时间分片；准备不访问源，校验来源/指标/原始周期/单位/步长/方法及预算。规则分钟时序可用，秒级及源特征拒绝。最多128分片，估算输入及处理行上限100万，仍受Store和单次访问限额。

advance每次最多4片且共用源请求截止时间。先记源inflight，再保存归一化分片引用，最后提交聚合检查点。已有分片可恢复本地计算；未知源结果、截断、失败及未完成分片停止，不自动重试；空记录保留no_records。最终输入提交后结果保存中断可恢复发布。业务源请求统计、分片引用日志与紧凑结果可核查。源分片归一化记录保留raw字段，不承诺保存所有原始网络字节。

模块：providers/epri-service-bus/src/epri_service_bus/source_streaming.py，复用streaming.py；measurement_batch增加内部deadline传递，不改变公开单次/批量取数参数。客户端仍负责研究规划，执行为网关本地计算，不宣称源扫描减少或跨请求事务快照。

## 验证

- 最终离线定向141项通过，52.424秒，远端网络访问尝试0；源分片专用13项覆盖预算、无源预检、失败/取消、未知结果、检查点前中断、最终输出恢复、空源、超响应限制及截止时间。
- 6万点夹具：2个准确查询、12个分片，每片5000行；12次源调用，计数及求和与预期一致，没有累计原始大表。
- 源码与安装wheel各完成53次真实MCP stdio调用；28工具Schema与参数对齐，新源分片链和原制品聚合链均通过。源端是明确的协议夹具，不是真实生产回放。
- wheel离线构建、隔离安装及release_check通过；临时候选核对57工具、既有业务SQLite读取1行、工作台200，通过后才用config-deploy切换正式实例。
- 正式主入口再次读取既有业务SQLite1行且工作台200；config-check显示无未应用配置。源连接配置已在前一切片补齐，内网生产源连通性及数据完整性未验。

证据目录runtime/validation/source-streaming-20261107/，含offline.json、source-mcp.json、installed-mcp.json、candidate-summary.json、deployment-summary.json和main-query.json。没有全量回归、没有将合成边界测试代替业务副本或真实内网验收。

设计计划：[源分片获取](../superpowers/plans/2026-11-07-source-streaming.md)。客户端说明：[Capstone长程指南](../integration/Capstone服务总线调查工具与长程执行指南.md)。后续仍是特征算子、事件关联及联网生产源验收，不能宣称整套分析设计已全部完成。
