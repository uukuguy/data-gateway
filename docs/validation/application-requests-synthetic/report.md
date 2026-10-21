# MCP发现与数据请求支撑验证

目标：标准MCP发现对象、指标和查询能力后，能否构造合法数据请求，并取得应用可用输入。
校验应用导出的标准MCP请求，或按发现能力生成通用查询；用户意图理解、比较窗口和专题组合由capstone负责。
请求来源：application_requests。

查询条件：全部时序；对象筛选：未指定（仅验证全部候选，不自动选对象）。
请求构造：ready；真实应用数据全部就绪：False。

| 请求序号 | 数据引用 | 指标 | 所需统计/分组 | 单位 | 数据支撑 |
|---|---|---|---|---|---|
| 0 | demo.load | 用电负荷 | max,min,mean,count/day | MW | synthetic_only |
| 1 | demo.energy | 用电量 | sum/day | MWh | synthetic_only |
| 2 | demo.load | 用电负荷 | above_days/period | MW | synthetic_only |
| 3 | demo.load | 用电负荷 | max/period | MW | unavailable |

请求序号对应输入queries中的下标（从0开始）；每项时段与检查详情见facts.json。

usable表示已确认口径且完整取得实际源数据；synthetic_only/sample_only仅用于验证；
partial、semantics_unconfirmed、unavailable、error分别保留覆盖、语义、缺数据和执行问题。
构造成功不等于有数据，缓存命中不等于业务数据已就绪。数据定义及原始请求/返回见evidence.json。

## 缺口

- demo.load: no_records — No valid samples in requested interval; no inference about platform capability
