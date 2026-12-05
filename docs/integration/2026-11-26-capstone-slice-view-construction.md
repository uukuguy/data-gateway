# Capstone 切片视图构建接入回传

适用范围为当前开发源码启用切片视图的网关。部署后，以目标连接的授权发布为准。

## 发现入口和版本

1. 通过渐进发现 v1 握手取得实例、`access_view_id` 和 `publication_revision`。
2. 从工具目录获取 `prepare_slice_view` 的 `tool_key` 与 `tool_contract_revision`，按需读取 `usage`。指南版本为 `slice-view-construction/1`。其他切片工具的用法指向同一指南。
3. 执行前读取该工具的精确 `input_schema`，运行已保存的视图前另读 `describe_slice_view` 的 `call_schema`。亦可通过 `describe_gateway_contract(tool_name="prepare_slice_view", section="usage")` 查询指导。
4. 以实例、授权视图、发布和工具契约修订作为缓存键。任一变化时重查当前发布。业务对象、映射和覆盖按当前授权实时获取。旧发布未声明指南时，将未声明约束标为未知。

## 能力与缺口

| 场景 | 当前开发能力 | 验收边界 |
|---|---|---|
| 讨论构建方案 | 读取目录、共享用法和 Schema。查询说明不创建视图。 | Capstone 仍需验收仅讨论时不调用试读或保存。 |
| 省网时序 | 固定指标与粒度映射。运行必填省网和时段。歧义时返回来源选项。 | 已用真实 SQLite 历史副本检查同一视图跨两省。跨省异码映射仍待补齐。可保存已确认的来源优先顺序。 |
| 记录切片 | 声明可变筛选。独立样本参数，记录续页绑定原参数和来源。 | 旧视图可省略已声明的可选参数。新视图要求样本时使用的声明参数齐全。 |
| 指导和副作用 | 省网方案支持草案续接。定义检查写短效验证引用，样本试读检查指定范围，保存持久化视图。 | 样本仅验证一个对象、窗口及来源。待试读定义不代表可读样本。 |
| 多源和覆盖 | 通过实际来源选择动作运行。来源归属不明时保留未知。 | 业务等价性、权威异码映射和回退认可需数据提供方确认。用户确认的候选顺序可通过 source_preferences 保存。 |

## 合成对话及调用片段

以下是接入样例的字段节选。引用使用每次真实回执的值。

- 用户问「统一视图能不能以省网为参数」。客户端读取 `prepare_slice_view` 的 `usage` 和 `run_slice_view` 的 `input_schema`。若声明中有 `provincial_series`，可解释固定指标和运行参数。网关本轮无创建操作。
- 用户接着要求「建两个试点并验证」。对于两个经确认的业务口径，分别调用 `prepare_slice_view`，入参示例为 `{"query":"各省网发受有功","provincial":true}`。返回 `data.stage=choose_sample_province`、目录 `lookup` 和 `continuation`。取得对象和指标后，以草案中返回的验证动作试读。若只检查定义，则调用 `check_definition` 动作。用户授权保存后，执行 `save_slice_view`，只提交 `validation_ref`。
- 运行片段为 `{"slice_view_id":"<view>","start_time":"2024-06-01T00:00:00+08:00","end_time":"2024-06-01T00:03:00+08:00","parameters":{"province_ref":{"source_instance":"<instance>","object_type":"grid","object_id":"<id>"}}}`。省略 `province_ref` 返回 `invalid_slice_parameters`。多个来源返回 `ambiguous_data_source`、`data.stage=choose_metric_source` 及 `next_actions`。选择动作保留对象、时段和视图。如用户明确确认可优先用哪些来源，在构建或验证中传有序的 `source_preferences`。运行每次按对象和窗口寻找第一个匹配项。全未匹配返回 `slice_preferred_source_unavailable`。带策略的视图不接受临时来源覆盖。
- 对无数据和超时，保留原工具回执中的状态、缺口和来源证据。验证回执外层可为 `slice_sample_unverified`，此时读取 `data.source_receipt` 区分实际原因。无持久视图访问权时返回 `view_storage_unavailable`。新授权视图或发布发生变化后，先核对指南和精确 Schema 再执行。

上述样例用于接入与合成验收。双发布联验和 Capstone 的连续指令验收尚未执行。

## 本机联调发布

本机联调已切换至 `20261126-guided-slice-views`，发布 64 个工具。Capstone 可通过原有连接刷新契约。主机使用 `http://127.0.0.1:18001/mcp`，容器使用 `http://host.docker.internal:18001/mcp`。

实际 HTTP MCP 已核对用法、输入 Schema、按确认来源试读 3 点和无匹配来源时的缺口。另在隔离状态目录验证已保存的同一视图对北京和江苏各返回 3 点，并拒绝临时来源覆盖。

## 省网时序续页

省网时序的 `run_slice_view` 可传 `page_minutes`，范围为 1 至 60。每页读取一个左闭右开时间窗。首窗按已确认策略、显式选择或唯一可见来源确定来源。续页保持相同省网、视图、来源和总窗口终点。客户端沿用 `data.next_page`，不重复附加筛选或时间参数。没有 `next_page` 表示已到请求终点，或当前调用因缺口而未签发续页。无匹配首窗来源时，可调整窗口或明确选择来源后重试。

本机联调已更新为 `20261126-guided-slice-time-pages`，保持原端点与 64 个工具。实际 HTTP MCP 已验证续页参数及指南可发现。隔离状态目录中用真实历史快照验证两页分别返回 2 点、1 点，重启后续页保持来源，修改分窗参数的续页请求被拒绝。

## 国调总线省网参数

当前连接发布国调量测工具时，可通过 `prepare_slice_view` 选择 `provider_id=epri-national-dispatch-bus`。按各省网的原生业务导航和量测发现回执确认绑定。发现单个电网量测绑定时，验证候选附带 `province_binding`。在用户确认各绑定的指标口径与粒度可复用后，将这些候选按省网业务名组成 `national_province_bindings`，并选择一个省网和一小时以内的窗口试读。

绑定格式为 `{"北京":{"object_id":"<目录对象>","metric_id":"<指标编码>","data_source_id":"<来源编码>"}}`。模拟代码允许不同省网有不同源编码。客户端不得自行推定指标等价。保存后用 `parameters.province` 选取 `describe_slice_view.call_schema` 中的省网，再填写带时区且分钟对齐的窗口。网关返回对应的 `prepare_national_measurement_query` 调用与原生取数、状态和分页流程。未登记省网返回 `national_province_binding_missing`。单省样本只验证所选范围。

模拟联调覆盖定义准备无取数、单省试读、保存、同一视图两省绑定、不同指标和来源编码、以及缺失绑定不派发。真实国调内网连接与业务口径仍需现场联验。本机 SQLite 发布不因此自动开通国调提供方。

本机联调发布已更新为 `20261126-guided-slice-national`。HTTP MCP 确认可发现新增输入 Schema，现有 SQLite 指南和试读仍可用。
