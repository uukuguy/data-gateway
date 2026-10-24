# 量测MCP应用可用性核查（北京电网 2021-01-05 00:00–00:01）

> 基于MCP实际返回；缺口以来源为准

量测MCP当前提供者共发现4个服务、52个方法（全部callable，其中PwrgridMeasure已标记deprecated）。经源元数据确认北京电网编码0101110000、电网发电有功0101/11012001、电网频率0101/00001001，并以准确源ID 0021110000 通过query_measurement_history成功取到原始数据：发电有功1条分钟记录（isNull=1，值7598.187），秒级频率60条（isNull=1，值约49.9988–50.029）。同日源特征值发电有功返回1条日桶记录，频率特征值无记录。单位未由源提供，未作换算或统计重算。

## 结论

1. 服务与方法：discover_measurement_services 实时发现4个服务（CalculateConMeasHis、CalculateDevMeasHis、ConMeasureHis、DevMeasureHis），共52个方法，callable_method_count=52；其中 DevMeasureHis.PwrgridMeasure 标记 deprecated=true，其余未标记。方法覆盖电网、发电厂、发电机、交流/直流线路、母线、变压器绕组、断面、联络线、换流站/换流器、储能单元、SVC/SVG、调相机等对象类型。
2. 编码核对：源元数据表 sg_con_pwrgrid_b 中“北京电网”ID=0101110000（LEVEL=1003，PARENT_ID=0101990101）；指标字典 SG_SYS_MEAS_B 中 OBJ_ID=0101 下“电网发电有功”MEAS_ID=11012001（MEAS_TYPE=2001）、“电网频率”MEAS_ID=00001001（MEAS_TYPE=1001）。
3. 原始取数成功：发电有功经 ConMeasureHis.PwrgridConMeasure（interval=1、timeSpace=1、dataType=0）返回1条记录，time=1609776000000（即2021-01-05 00:00:00+08:00），value=7598.187，isNull=1，collectTime=2021-01-05 00:07:53；秒级频率经 DevMeasureHis.PwrgridFMeasure（interval=101、timeSpace=1）返回60条秒级记录，时间覆盖00:00:00至00:59:59，value区间约49.9988–50.029，全部isNull=1，collectTime均为2021-01-05 00:03:17。两次请求 source_access.status=succeeded，未使用缓存。
4. 源特征值：CalculateConMeasHis.PwrgridCalConMeas（不传interval/timeSpace）对发电有功返回1条日桶记录（create_time=2021-01-05，average=7885.1836，max_value=9294.381@18:11，min_value=7063.8047@07:17，integral_power=189244.4）；对频率返回0条记录（no_records）。
5. 可用性判断：量测MCP在本应用路径上可用——服务发现、源元数据检索、原始量测与源特征值调用均成功返回。未接入对象目录（如CSV未登记某对象）不等于对应方法不存在；本次未取样的方法仅声明“已发现且callable”，不声称其有数或连通。

## 依据与局限

依据：服务与方法清单及constraints来自 discover_measurement_services（live_provider，measurement_availability_verified=false，即发现阶段未验证有数）；对象与指标编码来自 list_source_tables 与 query_source_metadata 的CSV元数据快照（metadata_only，字典存在不等于时段有数）；数值全部来自 query_measurement_history 本次源原生返回，source_access 仅描述本次请求。
局限：
- 单位：源接口未提供单位（gaps: source_unit_not_provided），发电有功与频率数值均按源原值呈现，未换算、未推断为MW/Hz等具体单位。
- isNull 语义按源契约：isNull=1 表示有效、0 表示缺测；本次记录均为1，零值不等于缺测。
- 时间：发电有功仅1条分钟记录，collectTime（00:07:53）晚于数据时标（00:00:00），说明采集入库存在延迟；不能据此认定该分钟窗口内其他采样点缺失或为零。
- 秒级频率不进入网关分钟重采样与统计缓存，本次未对其做任何窗口统计；仅报告首末值差0.0273（同一序列首末点相减，非统计量）。
- 源特征值为源预计算桶口径（日桶），不等于按请求一分钟窗口重算，未与原始值混用或互相校验为同一口径。
- 频率特征值返回 no_records，属该源特征接口未返回记录，不解释为零值或源中无频率量测（原始秒级频率已成功取到）。
- 本次仅核查北京电网单一对象、单一时段，结论不推广至其他对象、其他时段或其他机构数据源；dataSourceId=0021110000 为调用方指定，网关不声称实际选中机构。
- 未取样的方法仅声明发现，未验证其数据可用性。

## 来源记录

e0001, e0002, e0003, e0004, e0006, e0007, e0008, e0009, e0010, e0011
