# MCP发现与数据请求支撑验证

目标：标准MCP发现对象、指标和查询能力后，能否构造合法数据请求，并取得应用可用输入。
校验应用导出的标准MCP请求，或按发现能力生成通用查询；用户意图理解、比较窗口和专题组合由capstone负责。
请求来源：application_requests。

查询条件：全部时序；对象筛选：未指定（仅验证全部候选，不自动选对象）。
请求构造：insufficient；真实应用数据全部就绪：False。

| 请求序号 | 数据引用 | 指标 | 所需统计/分组 | 单位 | 数据支撑 |
|---|---|---|---|---|---|
| 0 | grid.load | 用电负荷 | max,min,mean,count/day | 未确认 | unavailable |
| 2 | grid.load | 用电负荷 | max,mean,count/day | 未确认 | unavailable |

请求序号对应输入queries中的下标（从0开始）；每项时段与检查详情见facts.json。

usable表示已确认口径且完整取得实际源数据；synthetic_only/sample_only仅用于验证；
partial、semantics_unconfirmed、unavailable、error分别保留覆盖、语义、缺数据和执行问题。
构造成功不等于有数据，缓存命中不等于业务数据已就绪。数据定义及原始请求/返回见evidence.json。

## 缺口

- grid.load: source_not_connected — Data source is not connected
- grid.load: source_not_connected — Data source is not connected
- {"query_index": 1, "query": {"data_ref": "grid.consumption_energy", "start_time": "2026-06-01T00:00:00+08:00", "end_time": "2026-09-01T00:00:00+08:00", "statistics": ["sum", "count"], "resolution": "day"}, "reason": "statistics_not_advertised", "statistics": ["sum"], "explanation": {"sum": "Requires confirmed additive energy buckets; power samples cannot be summed as energy"}}
- {"query_index": 3, "query": {"data_ref": "grid.consumption_energy", "start_time": "2025-06-01T00:00:00+08:00", "end_time": "2025-09-01T00:00:00+08:00", "statistics": ["sum", "count"], "resolution": "day"}, "reason": "statistics_not_advertised", "statistics": ["sum"], "explanation": {"sum": "Requires confirmed additive energy buckets; power samples cannot be summed as energy"}}
