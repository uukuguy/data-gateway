# 数据网关 MCP 联调验证

全国用电数据需求缺口验证（禁用远端，尚无全国业务映射）

状态：**passed_with_gaps**；有样本的数据链路已验证：False。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`grid.load`；窗口：2026-06-01T00:00:00+08:00 至 2026-09-01T00:00:00+08:00（右端不包含）。

来源：source；元数据已确认：False；单位：未知。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | 58375930-8601-4d05-b86c-fb905fbffc01 |
| series | get_operation_series | unavailable | True/True | 4cac962c-11a3-40ce-be5b-08683f5bb2c5 |
| daily_max | get_operation_statistics | unavailable | True/True | 1fc874af-33ca-4f60-b6f2-9da8a60b7de7 |
| statistics | get_operation_statistics | unavailable | True/True | e34ffa8d-c1c6-4f2d-998a-106bc79140c7 |
| records | query_operation_records | unavailable | True/True | 87a9c063-c964-4ad8-8e3e-991e51146413 |
| snapshot | get_network_snapshot | unavailable | True/True | 32a291c7-a69b-4f1e-a303-52a28995183b |
| documents | search_operation_documents | unavailable | True/True | eea7960c-3a15-4f8c-be1b-aa16fd009b7c |
| analysis_batch | get_operation_statistics | unavailable | True/True | 00612829-b3a1-4fb9-a9d9-85c73e9a65b7 |
| analysis_batch_repeated | get_operation_statistics | unavailable | True/True | 95302dfb-6016-4f55-8b02-5c59a3021d49 |

## 技术指标统计

以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。

```json
null
```

![源数据展示序列](series.svg)

## 批量统计与缓存复用

重复批次各子查询cache_hit：[false, false, false, false]。

缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。

## 缺口与执行错误

- series: source_not_connected — Data source is not connected
- daily_max: query_unavailable — See this subquery result for details
- daily_max/0: source_not_connected — Data source is not connected
- statistics: query_unavailable — See this subquery result for details
- statistics/0: source_not_connected — Data source is not connected
- records: source_not_connected — No configured records source for this request
- snapshot: source_not_connected — No configured snapshot source for this request
- documents: source_not_connected — No configured documents source for this request
- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch/0: source_not_connected — Data source is not connected
- analysis_batch/1: source_not_connected — Data source is not connected
- analysis_batch/2: source_not_connected — Data source is not connected
- analysis_batch/3: source_not_connected — Data source is not connected
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated/0: source_not_connected — Data source is not connected
- analysis_batch_repeated/1: source_not_connected — Data source is not connected
- analysis_batch_repeated/2: source_not_connected — Data source is not connected
- analysis_batch_repeated/3: source_not_connected — Data source is not connected

## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
