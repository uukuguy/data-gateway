# 数据网关 MCP 联调验证

真实研发网历史样本 MCP 贯通验证

状态：**passed_with_gaps**；有样本的数据链路已验证：True。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`epri.sample`；窗口：2021-01-05T00:00:00+08:00 至 2021-01-05T01:15:00+08:00（右端不包含）。

来源：source；元数据已确认：False；单位：未知。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | 8b113c99-bb04-4d3d-8b42-82a7801bf081 |
| series | get_operation_series | partial | True/True | eb742458-10f9-4f1d-820e-8907b105d3c0 |
| daily_max | get_operation_series | partial | True/True | 48302d56-692a-4a63-9f78-6651f784e0ae |
| statistics | get_operation_statistics | partial | True/True | ee24bf36-9c72-45a8-9719-bfb037be48f5 |
| records | query_operation_records | unavailable | True/True | 68092161-4e3a-4f04-9224-9b4a2103ce73 |
| snapshot | get_network_snapshot | unavailable | True/True | 7bab6ae6-a5c7-4305-9e7f-1d628190c102 |
| documents | search_operation_documents | unavailable | True/True | da931c14-11b0-4843-a069-ed06066b9356 |

## 技术指标统计

以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。

```json
{
  "min": {
    "value": 7488.3926,
    "time": "2021-01-05T00:26:00+08:00"
  },
  "max": {
    "value": 7598.187,
    "time": "2021-01-05T00:00:00+08:00"
  },
  "mean": 7522.169589333334,
  "count": 75
}
```

![源数据展示序列](series.svg)

## 缺口与执行错误

- series: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- daily_max: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- statistics: metadata_unconfirmed — Object/indicator meaning or unit has not been confirmed
- records: source_not_connected — No configured records source for this request
- snapshot: source_not_connected — No configured snapshot source for this request
- documents: source_not_connected — No configured documents source for this request

## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
