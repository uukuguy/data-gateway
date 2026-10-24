# 业务服务补齐实施计划

用户已批准整体设计并要求继续补充、汇报完成及缺口。本轮沿用单一DatabaseBackend、显式业务映射和有界查询，原地执行，不改旧部署。

## 1. 区域资源与类型

修改resource_services.py/server.py/service.py：资源类型扩展到火电、水电、核电、煤电、燃气、抽蓄、光热、新能源；新增discover_power_resource_types。list_power_resources增加scope和expected_scope_ref，复用RegionMembers固化根/成员校验，按电厂CONNECTIVE_PG_ID精确关联，查询在数据库分页，避免应用逐个筛选。参数化SQL，表/列只能来自内部白名单。类型之间可重叠，不加总。先测区域排除、分页、scope_ref变化和缺表。

## 2. 窗口覆盖

在共享series扫描中补独立来源的唯一时间点、重复数、缺失/无效点、预期采样数及最长缺口；不跨来源补齐。ObjectMetrics.sources沿用同一metric_ref校验和样本预算。先测源重复不能抬高覆盖率、空值与缺测分离、非对齐窗口、缺年表。

## 3. 计划与通道

transfer_plans.py按源SG_META_OBJECT/SG_SYS_MEAS_B/SG_DIC_MEASTYPE核准类型名称与单位，方向只按SG_META_PROPERTY_DIC声明解码；保留时段边界未知、CASE表空的缺口。新增get_transfer_route_paths：通道→PATH→GROUP→联络线引用，分页路径、成员超限明确失败；不称电气完整路径。先测跨源拒绝、多路径、不解析未知码、单位和版本分离。

## 4. 断面依赖及验证

记录SG_CON_SECTION_R_CONSTITUTE及限额表在快照中缺失；查现有导出审计文件判定源扫描情况，不能把元数据存在当源有数据。在线报告加入资源区域查询、覆盖统计、计划单位及路径链。运行unittest全量和真实HTTP MCP，更新schema、八类完成/缺口矩阵及状态文件。旧镜像/包/capstone不改动。

## 验收结果

四项已执行，另补停电重叠与源占位名称质量标记。232项测试、完整SQLite HTTP MCP、compileall与diff检查通过；35工具schema更新。真实证据和未实现项见docs/业务服务完成情况与缺口.md；没有将源缺表或未核准语义算为完成。
