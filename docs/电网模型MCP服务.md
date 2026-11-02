# 电网模型 MCP 服务

## 简洁模型列表（2026-10-26）

用户问“数据网关上有哪些电网模型？”时只调用一次`discover_network_models({})`，即可返回国网范围、华北、华东、华中、东北、西北、西南七项名称和scope_id，供后续选择。默认提供每项的覆盖区域、选择profile、电压门槛和未检查准备度，以及共用数据来源、快照时间口径、规则版本/暂定状态、格式与用途，方便用户判断下一步。只读取轻量规则文件，不读取业务表、不检查SDK、不进行准备度核查或构建，不返回完整场景schema、成员源编码明细及详细建模规则。`count=7`、`listing_complete=true`表示登记范围列表完整，不表示已存在七份计算就绪产物。

只列清单无需继续调用inspect/build。用户选择范围并要求操作后，按next_actions调用相应工具；要求规则、场景schema、SDK安装信息时才用`discover_network_models({"detail":true})`。默认formats中的version是配置基线，installation_verified=false，本次没有检查SDK。已生成包、真实参数和计算用途准备度仍按inspect/job/artifact的实际结果核验。

本轮实际连接问题与列表复杂度分开处理：截图应用侧报告Tool not found及拒绝无载荷，不等于网关已接到同一次请求。网关当前交付JSON可通过认证初始化、tools/list和模型列表调用；客户端应加载当前文件并刷新工具发现。未修改应用项目。


## 当前接入基线与演示模式（2026-10-25更新）

共同版本：pandapower **3.4.0**、PyPSA **1.3.0**。两者分别要求pandas2/3，采用独立锁定环境；`make model-engines`安装主环境及engines/pypsa环境。可用DATA_GATEWAY_PYPSA_PYTHON指定隔离环境解释器。产物manifest返回实际引擎版本；旧版本引用保留历史意义，新构建不会命中旧引擎缓存。以下旧阶段版本/拓扑说明以本节及最新manifest为准。

`build_network_model`新增显式`purpose="demo_power_flow"`，目标是初期演示计算流程。`topology`仍默认仅拓扑，严格`power_flow`仍拒绝真实输入不完整的情况。

```json
{"scope_id":"north","target_format":"pandapower","purpose":"demo_power_flow"}
```

PyPSA只需将target_format改为pypsa。轮询/说明/分块下载流程相同。演示包附demo-assumptions.json，包含版本化配置、逐项假设、排除原因、源节点映射和真实数据缺口；source-model.json保留完整来源。quality的power_flow_ready=true只指所声明演示工况可执行，必须同时保留demo_only=true、real_power_flow_ready=false。工具响应仍为partial以提示这些边界。

演示规则在config/business/model-demo.json：同电压开关假设闭合、接地刀闸假设打开；缺失参数用明确演示阻抗/容量；三绕组使用显式人工星形及臂参数，不冒称由实测参数推导；每个有支路电气岛配置合成低负荷及平衡源。没有支路的孤立源节点单独排除并列出，不按前N个节点截断；原始拓扑与展示视图保留。未映射设备和其他源缺口独立报告。

网关不提供求解服务。验收客户端下载文件后使用对应SDK执行AC潮流和线性OPF；业务求解由capstone完成。当前不声称交流OPF、安全约束优化或实际运行结果已验证。成本与容量均可能为演示假设。

源适配已补SG_DEV_DIS_B/SG_DEV_GROUNDDIS_B及可用的SG_DEV_ACLINE_P、SG_DEV_PWRTRANSFM_P_EXTEND、SG_DEV_PWRTRANSFM_P_THRWINDING读取路径。当前本地后三表仍缺；一次远端连接探测失败，未重复探测或填造源记录。

## 可选拓扑展示视图

`get_network_topology_view`独立于模型构建。默认不传level返回未分层的设备/源节点视图；只有显式请求才按region/station/equipment组织。

```json
{"scope_id":"north","level":"region","voltage_min_kv":330,"limit":200}
```

region返回厂站、源站间线路和边界；每个可展开元素给出expand参数。station要求selected_object_id="station:<源ID>"，返回电压层、设备及对外连接；equipment按返回的稳定ID取得源节点、开关、端子和回路。节点/边分别用node_offset、edge_offset分页，带expected_view_ref保证同一源/选取版本；读完next_node_offset/next_edge_offset才是完整图。节点和边总量明确，边的端点可能在其他页。

同一源元件ID跨视图保持稳定；分组只是显示关系，electrical_equivalence_performed=false。此API不改变pandapower/PyPSA模型，不强迫应用分层展示。两份完整源视图以内存LRU复用，源/规则/区域/电压/选中厂站变化会更换缓存键。


## 模型用途与接口

- `topology`：默认源节点拓扑；未知参数保留，禁止当作可计算输入。
- `power_flow`：严格真实模型；当前真实状态、参数与工况仍未完整，拒绝并报告缺口。
- `demo_power_flow`：显式演示场景；提供可执行输入与逐项假设，不代表真实运行工况。

七范围为国网全网、华北、华东、华中、东北、西北、西南。默认全网500kV、区域330kV来自可编辑工程规则，不是全电压完整模型或电气等值。未知历史时点不猜。

模型接口：discover_network_models→inspect_network_model→build_network_model→get_network_model_job→get_network_model_artifact→read_network_model_artifact。任务succeeded只表示交付包生成完成，应继续核对quality、引擎版本和用途。下载按next_offset取完base64片段，核对完整SHA256，解包后用对应SDK加载，不依赖共享文件系统。

## 缓存和运行

模型缓存与统计缓存分离，包含源文件身份、规则、SDK版本、演示配置、范围及用途。生成中目录与正式产物分离，原子发布；容量/过期采用LRU，默认2GB/7天。每个缓存目录部署一个构建服务。单工作线程，最多4项待完成任务；中断任务在恢复时标失败，可重试。

SQLite与达梦共用模型提取及构建路径。按D30，跨表事务一致性作为高级功能，不作为当前低频更新环境的前置条件；每次记录读取时间并固定内容。当前离线环境完成SQLite实测，达梦在线模型新增路径仍待联网复测。

## 验收入口与限制

`make network-models-validate`检查拓扑获取；演示模式使用：

```sh
uv run --extra models python scripts/validate_network_models.py --purpose demo_power_flow --output docs/validation/model-demo-2026-10-25
uv run --extra models python scripts/validate_topology_views.py
```

验证客户端负责实际计算，不给网关添加求解API。最新证据分别在validation/model-demo-2026-10-25与validation/topology-views-2026-10-25。另一实体机、capstone自主消费与新版双架构离线包须单独验收，不以本机验证替代。严格真实模型仍未完成。

## 自定义场景、参数转换和动态准备度

`inspect_network_model`与`build_network_model`均接受可选`scenario`，仅用于`power_flow`或`demo_power_flow`。不传scenario时，演示用途保留既有低负荷场景。传入时**完整替换全部注入**，不会混入默认负荷和平衡源。

```json
{
  "scope_id": "north",
  "target_format": "pandapower",
  "purpose": "demo_power_flow",
  "scenario": {
    "name": "capstone-case-001",
    "loads": [{"id": "case-load-1", "node_id": "实际源节点ID", "p_mw": 2, "q_mvar": 0.3}],
    "generators": [{"id": "case-slack-1", "node_id": "实际源节点ID", "control": "Slack", "p_mw": 0, "q_mvar": 0, "vm_pu": 1.01, "p_min_mw": 0, "p_max_mw": 20, "q_min_mvar": -10, "q_max_mvar": 10, "cost": 1}],
    "switches": [{"id": "实际开关ID", "closed": false}],
    "equipment": [{"id": "实际线路或变压器ID", "in_service": true}],
    "transformers": [{"id": "实际变压器ID", "tap_ratio": 1.0}]
  }
}
```

以上ID为占位说明，须用拓扑/模型包中的源ID替换；全区域通常有多个电气岛，每个带电岛必须显式提供一个Slack。不能只给一个负荷节点就预期其它岛获得隐式平衡源。`node_id`使用源连接节点ID；网关按开关状态归并后解析。设备身份字段保留；未知/重复ID、非有限数值、反向上下限、母线电压设定冲突、闭合接地刀闸等输入会拒绝。`loads`/`generators`可用`in_service=false`停用该场景条目。每类数组上限100000；完整结构可查discover返回的scenario_schema或实际MCP schema。

机组control支持PQ、PV、Slack；正负号沿SDK约定：负荷正值为消耗、机组正值为注入，单位MW/Mvar。非Slack的P按固定场景保存；pandapower使用controllable=false，PyPSA 1.3.0的p_set会同时固定优化出力。Capstone进行再调度时应自行设置pandapower可控标记，并清除PyPSA的p_set；原始出力、无功上下限仍保存在场景侧文件及PyPSA gateway_*字段中。PyPSA线性优化不处理无功约束；这些字段不能解释成已执行的无功约束。`vm_pu`用于PV/Slack，Slack P/Q由求解器平衡。成本为客户端统一货币单位/MWh，网关不推断币种。

开关状态未提供时：严格模式报告缺失；演示模式保留逐项声明的开关假设。变压器`tap_ratio`是相对额定变比的乘数（两绕组高压侧；三绕组高压臂），不是档位号。各侧独立调压、相移调压及不明试验基准须另行提供核准语义，不能把这些值塞进当前参数冒充已覆盖。

源参数转换已实现：

- 线路R/X按全线Ω，LENGTH按km；`C_UF`明确全线μF→pandapower nF/km、PyPSA S；`IMAXLONG` A→长期MVA限额。`B`只有μF单位而未明确全线/每公里时，报告capacitance_semantics_unverified，不猜测。
- 变压器短路阻抗%和损耗MW/kW→自身额定MVA基准R/X；同一损耗的MW/kW字段冲突会拒绝。空载损耗/电流→励磁支路；额定绕组电压、可解析联结组钟点数→变比/相移。
- 三绕组采用明确共同容量基准的高中/高低/中低试验值转星形支路，记录推导来源；各绕组额定容量不等而试验基准未知时保留缺口，不按最小容量猜测。负电阻/非正电抗的星形结果拒绝。演示模式才可改用显式人工参数。
- 已知线路数值也会写入禁用的topology产物；补齐参数本身不会静默启用设备。

转换依据来自项目源字段元数据，并按[PyPSA变压器定义](https://docs.pypsa.org/stable/user-guide/components/transformers/)及[pandapower变压器参数说明](https://pandapower.readthedocs.io/en/v2.13.1/elements/trafo.html)核对物理量；原生验证实际使用3.4.0/1.3.0锁定SDK，不依赖网页最新版本。

质量报告新增`readiness.topology/ac_power_flow/linear_opf`和逐项`checks`。检查状态为pass、missing、invalid、not_applicable、not_implemented；缺失明细预览至多50条，完整参数转换报告在source-model.json。严格请求仅在交流潮流输入检查通过后交付；缺热限额可能AC已就绪而linear_opf未就绪，必须分别检查。无功约束优化、AC OPF及安全约束优化不在已验证范围。

`real_power_flow_ready=true`指该选择范围内无演示默认值的源参数＋客户端工况可作为潮流输入；**不证明工况来自实测、不保证数值收敛，也不表示完整区域模型**。`operating_scenario_verified=false`及`regional_model_complete=false`明确保留。区域外部等值/交换功率、源表或连接缺失、设备映射未覆盖时严格检查仍会阻止交付。实库当前仍缺参数表/状态，正向严格验证采用明确标记的合成测试数据。

场景内容随源、SDK、规则和adapter版本进入缓存指纹。演示包继续附demo-assumptions.json；严格计算包附scenario-inputs.json。二者均保留原始客户端场景和解析后的注入；source-model.json保留转换值、源字段和缺口。无历史状态重建，model_time仍不支持。

源`SYS_FLAG=1`的线路/变压器按作废设备排除；客户端不能显式把它们启用。系统容量/频率等数值建模设置沿用版本化profile，并纳入严格计算和演示模型缓存指纹；它们不是设备实测值。线路采用不计绝缘泄漏电导的正序模型，网关不承诺零序/故障计算。


## 版本化电气结构与结果映射（2026-10-26）

本机联调发布20261026-05增加`open_network_model_view`、`read_network_model_view`；有缓存配置的SQLite服务实际52工具。旧get_network_topology_view保留，station仍是设备分组，不能代替设备接线。

调用顺序：

1. discover_network_models取得`model_ref`（如grid:north）和electrical_views能力说明。
2. open_network_model_view(model_ref)默认使用source_node_breaker；首次返回preparing和preparation_ref。按get_network_model_job查询，成功后用job.view_ref读取，或再次open（不重复传refresh_source=true）。
3. read_network_model_view(view_ref,stream="groups")取得站点；以parent_view_ref、expected_model_revision和站点id作为target打开局部视图。
4. 分别读取devices、ports、connectivity_nodes、connections、device_relations、boundaries和issues，沿各自next_cursor读完。role未知保留null；绕组归属不作为导通边；未加载记录不是源缺失。
5. 计算模型仍经build/job/artifact/read交付。build可以传expected_model_revision绑定共同基线；不匹配明确失败。包内element-map.json保留实际引擎表名、类型化索引、源对象/端口映射、场景新增对象及内部节点身份。
6. 计算结构用open_network_model_view(representation="calculation_bus_branch",artifact_ref=...)。要求带映射且输入准备度通过的产物；demo_only仍表示演示假设。布局、结果保存与着色由应用完成。

源数据库内容默认复用至显式refresh_source或缓存过期；refresh_source在open根请求/build中触发新的来源捕获批次。捕获内容不变时model_revision可以相同；capture描述原冻结读取，last_source_read描述最近一次实际读取。事务一致性与量测同一时刻均不因冻结而成立。

当前分区支持站点和设备；独立电压层/间隔分区、通用新增模型适配器及高频源强一致读属于后续能力。源视图无SDK依赖，计算结构依赖已生成的产物；不存在网关绘图或求解接口。

契约：[给Capstone的回复](superpowers/specs/2026-10-26-purpose-grid-model-capstone-response.md)。机器schema：[electrical-view/1](api/gateway-electrical-view-v1.schema.json)。实测：[电气结构验收](validation/electrical-views-2026-10-26/README.md)。

## 组合范围与分层电气数据

当前10模型入口：六区域、国网、北三区、南三区、三华。默认v1；显式view_schema=gateway-electrical-view/2获取源模型summary_nodes/summary_edges，以expand_target及父版本继续下钻或读取摘要边的实际线路。新层级不改变选择筛选，不做电气等值。计算产物表示继续使用v1。

完整接入参数、错误与结果映射约定见[Capstone分层接入契约](superpowers/specs/2026-10-26-capstone-multilevel-grid-integration.md)。

## 模型显示名称

`discover_network_models.data.electrical_views.source_grid_models[]` 和 `open_network_model_view.data` 提供 `name`，供客户端显示模型名称。源电网名称取自 `SG_CON_PWRGRID_B.NAME`，解析后保存到本地范围目录；旧目录通过精确ID查询补齐，不触发模型重建。源不可用且名称尚未保存时返回 `null`，不把内部编号当名称。

例如 `grid:source-grid:0101110000` 的名称为“北京电网”。客户端应显示 `name`，将 `model_ref` 保留在来源与版本详情，不维护编号到名称的固定映射。此字段不改变模型身份、版本或准备度。
