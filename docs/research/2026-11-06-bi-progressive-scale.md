# 面向服务总线的渐进式大规模分析

研究日期：2026-11-06。结论：先展示已探索范围与缺口，再按证据细化；不能把有限 API 分页包装成全量近似查询。以下迁移建议属于设计推论，未验证内网能力；不依赖数据库下推或全历史镜像。

| 官方机制与证据 | 可迁移做法 | 本总线不能默认满足的条件 |
| --- | --- | --- |
| [Druid rollup](https://druid.apache.org/docs/latest/ingestion/rollup/)按维度与时间粒度预聚合，牺牲单事件可查性 | 对已获取的有限窗口保留多粒度摘要及父引用；粗查定位后请求局部明细 | 总线 features 的聚合定义未核实，不能直接充当粗粒度层；本地聚合也不减少首次取数成本 |
| [DuckDB sampling](https://www.duckdb.org/docs/lts/sql/samples)区分 reservoir、Bernoulli 与 system 抽样 | 声明抽样单位、方法、种子、分层及分母；剖析缺测率、有效值分布与对象差异 | 连续第一页不是随机样本；客户端 reservoir 仍要接收输入流；时间块抽样存在相关性，不能套独立行置信区间 |
| [Trino approximate aggregates](https://trino.io/docs/current/functions/aggregate)支持近似去重、分位数；默认去重标准误差约2.3%，不是逐次误差上界 | 对已获取数据建立有界 sketches，携带算法、参数及误差含义 | sketch误差与未探索范围偏差不同；局部精确也不代表总体精确，不能给未经支持的总体置信度 |
| [Druid query context](https://druid.apache.org/docs/latest/querying/query-context/)支持超时、优先级与内存控制；[Trino资源组](https://trino.io/docs/current/admin/resource-groups.html)限制并发与排队 | 分别限请求数、返回字节、内存、计算工作量和执行时间；显式续进 | 请求数可估，源端扫描量/耗时可能未知；停止后续请求不等于能取消正在执行的远端请求 |
| [Druid缓存](https://druid.apache.org/docs/latest/querying/caching/)依赖底层变化触发失效，并可复用分段结果 | 复用不可变结果与覆盖清单，记录来源及父子关系 | 无可靠版本/更新时间就不能证明缓存新鲜；TTL仅是策略，不是未变化证明 |

多分辨率合并必须保留足够统计量：均值用 sum/count 合并，不能平均各桶均值；分位数不能平均；去重计数不能直接相加。桶边界、时区、有效值口径和单位必须一致，重叠窗口需去重。功率均值与电量积分应使用不同算子；未知采样间隔时不得推算完整率或积分。源特征只保留原字段与契约证据，确认含义后才允许进入这些算子。

建议三个 API 增强：

1. `plan_measurement_exploration(scope,budget)`：输出对象×时间分区清单、预计请求数/样本量及估计依据，未知成本显式为 null；固定范围、粒度和停止条件，计划不触网。验收：未知步长/特征产量不伪造精确成本，超预算拒绝，规划无源调用。
2. `explore_measurement_coverage(plan_ref,max_requests)`：逐批返回成功、失败、未请求区间，以及 requested/observed/valid/expected 分母；统计标注 `exact_on_observed` 或 `estimated`，附 sampling_design、confidence_method，未知置信度为 null。验收：第一页不能宣称总体覆盖；空对象、重复、越界、故障分区均可追溯；取消禁止新请求，单步循环与响应读取也执行预算。
3. `refine_measurement_exploration(result_ref,selection,budget,reuse_policy)`：只细化选定对象/时间段，复用同口径已取数据，输出复用量与新增成本；保留全部父引用。键包含实例、provider、连接/环境、数据源、raw/clean/features、指标、窗口、算法版本及单位证据。验收：历史测试与生产身份不可互用；重叠不重复计数，过期结果不静默充当最新；源版本缺失时明确 `freshness=unknown`，按策略重新获取并保留两个版本。

渐进结果的进度应描述“探索了哪些分区”，而非随意估算完成百分比。对异常驱动的自适应扩展，其选择偏差必须保留；除非另建可验证概率抽样方案，只能报告已观察证据。源数据可能追补历史，因此历史窗口也不能默认永久新鲜。
