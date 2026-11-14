# 量测样本定位与空结果边界增强

## 已实现

- 新工具discover_production_measurement_samples(route_id,limit=1..3)，在明确配置路由上读取第一页最多3条小时记录及60个槽位，筛选实际存在有限数值的样本。
- 不要求事先知道设备或时间；返回真实设备/指标/数据源/小时的prepare_arguments、观测数值点数和result_ref。后者作为key_ref接入既有准备校验。
- 一次源请求，最多5秒/64KiB，不排序、不自动续页、不重试、不自动扩大路由。响应分页和超时预算不保证源端扫描量，source_scan_cost明确unknown。
- 分区与实际时间不符的样本不发放prepare条件；所有槽为空也不提升为有数值。没有合格样本只说明本页，load_state保持unknown。
- 取数摘要新增result_assessment，分别表达records_found、valid_numeric_points、pagination_complete、whole_route_coverage_verified=false和load_state=unknown。
- 路由发现返回样本入口导航；样本结果返回带key_ref的准备动作。客户端不必依靠猜设备和月份寻找第一个非空记录。

## 验证

- 新增5项测试；provider共127项通过。
- 总线183项回归，182通过；1项既有侧栏顺序断言未更新，本次不改侧栏。
- 真实源临时包验证：发电机和电网路由均可从第一页取得数值键，随后带key_ref准备并新取60点。
- 本轮已验证类型为发电机有功功率、电网60分钟旋转备用容量；其它取得的时序若指标/单位未知仍保留未知。
- 当前源码登记23份默认契约、102数据工具；bus九组50工具，默认测试7不发布。

## 部署和验收边界

发行：0.1.0-20261109-measurement-samples-45c2b6ad6941，部署回执见runtime/releases/measurement-samples-20261109。

66/63双角色健康及握手通过，代码指纹均9e3d6d0a3082，UUID与策略保留。66公开48工具；63公开23工具，保留原开关。66正式MCP从路由发现到样本、key_ref准备、新取60点及读取10有效点通过；原两种量测引用升级后仍可读取10点。此功能不保证第一页具有代表性、最新数据或全部指标，也不替代客户端研究预算和结论范围约束。Capstone代码未改动，另有修复指导与提案审阅意见。
