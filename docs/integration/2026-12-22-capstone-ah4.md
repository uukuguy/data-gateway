# Capstone 接入 SGAI-AH4 · 网关 r39

本机联调使用已绑定会话的网关，MCP 地址为 http://127.0.0.1:18001/mcp。刷新该网关的工具目录和输入 schema，避免沿用 r38 的三种类型。不要写死本机地址。三区试用尚未更新。仅当网关发布 station_equivalent 能力时显示多站等值入口。

## 查找与打开

调用 list_national_grid_cases，首次请求可省略 grid 来发现已挂载的多站算例。

```json
{"case_kind":"station_equivalent","grid":"SGAI-AH4","page_index":1,"page_size":50}
```

返回 national-grid-products/1，按 next_page 继续查询。当前有 50 + 10 项，对应一个四站网架的 60 个历史分钟。用 series_code、series_version 分组，按 observation_time 展示北京时间。reference_case=true 对应 12:38，不能默认取第一页第一条。以 case_id 区分时刻。preview.stations 是站名列表，buses、lines、voltage_kv、boundaries 分别为 4、6、500、27。旧的单线 ends 和 node_ids 校验仅适用于 branch。

调用 get_national_grid_case。用户只说“打开 SGAI-AH4”时可以仅传 grid。面板复现指定分钟时，把选中行的 case_id 传给 expected_case_id，保留相同的网关、类型和时刻。

```json
{"case_kind":"station_equivalent","grid":"SGAI-AH4","history_at":"2026-12-18T12:38:00+08:00","engine":"pandapower","purpose":"open"}
```

允许打开拓扑和交流潮流。analysis=station_equivalent_ac_replay，power_flow_ready=true，real_power_flow_ready=false，demo_only=false。显示“多站等值实验”，禁止宣称完整省网历史运行方式。当前不支持 PyPSA、输电断面成员复算或生产安全结论。

## 客户端调整清单

1. 在 grid_case_catalog.py 增加 station_equivalent 和 preview 投影，保留系列、版本、参考分钟与限制说明。在 grid_case_execution.py 和前端请求校验中放行该类型的 pandapower 交流潮流。更新共享策略生成源并重新生成两端策略及测试。
2. 在 GridCaseWorkspace.tsx、gridCasePolicy.ts 和 threadHttpTransport.ts 同步类型、过滤及引擎选择。继续通过 GatewayModelArtifactBroker 和 model.artifact.import 导入，allow_demo=false，再执行 analysis.powerflow.ac.run。保留 artifact_ref、model_revision、selection_ref、source_snapshot_ref、scenario_revision 和结果身份，切换网关或分钟时清除旧的着色和授权。
3. 使用 calculation_view.element_map 的 38 个映射，包含 4 个站级等值节点、6 条独立线路、27 条等值注入和 1 个平衡源。双回线按元件键区分。review 是网关基准复算，和用户修改后的本次结果分开展示。参考站额外平衡功率、模型内部线路损耗、量测偏差是三个不同指标。
4. 品牌图、PDF 和网架图目前随离线包提供。网关未提供说明书下载接口。若客户端展示静态说明，需与系列版本匹配，不向远程用户发送本机文件路径。

## 联调验收

本机 r39 已用实际 MCP 请求和 Capstone 现有导入器、仿真引擎验证。12:38 与 12:59 均收敛，六条内部线路有功损耗分别约为 19.699 和 19.832 MW。面板还需验证分页、默认参考分钟、同小时切换、错误 ID 拒绝、旧网关能力降级，以及切换会话后不得复用其他网关的结果。参考[系列设计](../design/国调品牌网架算例集.md)。
