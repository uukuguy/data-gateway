# 国调量测特征值服务与日统计回读

**当前发布范围 r41b**　仅在业务地图推荐电网、电厂、交流线路和输电断面的日特征。专用月度工具已撤下，以下专用接口内容仅作历史技术记录。客户端以 [Capstone 交接说明](2026-12-24-capstone-national-features-handoff.md) 为准。

**三区试用 r41a 更新**　国调代理明确返回 4005 No Auth。网关已暂停 CalculateConMeasHis，返回 source_container_feature_disabled 时不回源。收到 source_feature_access_denied 同样停止，不换源、不重试。设备类专用服务权限未核实。日表独立可用。详见[授权与恢复记录](../releases/2026-12-05-sanqu-trial-18007.md)。

2026-12-24，三区试用 18007。首轮结论适用于当时核验的两个对象、指标、来源和日期。无需文件服务或达梦。此次读取没有更改网关路由。

## 两种访问方式

[服务注册记录](../validation/production-bus-20261108/inventory.json)列出两组专用服务。按本地 data/epri_data/量测数据服务-使用说明书.docx 的「量测特征值查询使用说明」，按月粒度返回，使用 CalMeasDataRequest，不传 interval 和 timeSpace。时间范围不等于在线重算窗口。文档示例的 create_time 及实际桶跨度需按返回记录核验。

|服务|方法与适用对象|
|---|---|
|dcloud.bigdata.measure.CalculateConMeasHis|10 个业务方法，包括 PwrgridCalConMeas、PlantCalConMeas、SubstationCalConMeas、SectionCalConMeas、HvdcsysCalConMeas、ConverterCalConMeas、ConversubstationCalConMeas、ConnectionLineCalConMeas、EsunitCalConMeas、GenericCalConMeas|
|dcloud.bigdata.measure.CalculateDevMeasHis|14 个业务方法，包括 AclineCalDevMeasure、DclineCalDevMeasure、GeneratorCalDevMeasure、TransformerWindCalDevMeasure、BusbarCalDevMeasure，以及断路器、隔离开关、接地刀闸、并联电抗器、并联电容器、串联电抗器、串联电容器、SVC、SVG|

请求包含 ids（sgDevId、需要时加 sgStId）、measType、startTime、endTime、dataType。生数据 0 必须指定 dataSourceId，熟数据 1 与指标 9 留空或按契约省略。手册另注明特征计算优先使用生数据，不宜将查询类别直接解释为计算输入。响应含 average、max_value、max_value_time、min_value、min_value_time、integral_power、create_time。交直流线路要区分厂站端。

旧 epri-service-bus 提供方已有特征请求定义。首轮验证时国调提供方的 [Java 桥](../../providers/epri-national-dispatch-bus/java/NationalBusReadBridge.java) 未将 Calculate 两类服务纳入专用量测方法白名单。本次未走这两个 RPC，未验证其权限和返回粒度。已验证的第二条路径是通过网关 prepare_national_query 查询结构化日特征表，再用 read_national_result 读取已存结果。

## 现场证据

北京时间 2026-12-18，来源 0021990100。请求分别限定 CREATE_DATE、DATASOURCE_ID、ID、MEAS_TYPE，线路另限定 ST_ID。只取键字段、AVERAGE、MAX_VALUE、MAX_VALUE_TIME、MIN_VALUE、MIN_VALUE_TIME、INTEGRAL_POWER。两次各限一页、一次回源预算，各返回一条。均附 row_identity_unverified，按返回原码和请求键逐项比对。原记录和任务信息保留在受控 runtime/feature-review 目录。

|表与指标|最大、时刻|最小、时刻|均值|积分字段|
|---|---|---|---|---|
|SG_CON_PWRGRID_H_STA_POW_2026，安徽电网 11032001|59559.062，12:38|41980.370，06:03|50695.7182|1216697.2372|
|SG_DEV_ACLINE_H_STA_POW_2026，古亭 5308 线古泉侧 00002001|1454.9574，09:13|1145.6599，07:23|1296.0931|31106.2334|

安徽同源归档 1440 个不同分钟复算，极值和时标一致，均值 50695.71821458 MW，按分钟求和除以 60 得 1216697.23715 MWh。线路仅作范围检查，AH13 五时刻该端有功均在日极值内，最高为 08:28 的 1399.7244 MW，未覆盖实际日峰。尚未独立复算线路全天。单端有功峰值不能证明过载，需同刻电流或视在功率和有效额定限值。

## 网关查询建议

1. 对已核准的电网调度负荷，完整自然日极值、均值和积分优先用已核准日表。日峰谷差可直接相减。跨完整日最大值取各日最大值中的最大值，保留对应时刻及并列规则。跨年按年分表，逐日查缺、查重，不混合来源和版本。均值需有效时长或点数权重，积分需单位一致、统计区间完整且没有重叠。积分电量与上报电量分别展示。
2. 不完整日期、限定晚峰、爬坡、持续越限、分位数、相关性、各设备同一时刻的网络状态仍需适当粒度的时序数据。不同站点各自的峰值不能相加作为同时峰值。输电断面统计不等于潮流计算所需的完整运行断面。
3. SGAI 先选全网峰谷与关键设备极值候选，再按选中时刻核对全套端口、主变和电压。保留原五个典型时刻，可另选古亭 09:13 做针对性实验。禁止用日均值补缺或将各设备极值拼成断面。
4. 正式接入前将 _H_STA_POW_ 等统计表显式归入量测保护通道。现有 [access_guard](../../providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/access_guard.py) 按服务、查询类别和 _MEA_ 识别，普通模型查询仅凭该特征表名不能保证使用量测通道。禁止缺数时自动展开长时段分钟回源。向客户端标明来源、统计粒度、时区、窗口、覆盖、单位和是否预计算。

## 网关实现和客户端调用

已实现源表日特征路由。此节描述更新后的代码，需部署后供在线客户端使用。无新增工具或客户端依赖。业务地图在原始量测前列出预计算日特征，客户端应根据问题选择入口。请求普通负荷曲线仍沿用原时序语义。

调用 discover_national_bus 时可用以下参数。示例使用已核实的安徽调度口径和数据源，其他对象不得照搬来源。

```json
{
  "business_goal": "日峰谷负荷",
  "object_type": "电网",
  "object_name": "安徽电网",
  "business_scope": "调度口径",
  "preferred_data_source_id": "0021990100",
  "start_time": "2026-12-18T00:00:00+08:00",
  "end_time": "2026-12-19T00:00:00+08:00"
}
```

也接受日负荷特征、日最大负荷、日最小负荷、日平均负荷。交流线路将 business_goal 改成线路日有功特征，object_type 改成交流线路，object_name 例如古亭5308线，省略 business_scope。只处理一个确认的 Atlas 对象。未找到唯一对象时先核实台账和原码，不自动改查分钟数据。

1. 读取 business_resolution 及 next_actions。确认用户所需来源、线路端和日期。按需串行执行对应的 prepare_national_query 参数。发现阶段只用 Atlas。动作按北京时间已结束的自然日拆分，单次发现最多 366 天，每个动作最多 90 天且不跨年、不跨厂站端。准备任务需要读取字段定义，每段另给业务数据一页预算。出错或超时检查已存任务状态，不自动重放。
2. 读取内联 daily_features 或用 read_national_result 从首行读取已完成的任务，建议 limit=100。仅当本页覆盖完整任务且包含所需字段和唯一查询键时才校验本段。coverage 为 incomplete_result 表示未拿到任务全量，incomplete 表示有缺日、重复、身份或字段异常。遇缺口保留原记录，检查 missing_days 和 issues，不回填零。源端 row_identity_unverified 提示继续保留。
3. complete 仅代表该段日记录覆盖和数值检查通过，不证明底层分钟无缺测。仅电网调度负荷的 maximum、minimum 和对应 times 数组保留各日并列极值时刻。单日另返回 average，功率类同时返回 integral_power。多日只返回分段极值，原始行保留各日均值和积分。不得将单段当整个跨年窗口，不得简单平均日均值。不要把分端有功或发受电量自动解释为过载或结算电量。
4. 日表查询不会自动调用专用 RPC。电网调度负荷的月度与年度极值可以在所有日段完整、同对象同源同端同口径后归并。任意时段的峰值、持续时长、爬坡仍走明细流程。_H_STA_ 表已显式加入量测保护通道，保留原有的任务预算、排队和熔断策略。

## 第二轮日特征核验与客户端约定

2026-12-24 在三区试用对 2026-12-18 北京时间自然日逐对象串行核验，每次一个对象、一个指标、一个来源、至多一页。变电站字段校验失败后停止。以下为指定条件下的样本，不能据此推算全网覆盖率。

|business_goal|object_type|MEAS_TYPE|DATASOURCE_ID|观测|
|---|---|---|---|---|
|断面日有功特征|断面|00002001|0021500000|1 行，输电断面有功，不能据此还原运行快照|
|电厂日发电有功特征|电厂|30022001|0021990100|1 行，日均 860.1176，尚未核对分钟值|
|发电机日有功特征|发电机|00002001|0021990100|0 行|
|变压器绕组日有功特征|变压器绕组|00002001|0021990100|0 行|
|母线日电压特征|母线|00002202|0021990100|0 行，不提供电量解释|
|未开放|变电站|00002001|0021990100|SG_CON_SUBSTATION_H_STA_POW_2026 返回 source_fields_not_declared，需先核实目录字段|

上述五个新增目标沿用 discover_national_bus，省略 business_scope。object_name 可用 Atlas 唯一名称或原始对象编码。编码路径只核对类型和长度，identity_source 为 caller_code_format_checked，实际记录仍按原编码核对。交流线路仍需 Atlas 解析两端。空结果保留 missing_days，不换源、不补零、不自动拉取明细。

### 有符号潮流的极值风险

同一输电断面、来源和指标的 1440 个分钟值复算，日均 576.7191，积分 13841.2588，最大 1103.0161（13:33），均与日表精度一致。日表最小值是 −16.17（00:06），分钟序列最小值是 −77.961（00:03）。前者恰为当天绝对值最小的采样点。单日证据不足以确定源端算法。

网关对所有非电网日特征返回 extrema_semantics=source_reported_only，完整时在 source_extrema 按日保留源报极值和毫秒时间戳。包括原有线路目标，客户端应停止依赖这些对象的顶层 maximum、minimum 及其时刻。需要反向最大潮流或有符号最小时，必须另核明细或权威口径。coverage=complete 只说明日记录完整。复核脚本仅访问本地归档。

```sh
.venv/bin/python scripts/verify_section_daily_feature.py runtime/feature-review/SG_CON_SECTION.json runtime/national-grid-cases/week/sections/2026-12-18.json
```

### 专用接口核查范围

本地 measure.jar 经 javap 核实 PwrgridCalConMeas 和 AclineCalDevMeasure 接收 CalMeasDataRequest，含 ids、measType、dataSourceId、startTime、endTime、dataType。手册中生数据为 0 且需来源，熟数据为 1、指标为 9，后两种不传来源。第二轮核查时，三区试用的国调桥接白名单未开放 CalculateConMeasHis 和 CalculateDevMeasHis，本次未调用这两组 RPC。待开放后以单对象单月核对返回桶、时区、来源及极值定义，再决定是否用于月度统计。

## 第三轮专用特征值接口实现

网关源码与工具契约已加入 `query_national_month_features`，使用专用 RPC。[三区 r41 部署记录](../releases/2026-12-05-sanqu-trial-18007.md)记录了首次代理错误，尚未取得有效业务响应。按月是请求窗口，源端返回的每条统计记录按 create_time 单独保留。不能将单条记录或当月最后一条记录解释为整月统计。日表与专用 RPC 互不自动回退。

|对象|编码前缀|metric_id|专用方法|
|---|---|---|---|
|调度电网|0101|11032001|PwrgridCalConMeas|
|电厂|0111|30022001|PlantCalConMeas|
|变电站负荷|0112|00002001|SubstationCalConMeas|
|输电断面|0401|00002001|SectionCalConMeas|
|发电机|1101|00002001|GeneratorCalDevMeasure|
|交流线路|1201|00002001|AclineCalDevMeasure|
|母线|1301|00002202|BusbarCalDevMeasure|
|变压器绕组|1312|00002001|TransformerWindCalDevMeasure|

### 客户端调用

先从工具清单确认新工具已发布。传 object_id、metric_id、data_source_id、month，月份按北京时间 YYYY-MM。线路另传经 Atlas 核实的 station_id，两个端点分开查询。调用方应先核对对象与指标的实际来源证据。网关校验编码、指标、日期、返回对象和端点，响应未回显来源或指标时只保留请求绑定，不能声称来源已独立验证。

一次 RPC 只传单对象、单来源、一个已结束自然月，dataType 固定为 0，时间取首日 00:00:00 至末日 23:59:59，不带 interval 和 timeSpace。Python 和 Java 双层限制，共用量测保护通道。返回至多 31 条不同日期记录，校验时间归属、对象、重复日期和非有限值。母线不输出积分。空结果返回 feature_window_empty，代理失败、服务报错和格式异常分别报告，均不补读分钟数据。

### 实证边界与上线核验

- 本地 Atlas 中变电站 0112 的 00002001 为负荷有功。该对象的日特征表仅见 2017、2018 年登记，无法据此推断 2026 年专用 RPC 是否有记录。2026 年日表入口保持关闭。
- 2026-09-15 同一台安徽发电机在来源 0021340000、指标 00002001 下，Atlas 有 24 个小时样本。三区单次定点查询同日同源日特征返回成功，记录数为零。连同 12 月另一个来源的空样本，只能说明这两个条件未命中。不能借用其他来源或用小时样本冒充日特征。
- 当前验证包括 SDK 签名、Java 8 桥接白名单、网关 MCP 契约和离线响应校验。专用 RPC 尚无成功返回证据。部署时同步更新 Java 桥、提供方代码及量测工具契约。先以一个已结束月份的已知对象验证单次调用、日期粒度、源报极值和时间格式。若业务码异常、对象不符或遇到超时即停止，不并发尝试其他对象。
- 对 SGAI 选时，已核实的日负荷峰谷时刻可作为候选。落地运行断面仍按候选时刻逐项核实开关、注入、边界和潮流。禁止将各设备不同时间出现的峰值拼成同一断面。
