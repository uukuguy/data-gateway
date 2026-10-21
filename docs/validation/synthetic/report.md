# 数据网关 MCP 联调验证

合成数据 MCP 契约与统计验证

状态：**passed**；有样本的数据链路已验证：True。

本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。

数据引用：`demo.load`；窗口：2024-07-01T00:00:00+08:00 至 2024-07-03T00:00:00+08:00（右端不包含）。

来源：synthetic；元数据已确认：True；单位：MW。

## 工具与契约检查

| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |
|---|---|---|---|---|
| discovery | find_operation_data | ok | True/True | 96941403-103e-45ca-b738-9905f0632e34 |
| series | get_operation_series | ok | True/True | 77bf30cd-711e-4f3c-a02a-0bc9129e55f3 |
| daily_max | get_operation_statistics | ok | True/True | ef580466-9c48-4bba-9ca7-ae8923722d4d |
| statistics | get_operation_statistics | ok | True/True | 0e8724cf-0afe-4de4-94b4-eb9659f7b0bb |
| records | query_operation_records | ok | True/True | d3d4c74b-9c61-4ec7-9fcc-1158c7b79d6d |
| snapshot | get_network_snapshot | ok | True/True | 0106e7c8-1753-48a9-beef-f84b94f6c6a7 |
| documents | search_operation_documents | ok | True/True | 4754a696-f966-468d-8504-a8a2e3bd80f3 |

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

重复批次各子查询cache_hit：[]。

缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。

## 缺口与执行错误


## capstone 对接文件

- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。
- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。
- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。

passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。
