# 数据网关 MCP 自发现参考（自动生成）

智能体无需读取本文。连接后通过 `discover_gateway` 发现本连接工具，再以 `describe_gateway_contract` 按需查询工具、概念或 schema。
等价资源：`gateway://guide`、`gateway://contracts/{tool_name}`、`gateway://schemas/{schema_ref}`。

契约版本：`gateway-contract/1`；契约修订：`6d73ef216541b1de4c276a00ce7ade2979bdca02834decb38c67e0540e106ae1`。修订标识描述接口与语义，不是源数据或模型版本。

## 执行错误与纠正

工具执行错误返回 `isError=true` 及结构化 Result。读取 `gaps[].reason/message/scope` 和 `provenance.request_id`；`provenance.agent_guidance.recovery` 描述重试条件，`recovery_actions` 提供可调用的契约查询。未知错误不承诺安全重试。MCP 协议或输入 schema 校验错误仍可能只有 isError 文本。
部分数据与不可用状态保留各自语义；缺数据不能解释为零。下一步建议可选，不代替客户端推理。

## 当前发布工具

| 工具 | 语义概念 |
|---|---|
| `align_grid_weather_with_metric` | gateway, identity, measurements, pagination, quality, time, weather |
| `align_object_metrics` | gateway, identity, measurements, pagination, quality, time |
| `build_network_model` | gateway, identity, models, pagination, quality, scope |
| `check_data_relation` | gateway, identity, pagination, quality, tables |
| `describe_data_table` | gateway, identity, pagination, quality, tables |
| `describe_gateway_contract` | gateway, identity, pagination, quality |
| `describe_source_table` | gateway, identity, pagination, quality, tables |
| `discover_business_services` | gateway, identity, pagination, quality, tables |
| `discover_data_capabilities` | gateway, identity, pagination, quality, scope |
| `discover_gateway` | gateway, identity, pagination, quality |
| `discover_metric_sources` | gateway, identity, measurements, pagination, quality, time |
| `discover_network_models` | gateway, identity, models, pagination, quality, scope |
| `discover_power_resource_types` | gateway, identity, pagination, quality, resources, tables |
| `discover_region_scopes` | gateway, identity, pagination, quality, scope |
| `execute_data_query` | gateway, identity, pagination, quality, tables |
| `execute_readonly_sql` | gateway, identity, pagination, quality, tables |
| `find_business_objects` | gateway, identity, pagination, quality, tables |
| `find_related_objects` | gateway, identity, pagination, quality, tables |
| `find_transfer_routes` | gateway, identity, pagination, plans, quality, time |
| `find_weather_stations` | gateway, identity, pagination, quality, time, weather |
| `get_business_object` | gateway, identity, pagination, quality, tables |
| `get_metric_availability` | gateway, identity, measurements, pagination, quality, time |
| `get_metric_coverage_report` | gateway, identity, measurements, pagination, quality, time |
| `get_network_connectivity` | gateway, identity, models, pagination, quality, tables |
| `get_network_model_artifact` | gateway, identity, models, pagination, quality, scope |
| `get_network_model_job` | gateway, identity, models, pagination, quality, scope |
| `get_network_topology_view` | gateway, identity, models, pagination, quality, scope |
| `get_power_resource` | gateway, identity, pagination, quality, resources, tables |
| `get_region_members` | gateway, identity, pagination, quality, tables |
| `get_section_definition` | gateway, identity, pagination, plans, quality, tables |
| `get_transfer_route_paths` | gateway, identity, pagination, plans, quality, time |
| `inspect_network_model` | gateway, identity, models, pagination, quality, scope |
| `list_metric_coverage_index` | gateway, identity, measurements, pagination, quality, time |
| `list_object_metrics` | gateway, identity, measurements, pagination, quality, tables |
| `list_power_resources` | gateway, identity, pagination, quality, resources, tables |
| `list_region_objects` | gateway, identity, pagination, quality, tables |
| `list_source_tables` | gateway, identity, pagination, quality, tables |
| `open_network_model_view` | gateway, identity, models, pagination, quality, scope |
| `prepare_data_query` | gateway, identity, pagination, quality, tables |
| `prepare_readonly_sql` | gateway, identity, pagination, quality, tables |
| `profile_data_table` | gateway, identity, pagination, quality, tables |
| `query_database_series` | gateway, identity, measurements, pagination, quality, time |
| `query_distribution_events` | events, gateway, identity, pagination, quality, time |
| `query_grid_weather` | gateway, identity, pagination, quality, time, weather |
| `query_object_series` | gateway, identity, measurements, pagination, quality, time |
| `query_source_metadata` | gateway, identity, pagination, quality, tables |
| `query_source_records` | gateway, identity, pagination, quality, time |
| `query_transfer_plans` | gateway, identity, pagination, plans, quality, time |
| `read_network_model_artifact` | gateway, identity, models, pagination, quality, scope |
| `read_network_model_view` | gateway, identity, models, pagination, quality, scope |
| `resolve_region_scope` | gateway, identity, pagination, quality, scope |
| `search_data_catalog` | gateway, identity, pagination, quality, tables |
| `summarize_distribution_outages` | events, gateway, identity, pagination, quality, time |
| `summarize_region_resources` | gateway, identity, pagination, quality, resources, tables |

## 机器可读定义

同目录验收证据保存 tools.json、contracts.json 和 guide.json，均来自真实 MCP 响应。输出 schema 首先约束 Result 外壳；源表字段由描述工具解析，电气模型载荷有版本化 schema。
验收覆盖确定性客户端的发现与组合调用，不证明任意大模型的推理质量；也不证明远端达梦在线。
