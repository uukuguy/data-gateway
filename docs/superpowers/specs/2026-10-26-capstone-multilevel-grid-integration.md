# Capstone 分层电网数据接入契约

本契约由 data-gateway 提供；Capstone 自行绘图、布局、求解及叠加分析结果。

## 发现与兼容

调用 `discover_network_models({})` 获取10个模型入口：国网、六区域、北三区、南三区、三华。使用返回的model_ref，不按名称拼接未登记对象。`electrical_views.view_schemas` 声明支持版本；`v2` 声明适用representation、targets和新增流。

默认仍是 `gateway-electrical-view/1`。v2 显式选择，仅适用于 `source_node_breaker`。`calculation_bus_branch` 继续使用 v1，且必须绑定已就绪产物。旧调用不需要修改。

## 打开组合模型

```json
{"model_ref":"grid:three_hua","representation":"source_node_breaker","view_schema":"gateway-electrical-view/2"}
```

调用工具为 `open_network_model_view`。返回 `state=preparing` 时，按 `preparation_ref` 调用 `get_network_model_job`。等任务成功后，再使用相同参数open（不要反复传refresh_source=true）。任务失败时显示实际error，不展示半成品。

根manifest提供view_ref、model_revision、source_snapshot_ref、selection_ref、capture、overview_coverage和各流记录数。保留这些版本信息；capabilities中的support不代表数据已准备或可计算。

## 读取概览与下钻

1. 用 `read_network_model_view(view_ref, stream="summary_nodes")` 和 `stream="summary_edges"` 读取两类概览记录。各流独立沿next_cursor分页，直到null；首次只返回一页不能声称概览完整。
2. summary node 的 `group_kind` 为 grid、station、external_or_unresolved 或 unresolved。grid展示真实目录名称，不推断省/地级等级。外部端点的expand_target为null，应用不可假装可展开。
3. summary edge 的source_id和target_id引用同一视图summary_nodes中的id；relation_kind固定为source_ac_line_station_endpoints。它依据源线路START_ST_ID/END_ST_ID，不证明开关状态或实际电气连通。
4. 用户展开节点或摘要边时，调用open，携带原model_ref、parent_view_ref、expected_model_revision，以及记录的expand_target作为target。省略view_schema、selection_profile、boundary_policy，继承父视图；不重新取源。
5. grid子视图继续读summary_nodes/summary_edges。station/device子视图读取devices、ports、connectivity_nodes、connections、device_relations、groups、boundaries、issues，绘制真实设备接线。
6. 摘要边的子视图读取devices，得到该边全部实际线路（分页）。member_count与其线路数量一致，id用于关联计算结果。每条线路保留source_endpoints.start_station_id/end_station_id；源字段顺序不是实际功率方向。多条线路的id不会在同层不同摘要边重复。

下钻调用示意（这些引用必须使用刚返回的实际值）：

```json
{
  "model_ref":"grid:three_hua",
  "parent_view_ref":"返回的父view_ref",
  "expected_model_revision":"返回的model_revision",
  "target":"返回的expand_target"
}
```

展开华北等区域时仍使用父模型的model_ref（例如grid:three_hua），不要换成独立grid:north；source_ref/object_ref是源对象身份，不能直接当model_ref。

同版子视图具有相同model_revision/source_snapshot_ref/selection_ref。实际view_ref不同；游标绑定view_ref与stream，不可混用。过期或超出索引容量会明确报错，应用应提示重开或缩小范围。

## 覆盖与结果叠加

组合和国网默认national候选筛选（500kV），六区域默认regional（330kV）。这是工程初值，不是完整模型或电气等值。根overview_coverage.source_selection给出实际采用规则；下钻继承它。若另开更低电压模型，必须明确切换版本和结果关联。

概览隐藏没有任何已选设备的厂站组，数量在omitted_empty_station_groups声明；原始groups仍可分页读取。目录空分组可保留，active_station_count为0。这里active_station_count仅指含已选设备的厂站数，不表示在运状态。源记录中的未知归属/外部端点明确保留；无源设备归属的对象进入unresolved节点。不支持的直流适配在coverage中显式声明。

摘要节点和边均electrical_equivalent=false；摘要边electrical_connectivity_verified=false。v2不输出伪阻抗、伪容量或坐标。capstone自行安排空间布局、图标和颜色。

模型包element-map.json用于将实际引擎元素映射到源设备；先校验model_revision/selection_ref及artifact/run身份。线路摘要结果由成员计算：负载率不求和，可取最高值并给出有结果成员数；区域间功率合计必须统一方向、同一运行、时刻、单位和测量侧。无结果显示未知，不能填零。

## 错误与能力边界

- revision_mismatch：父版本、schema、范围或选择不匹配，禁止继续叠加。
- invalid_target：不是父视图中可展开成员，不猜测引用。
- invalid_cursor：游标不属于当前视图/流。
- view_expired / view_budget_exceeded：重开或缩小范围，不能使用不完整数据冒充完整视图。
- v2 calculation_bus_branch请求返回unsupported_schema；计算视图使用v1。

目录关系、线路两端厂站声明、端口电气连接是三种不同证据。国网不等于全国；三华与南北三区有重叠，不能当成互斥分区或相加统计峰值。

源跨表事务一致性仍未验证，capture披露读取起止。当前固定读取结果供稳定分页；强一致快照列高级功能。

机器schema：`docs/api/gateway-electrical-view-v2.schema.json`；工具输入以tools/list为准。实际验证与发布证据：`docs/validation/multilevel-views-2026-10-26/`。

## 运行容量与已验证规模

本地SQLite实际验收覆盖北三区57324、南三区66073、三华87392、国网123395个已选设备；每个范围均验证摘要成员去重、局部连接闭包、目录/厂站/设备下钻及版本拒绝，不代表完成真实运行潮流计算。

首次准备实测约112～337秒，缓存命中后的open约0.1秒。应用应展示preparing并按任务状态轮询，不将MCP单次调用保持数分钟等待。

默认模型索引总容量2GB；国网源视图约1.7GB。打开其它大根模型可能淘汰旧根，TTL不是保留保证；局部成员索引也计入预算，超限明确返回view_budget_exceeded。应用优先沿当前父视图展开，处理view_expired时重新open并重新校验结果版本。这里是有限容量下的可用性边界，不默默截断结果。

## 本地接入位置

固定联调发布：runtime/integration/releases/20261026-09；MCP端口18001、工作台18787。沿用runtime/connections/local-integration.json及容器对应JSON中的认证与地址，应用重连刷新tools/list即可。当前52工具、10模型入口。远程本轮未更新，必须检查实际能力，不能假定支持v2。

最终固定09实际HTTP验证通过：北三区准备113.827秒，三华全新根157.939秒；同版下钻、成员线路去重、引用闭包、错误版本拒绝与JSON Schema校验通过。两范围优化前后的model_revision/source_snapshot_ref/selection_ref完全一致，源读取优化未改变捕获内容。证据见integration/report.json及delivery.json。
