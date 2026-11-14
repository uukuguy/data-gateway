# 总线自主查询设计

沿用用户已同意的三层协同：专用业务、结构化查询、高级数据探索，共用目录、预算、执行和引用。当前继续授权先验证底层再确定契约。

## 实测依据

生产总线SQL读取已通过投影、排序、COUNT/GROUP BY、CASE聚合、过滤后的关联、子查询、窗口ROW_NUMBER/COUNT/LAG及显式LIMIT。小组织目录聚合6组总数1982。WITH开头的CTE被401拒绝，第一版明确要求改成子查询，不做隐式改写。空SQL单元可能以code/value空字符串返回，保留原始单元，不伪改成已知NULL。

## 对外工具

新增两组，每组准备/执行两个工具：

- 结构化查询：prepare_bus_query(source, tables, query, max_rows=200)，execute_bus_query(query_ref, page_index=1, page_size=100)。query为有约束的字段/聚合、条件、关联、分组、排序定义。
- 高级数据探索：prepare_bus_readonly_sql(source, sql, tables, parameters, max_rows=200)，execute_bus_readonly_sql(query_ref, page_index=1, page_size=100)。客户端使用本次请求的逻辑表绑定，不直接写SG_DB命名空间。

两者返回同一类准备计划与制品引用，read_measurement_result负责既有通用分页读取。结果是记录制品，不伪装为已归一化分钟时序。专用生产量测仍负责时槽/单位解释并产dataset_ref。

## 实现边界

新实现留providers/epri-service-bus下，AST解析固定sqlglot==30.30.0，无数据库驱动。service_bus_queries独立配置允许的生产源、SQL服务和表清单；来源必须为production。字段从本地总线目录取得；字典表用既有源确认的固定字段。准备不联网，AST校验表/列、只读单SELECT、函数白名单，支持子查询/受限关联/窗口/聚合，拒绝写操作、外部表函数、锁、CTE和无条件笛卡尔积。

历史分钟表必须在所在查询块包含准确ID/MEAS_TYPE/DATASOURCE_ID以及CREATE_TIME半开窗口；最多7天，预计最多50000点。小模型表可整体统计，准备返回扫描成本未知，不编造EXPLAIN。结果LIMIT不宣称限制底层扫描。执行单页<=200条，单查询max_rows<=5000，响应限额沿用源配置，取源<=20s，不自动重试；源查询超时不宣称已取消源端任务。

查询制品绑定规范SQL、参数、来源/配置、字段定义版本和预算；执行前重核，改变参数或映射需重新准备。只读SQL函数/模式按已验证能力逐步扩展；单位与业务结论仍由相应工具/客户端解释。
