# Live Session Checkpoint

本轮Git整理：实现基线已提交为bd00b9e，279项回归通过；设计与验收证据已整理。恢复时先查git status和最近提交；运行凭据/数据库继续留在忽略的runtime与.cache。

2026-10-25。最新用户指出截图中SQLite后端仍能选择discover_measurement_services却报provider disabled，并追问“是后端没隔离清楚？”。已确认并完成服务端发布规则修复，部署和验收均通过。

## 当前网络实例

make workbench-database/network-serve监督scripts/serve_network.py，默认HTTP、0.0.0.0。MCP http://192.168.8.3:18001/mcp；工作台 http://192.168.8.3:18787。监督PID2555、网关2556、工作台2557；以runtime/network-gateway/status.json为准，恢复先检查端口/PID。connection.json含Bearer(0600，勿输出)，日志同目录。旧18000容器仍历史服务，旧双架构离线包16工具未升级。

工作台内部使用127.0.0.1:18001 HTTP，页面显示PUBLIC_URL。stdio仅显式研发（make workbench-stdio，回环18789）；默认CLI/Compose/启动脚本均已网络化。源码SQLite外置只读，镜像不含约139GB业务库。

## 关键修复：后端发布规则

src/data_gateway/tool_profiles.py为唯一发布规则：按数据后端、总线提供者、元数据、量测映射及预登记目录配置决定工具。server.py通过publish_tool在注册阶段过滤；discover_data_capabilities直接返回相同published_tools/unpublished_tools。当前SQLite41项、EPRI15项、本地合成全目录9项。禁止用历史51工具数量当完成度。

SQLite移除4总线协议入口：discover_measurement_services/query_measurement_history/query_source_series/query_source_statistics；并移除未配置预登记目录的find_operation_data/get_operation_series/get_operation_statistics/query_operation_records/get_network_snapshot/search_operation_documents。内部统计引擎仍共用，数据库业务无损。总线+CSV元数据可发布旧桥接；总线+SQL元数据不发布尚不支持的桥接，但可使用原生DTO接口。

预登记数据API作为一个通用契约族：配置目录时保留，包括明确unavailable的占位声明用于缺口诊断；未配置目录则整族不发布。仅有数据库元数据时，不发布业务数据库气象/事件/计划/量测查询；服务目录published_tools明确，不可用域标not_configured，只有指标定义标metadata_only。不要靠UI遮挡代替服务端规则。

LocalMCPClient.discover按实际列表选择业务目录、语义目录、总线发现或预登记目录；不再固定find_operation_data。workbench.discover附能力说明；页面显示SQLite等后端标签，旧工具请求预检400，能力刷新时若旧工具已移除则清除旧结果并提示重新验证。原生disabled发现直接API返回unavailable及正确替代入口，非MCP错误。

## 服务和参数UI

保留18对象、6量测映射、八类有界业务实现、语义探索6工具、反向关系、逐日覆盖报告及持久化证据索引、多指标时间桶。单DatabaseBackend双驱动SQLite/Dameng，没有两套业务实现。

工作台assets/workbench.html四区；workbench-parameters.js提供对象/指标/区域/资源/通道/表字段/来源/统计项选择、实际历史日期、查询构建和batch查询，不需手填引用。对象/指标支持关键词候选搜索，不自动选；窗口/指标/表变化清理旧依赖。原生动态DTO、复杂SQL结构仍高级JSON。/analysis保留旧分析页；案例与证据runtime/workbench。

## 验证

279项回归通过（25.045秒），包括后端配置矩阵、注册与capabilities一致、原生/SQL合同隔离、客户端发现和重启端口检查。TIME_WAIT被误判占用已修正为SO_REUSEADDR，活动监听仍拒绝。

真实LAN HTTP41工具、Bearer、6061.34MW等5点与工作台代理一致；完整业务HTTP回归通过。浏览器验证后端标签、无10项错误入口、旧请求400、刷新清除旧报错、375/768/1440无溢出且零脚本异常，选择式曲线仍成功。证据docs/validation/backend-isolation-2026-10-25/；schema两份已刷新。未访问远端达梦，未另一实体机/真实capstone自主验收。

运行uv run python -m unittest discover -s tests -q；uv run python scripts/validate_network_gateway.py；make business-services-validate。不要用系统pytest。工作树累计大量历史未提交内容，不回滚、不全量误提交。

## 边界

模型冻结在厂站线路连接/可编辑规则，无pandapower/PyPSA导出。国网/六区组合规则已固化。气象站时序缺字段、事件目录缺部分设备/馈线、电量STAT_TYPE无可靠单位绑定、断面成员限额/DCC待补导；缺失不猜。全库自动索引调度及所有表族专用解码未全实现，语义探索可通用访问。完整快照1047表/299078399行导入已结束，无需反复联网。凭据勿输出。
