# 提供者边界：映射时序切片

范围：在现有records.query基础上增加series.query绑定；Gateway.query_database_series经显式series_provider_id调用原database.access.query_series。query_object_series仍先执行原ObjectMetrics引用与映射校验，再走该入口。已有原生宽表读取、统计和缓存不重写。

已完成：
- register_database_provider在配置了database_series时登记series.query，未配置不伪称已适配。
- 显式绑定替代处理函数可承接同一入口；未授权不自动回退，也不假设外部协议已接通。
- 保留样本、单位未知/部分结果、缺测、歧义、统计缓存；增加外层provider来源证据与已有provider.execute追踪。
- 基础合成数据库生成器补明确origin=synthetic，避免适配元数据把生成库归为业务SQLite来源。

验证：提供者4、映射时序4、数据库时序13、对象指标6、对齐2、年度覆盖2、合成suite5、基础合成3、离线8、契约10、工具发布8，合计65项通过。临时quick合成18007/18793实际对象/指标发现、60分钟查询、两次统计一致、缺数据no_records、65工具Schema不变。证据runtime/synthetic-grid-library/provider-series-acceptance.json。验收后停止临时实例，未部署到18001/18003/18005。

边界：get_operation_series/statistics的预登记数据直接入口、其它业务发现/覆盖仍有既有路径；本切片不是全量迁移。跨源自动路由/拼接、RemoteMCP、华东真实总线、异步执行和deadline/取消未实现。
