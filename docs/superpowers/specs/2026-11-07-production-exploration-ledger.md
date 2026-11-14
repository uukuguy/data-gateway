# 生产探索计划与执行账本

用户已授权补齐并持续推进。沿用生产query→有界fetch→不可变dataset→网关分析，不改六组职责，不触碰测试源或数据库。

新增plan_production_measurement_exploration(query_refs,budget)与read_production_measurement_coverage(plan_ref,dataset_refs=[]，最多每query一条累计分支)，归量测获取与调查任务。预算含page_size、max_source_attempts、max_estimated_points，最多128查询/源尝试、100万预估输出点。规划不取源；区别源小时桶、分钟网格期望、实际返回。重复范围拒绝；重叠不同窗口标记并按各查询分别计预算，不假装总体去重。

fetch_production_measurements新增可选exploration_ref。提供该引用时，必须属于计划且保持page_size；在源调用前持久写入尝试记录，按计划共享额度，防止同query/page重复或并发调用。失败或中断保留不确定性，不自动返还额度或重试。未提供exploration_ref时保留旧调用兼容。该额度只覆盖关联的生产fetch，不冒充所有查询工具或聚合任务的全局配额。

账本存于现有Store命名空间，复用文件锁、原子写和存储预算；不扫描源/制品历史。成功记录dataset_ref，覆盖可默认用每query最新已提交分支，或显式选择已有分支。来源/窗口/指标/数据源/页状态核对。每次最多100万读入样本，逐制品处理；网格覆盖只按当前查询计算，不把取页完成当采样齐全，不汇总跨指标数值。

状态包括not_requested_in_plan、pending_or_interrupted、failed、partial、completed_empty、completed_with_gaps、completed。失败仍可保留已存数据引用。迟到结果可更新账本；未完成记录不会自动改成功或重发。客户端可改更小范围重新规划，源扫描/时延仍未知。

验收：离线规划无源访问；准确估算与预算拒绝；累计续取/去重/并发保护；失败/中断额度保留；空结果与缺测区别；外部引用拒绝；合法旧fetch不变；实际MCP生产小窗口并检查摘要/Schema/next_actions。通过后部署本机和66/63，保持用户策略、凭据与目录。
