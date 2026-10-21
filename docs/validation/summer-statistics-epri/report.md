# 数据网关 MCP 联调验证

用电分析统计接口的真实样本验证（指标含义未确认）

状态：**failed**；有样本的数据链路已验证：False。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`epri.sample`；窗口：2021-01-05T00:00:00+08:00 至 2021-01-05T01:15:00+08:00（右端不包含）。

来源：source；元数据已确认：False；单位：未知。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | 9fc3c240-b7f9-4ead-be6e-ed312931f448 |
| series | get_operation_series | error | True/True | 4536356f-a325-4c8a-81d6-b0c0f90b9869 |
| daily_max | get_operation_series | error | True/True | da842bf3-f2be-43ee-acec-54a56a675232 |
| statistics | get_operation_statistics | error | True/True | 2cc91409-5a68-4460-ac3d-5ab470ebd06c |
| records | query_operation_records | unavailable | True/True | bccd160c-0e7f-4b2c-9db9-5bd26438bf74 |
| snapshot | get_network_snapshot | unavailable | True/True | 8a428e3e-689c-48de-bd88-53460e179c72 |
| documents | search_operation_documents | unavailable | True/True | 07150f76-28a3-45d4-a5a5-c236e16712c4 |
| analysis_batch | get_operation_statistics | error | True/False | 无 |
| analysis_batch_repeated | get_operation_statistics | error | True/False | 无 |

## 技术指标统计

以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。

```json
null
```

![源数据展示序列](series.svg)

## 批量统计与缓存复用

重复批次各子查询cache_hit：[]。

缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。

## 缺口与执行错误

- series: source_timeout — Measurement query timed out
- daily_max: source_timeout — Measurement query timed out
- statistics: source_timeout — Measurement query timed out
- records: source_not_connected — No configured records source for this request
- snapshot: source_not_connected — No configured snapshot source for this request
- documents: source_not_connected — No configured documents source for this request
- analysis_batch: validation_failed —
- analysis_batch: TimeoutError:
- analysis_batch_repeated: validation_failed —
- analysis_batch_repeated: TimeoutError:

## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
