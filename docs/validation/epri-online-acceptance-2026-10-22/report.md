# 研发网真实源扩展验收

时间：2026-10-22T15:12:10.312427+08:00。24项技术检查通过；业务语义仍未核准，P04保持active。

## 范围与结果

使用标准MCP stdio访问192.168.40.232:2030。仅查询已有epri.sample编码，不新增或猜测业务映射。隔离SQLite缓存首次不存在；展示步长在临时配置设为1分钟，与统计输入一致。

| 场景 | 有效分钟点 | 调用耗时（秒） | 状态 |
|---|---:|---:|---|
| day_cold | 1440 | 0.081 | partial |
| day_repeat | 1440 | 0.016 | partial |
| week_extend | 10080 | 0.541 | partial |
| day_refresh | 1440 | 0.077 | partial |
| day_bypass | 1440 | 0.076 | partial |
| cross_month | 2880 | 0.162 | partial |
| restart_day | 1440 | 0.02 | partial |

- 2021-01-05全天：1440点；独立从MCP原始序列重算count、mean、min/max及发生时间，与统计一致。
- 2021-01-05至01-12：10080点；复用已有区间并补取。
- 2021-01-31至02-02：2880点；涉及两个自然月。
- 重复查询命中；refresh与bypass均重新访问源；新MCP服务进程从SQLite命中，值与冷读一致。
- 设备文档样例：unavailable；缺口：no_records, metadata_unconfirmed。不把空数据等同网络故障。

## 限制与复核

- 指标含义、单位及业务范围未核准，真实查询保持partial，不能称为全国负荷或电量。
- 七天与跨月两天仅证明所查窗口；尚未验收整夏、多对象吞吐或capstone自主拆解。
- 初次临时验证错误地对比15分钟展示与1分钟统计，count/mean检查失败。已保存initial-sampling-mismatch/，未修改失败证据；以一致粒度和全新缓存重新运行后通过。未修改网关代码。
- 缓存命中/刷新判断基于网关来源标记、请求标识和返回值，未做源端抓包。

## 证据

- evidence.json：实际参数、MCP结构化回应及耗时。
- facts.json：24项技术检查与业务边界。
- initial-sampling-mismatch/：首轮验证脚本采样不一致的原始记录。
- 前置短窗口契约检查：[报告](../epri-retest-2026-10-22/report.md)。
