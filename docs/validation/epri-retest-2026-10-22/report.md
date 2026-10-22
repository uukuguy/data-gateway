# 数据网关 MCP 联调验证

用电分析统计接口的真实样本验证（指标含义未确认）

状态：**passed_with_gaps**；有样本的数据链路已验证：True。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`epri.sample`；窗口：2021-01-05T00:00:00+08:00 至 2021-01-05T01:15:00+08:00（右端不包含）。

来源：source；元数据已确认：False；单位：未知。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | 5d2e1a17-932f-45da-b6f9-9f5704fb4458 |
| series | get_operation_series | partial | True/True | 734b0bae-d9d0-4ebe-93bb-1b24d4e9c676 |
| daily_max | get_operation_statistics | partial | True/True | 49bbea90-3e77-4c9c-b98e-cc5c231d0411 |
| statistics | get_operation_statistics | partial | True/True | ff4b7253-e19e-4ae8-b65d-1bbac859f7ba |
| records | query_operation_records | unavailable | True/True | 2bbc9219-dd38-417a-a209-5a34e0aad08c |
| snapshot | get_network_snapshot | unavailable | True/True | 59611155-241c-471f-9f05-68badfe5ecd9 |
| documents | search_operation_documents | unavailable | True/True | 7a7ad776-d656-46bb-9083-7a44b3cc01b4 |
| analysis_batch | get_operation_statistics | partial | True/True | 0886babf-4916-4510-8c37-1d81490f51d5 |
| analysis_batch_repeated | get_operation_statistics | partial | True/True | e2b49a76-befb-47ab-be7e-cf881c25d2b2 |

## 技术指标统计

以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。

```json
{
  "count": 75,
  "max": {
    "value": 7598.187,
    "time": "2021-01-05T00:00:00+08:00"
  },
  "mean": 7522.169589333334,
  "min": {
    "value": 7488.3926,
    "time": "2021-01-05T00:26:00+08:00"
  }
}
```

![源数据展示序列](series.svg)

## 批量统计与缓存复用

重复批次各子查询cache_hit：[true, true, false]。

缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。

## 缺口与执行错误

- series: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- daily_max: query_partial — See this subquery result for details
- daily_max/0: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- statistics: query_partial — See this subquery result for details
- statistics/0: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- records: source_not_connected — No configured records source for this request
- snapshot: source_not_connected — No configured snapshot source for this request
- documents: source_not_connected — No configured documents source for this request
- analysis_batch: query_partial — See this subquery result for details
- analysis_batch: query_partial — See this subquery result for details
- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch/0: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- analysis_batch/1: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- analysis_batch/2: source_not_connected — Data source is not connected
- analysis_batch_repeated: query_partial — See this subquery result for details
- analysis_batch_repeated: query_partial — See this subquery result for details
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated/0: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- analysis_batch_repeated/1: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- analysis_batch_repeated/2: source_not_connected — Data source is not connected

## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
