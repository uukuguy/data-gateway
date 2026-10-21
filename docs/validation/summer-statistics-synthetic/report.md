# 数据网关 MCP 联调验证

用电分析所需统计能力验证：合成对象，不是全国实际数据

状态：**passed_with_gaps**；有样本的数据链路已验证：True。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`demo.load`；窗口：2024-07-01T00:00:00+08:00 至 2024-07-03T00:00:00+08:00（右端不包含）。

来源：synthetic；元数据已确认：True；单位：MW。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | c2333d66-3517-4712-b045-bdb66e964155 |
| series | get_operation_series | ok | True/True | 0c965bd3-c7b6-4505-84e4-e7cc928f413e |
| daily_max | get_operation_statistics | ok | True/True | 570e7002-dc69-4384-9be6-4a89841740b4 |
| statistics | get_operation_statistics | ok | True/True | 1f1a336b-5030-4e30-b158-ada57d64831a |
| records | query_operation_records | ok | True/True | d644d46b-c983-4371-ab34-14f70db3ed01 |
| snapshot | get_network_snapshot | ok | True/True | c7b37b76-7cce-4c36-ad01-a9d4fd065046 |
| documents | search_operation_documents | ok | True/True | 8446744f-10f2-4865-90c4-66971c5a170d |
| analysis_batch | get_operation_statistics | partial | True/True | 1073d279-f714-43bf-9942-a0915fe32f55 |
| analysis_batch_repeated | get_operation_statistics | partial | True/True | 1fd944e3-416f-46ad-8737-24eed64858fa |

## 技术指标统计

以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。

```json
{
  "count": 192,
  "max": {
    "value": 119,
    "time": "2024-07-01T04:45:00+08:00"
  },
  "mean": 109.25,
  "min": {
    "value": 100,
    "time": "2024-07-01T00:00:00+08:00"
  }
}
```

![源数据展示序列](series.svg)

## 批量统计与缓存复用

重复批次各子查询cache_hit：[true, true, false]。

缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。

## 缺口与执行错误

- analysis_batch: query_unavailable — See this subquery result for details
- analysis_batch/2: no_records — No valid samples in requested interval; no inference about platform capability
- analysis_batch_repeated: query_unavailable — See this subquery result for details
- analysis_batch_repeated/2: no_records — No valid samples in requested interval; no inference about platform capability

## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
