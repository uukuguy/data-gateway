# 业务补表与模型列表验收 — 2026-10-26

## 当前收口结果

计划内补导共35表、1,630,852行：首批30表后，复核补入5张运行统计表135行。最终快照runtime/sqlite/full-20261026-business-v2共1,082表、300,709,251行。额外5表同样经源端COUNT、全文件哈希、导入及实际MCP全部行查询核对。两储能扩展表及SG_CON_PWRGRID_S_SECTION未在主模式找到，SG_CON_CPSMCASE_B源端仍为0行。

线路及两类变压器参数ID全部能关联已有设备；发电机参数有415条未匹配，见reference-audit.json。新增数据保持原义，旧版三表权威性与各项参数语义未因补导自动核准。

模型列表在浏览器真实执行显示完整7行，表高363px，无表内纵向截断；见model-list.png及ui-checks.json。最终快照上的模型列表约5ms，3039字节。主机开发固定127.0.0.1，容器通用host.docker.internal；部署显式使用固定IP。

用户指定后续主线：研发网连通时达梦为主，SQLite辅助诊断及断网开发；本地达梦基本验证后向研发服务器部署默认达梦离线包，SQLite未稳定前不部署到研发服务器。

## 首批30表过程证据

- 30张独立补表：26项优先候选、3张旧版待核准表、1张空控制区关系表；实际1,630,717行，38片，压缩39,610,638字节。
- 源端逐表COUNT(*)与实际导出行数一致；本地全文件SHA256、分片清单、逐片抽样解码通过。导入时全部JSON行解析并核对计数。
- SG_ORG_DCC_B仅导出ID、NAME、NAME_ABBREVIATION、COMPANY_ID、LEVEL、PARENT_ID、DISPINDEX、HISTORICAL八列；其余列不导出。表标记explicit_business_columns，不冒称整表列完整。
- 补充SQLite独立完成；与完整旧快照合入新版本full-20261026-business，共1,077表、300,709,116行。合并检查源快照双库身份、冲突表拒绝及全部补表实际计数；旧快照独立保留。未重新声称对旧130GB数据全量哈希或逐行复查，不声称全库同一时点事务快照。
- 新快照已供开发服务使用。实际HTTP MCP逐表查询30张补表通过；当前发布50工具。
- 默认模型发现7项，实际约6ms、3,039字节。返回标识、名称、覆盖、默认电压/profile、准备度、数据源/快照、SDK基线及后续操作；不逐项扫描和构建。detail=true保留完整信息。
- 华北模型检查约35.4秒：topology准备度通过，missing_tables为空；实际电气参数/状态/工况等仍有缺口，严格潮流仍未就绪。列表查询不执行此检查。
- 全回归343项通过；其后本机固定地址调整的3项针对性测试通过。Java导出器字段投影及格式测试通过。

## 当前连接

本机源码开发固定http://127.0.0.1:18001/mcp，工作台18787；本机容器通用http://host.docker.internal:18001/mcp已从本网关自身容器验证认证。网络切换不再改开发发布地址。服务器部署显式传固定IP或域名。

认证文件在runtime中，文档不包含令牌。runtime/data-gateway-dev-mcp-connection.json为本机；runtime/data-gateway-dev-container-mcp-connection.json为容器；原runtime/capstone/capstone-mcp-connection.json同步容器入口。只修改网关自身项目及部署。

## 数据位置与复现

- 远端：dmdba@192.168.72.63:/home/dmdba/gateway-business-20261026/。
- 本地导出：runtime/exports/dameng-business-20261026/，含源结构、当前计数、投影配置与导出分片。
- 补充快照：runtime/sqlite/business-supplement-20261026/。
- 新完整快照：runtime/sqlite/full-20261026-business/。
- 原完整快照：runtime/sqlite/full-20261024/，仍供旧离线部署使用。
- 离线验证：`.venv/bin/python scripts/verify_dameng_export.py runtime/exports/dameng-business-20261026`。
- 新快照构建：先用build_sqlite_snapshot.py构建补充快照，再用extend_sqlite_snapshot.py --base <原快照> --supplement <补充快照> --output <全新目录>；输出目录不可已有，拒绝重叠表。

## 剩余边界

- SG_DEV_SHUNTCAPACITOR_P、SG_DEV_SHUNTREACTOR_P、SG_CON_SECTION_P_LIMIT按源原样保留；有效定义/权威版本仍待核准，不能仅因有数自动提升业务可信度。
- SG_CON_CONTROLAREA_R_ACLINE当前真实空表；SG_CON_ESUNIT_B_EXTEND、SG_CON_ES_B_EXTEND未在当前主模式找到。
- 断面成员和限额已可经通用MCP/SQL访问；get_section_definition专用适配尚未消费新增表。
- 华北检查仍有状态、工况、边界等值、设备映射及参数无效等问题。补表不等于真实模型就绪；变位事件不等于任意时点基准状态。
- 未修改Capstone项目；未声称应用已刷新工具列表或完成自主业务验收；旧离线包未包含本次代码和快照更新。

机器证据：[report.json](report.json)、[snapshot-checks.json](snapshot-checks.json)。

后续达梦双驱动及部署验收独立记录，不因补导收口关闭P01/P04/P06。
