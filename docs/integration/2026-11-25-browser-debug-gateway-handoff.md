# 浏览器研发调查的数据网关接口核对

核对日期为 2026-11-25。范围为 Capstone《浏览器研发调查与离线复验》的 data-gateway 研发交接、本机运行发布和国调提供方现有契约。本文供接口对齐。

## 运行基线

- 本机联调发布为 `20261125-verified-slices`，MCP server 为 `sgai-grid-data-gateway`，版本 `1.1.0`。主连接发现 64 个工具，当前可见 provider 为 `grid-default`，显示名为“电科院达梦数据库”。当前实例启动配置为 SQLite。显示名和实际绑定分别记录。
- 本机未发布国调提供方工具。下文国调条目按源码契约及既有模拟验证列出。真实内网可读性待目标实例复核。
- 离线包标识采用 `release.json` 的 `manifest_version=1`、源哈希和安装验收哈希。该安装包的 `source_sha256` 为 `b9d91a68f808e4bd3e4b460bd63ceff9351e4883b43f2b1bac1a3c5c4ba49a09`。安装验收证据的 SHA-256 为 `2605eccfe15f6487949b729de8fd21f9225583fb485609152409831b1b523570`，范围为 `offline_installed_package`。

## 已发布接口与读取权限

以下操作名为 MCP 网关原名。Capstone 通过当前适配器按发现契约处理 `data_gateway_` 前缀。

| 需求 | 接口 | 授权和边界 |
|---|---|---|
| 发现服务和能力 | `discover_gateway`、`describe_gateway_contract`、`check_gateway_contract`。渐进发现使用 `resources/read` 的 `gateway://discovery/v1/{operation}/{request}`，操作为 `catalog`、`contracts`、`check` | 主实例 Bearer 可访问实例已发布工具。提供方受限凭据只见授权且已发布的提供方工具，仍可读取平台目录。 |
| 发现独立原生 MCP | `discover_gateway.data.mcp_services` 或 `resources/read gateway://mcp-services` | 仅返回启用且可见的服务。受限凭据还需 `mcp_services` 授权。普通 provider 业务工具通过主会话调用。 |
| 参数解释和有界只读试调 | `describe_gateway_contract` 的 `usage`、`input_schema`、`output_schema`。本机已发布 `search_data_catalog`、`describe_data_table`、`describe_source_table`、`profile_data_table`、`query_source_records`、`prepare_data_query`、`execute_data_query`、`execute_readonly_sql`、`find_business_objects`、`list_object_metrics`、`discover_metric_sources`、`get_metric_availability`、`query_object_series` | 按当前精确契约、工具效果、provider 授权及预算选择。测试按现有只读业务接口执行。注册、刷新、策略和发布通过另行授权的管理接口。 |
| 已有视图 | `list_slice_views`、`describe_slice_view`、`run_slice_view`。准备和维护用 `prepare_slice_view`、`preview_derived_source`、`validate_slice_view`、`save_slice_view` | 当前视图目录、详情、运行和持久验证保存要求实例主访问权限。查询和预览仍核对来源工具可见性。浏览器调查应按操作效果选择。 |
| 业务请求关联 | `tools/call` 的 `params._meta["gateway/diagnostics"]`。诊断概念由 `describe_gateway_contract({"concept":"diagnostics"})` 说明 | 关联字段为 `task_id`、`run_id`、`trace_id`、`parent_span_id`、`client_call_id`。同一次业务响应的 `provenance` 可回显。Capstone 实际适配器已验证。请求元数据仅作关联。 |
| 历史诊断读取 | 网关工作台 `GET /api/diagnostics?task_id=…&run_id=…`；现场 CLI `python -m data_gateway.diagnostics` | 当前工作台仅监听 127.0.0.1。接口在本机未附 Bearer 也返回 200，且 `task_id/run_id` 仅作筛选。主 MCP 的 64 项发布中没有诊断回执读工具或资源。工作台接口没有经认证调查的授权语义，Capstone 不能用它作为授权接口。 |
| 异步业务任务续查 | 本机已发布 `get_network_model_job` 等模型操作。国调契约有 `prepare_national_query`、`advance_national_query`、`get_national_query`、`read_national_result`、`cancel_national_query`，以及 `prepare_national_measurement_query`、`fetch_national_measurements`、`get_national_measurement_query`、`read_national_measurements`、`cancel_national_measurement_query`。导出和多任务交付也有各自的 prepare/advance/get/cancel | 按实际已发布工具和原任务引用续查。这些引用属于具体业务任务，普通 MCP 请求没有统一的状态查回接口。未验证业务任务引用具备工作空间级授权。 |

国调只读服务发现与基础查询可复用 `discover_national_bus`、`search_national_directory`、`lookup_national_dictionary`、`query_national_model_records`、`discover_national_measurements`。目标和参数来自国调授权目录。国调试读短窗工具 `sample_national_measurement_windows` 会创建并推进临时业务任务，契约标记为有状态操作。

## 版本与兼容

| 对象 | 当前契约 |
|---|---|
| 发布目录和完整契约 | `toolset/1`。主实例本次 `contract_revision` 为 `7fc7ff431108d52c9f0a77ae78a86ec7a767d3e17d4cec717a484791ed33edbf`。按 `expected_revision` 读取分段并校验。 |
| 渐进发现 | `data-gateway/progressive-discovery` v1，指纹算法 `canonical-json-sha256/1`。按实例身份、`access_view_id`、`publication_revision` 和各工具的 `tool_contract_revision` 使用。主实例本次发布指纹为 `be587b5ad9c1fbed0ae4ef795fcfed619ec3cd1411dc3d2096f5c81249e7b06a`。授权视图不同，指纹可不同。 |
| 独立 MCP 服务目录 | `mcp_services_revision` 单独比较。 |
| 国调业务任务 | `data.task.contract_version=1`，含 kind、state、progress、recovery、delivery_availability、execution_complete 和 cancellation_scope。succeeded 仅表示执行完毕，覆盖按源结果判断。 |
| 诊断元数据和工作台摘要 | 诊断概念随 `toolset/1` 发布。当前没有独立的版本化调查回执 Schema，工作台 JSON 没有协商版本。 |
| 旧网关 | 调查读能力未声明时沿用已有业务调用和业务回显。报告明确标注不可见的阶段。不得按旧网关缺少回执推定源未执行。 |

## 内部记录和客户端可读证据

| 证据 | 网关内部 | Capstone 可经授权读取 |
|---|---|---|
| 请求身份 | MCP 记录开始和结束，生成 request/span ID。可附任务、运行、trace/父 span 和客户端调用 ID | 原始业务响应中的 provenance 可回显。响应丢失时无法凭 ID 重新读网关记录。 |
| 阶段与耗时 | 记录工具执行、数据库读取、部分缓存、预算、provider 调用和国调源读取等已观测阶段。部分阶段带 operation revision 或 schema fingerprint | 普通业务回执只提供该工具声明的字段。国调业务回执可带本次 `provenance.service_bus_calls` 和业务任务累计摘要。通用子 span 没有授权查询入口。 |
| 状态和错误 | 记录 ok、partial、unavailable、error、failed、cancelled、未完成 span 等已观测状态 | 原业务回执的 status/gaps 和原生任务状态可读。省略字段保持未知。没有通用请求终态或等待/续查契约。 |
| 保留和裁剪 | 工作台读当前文件及最多五份轮转，每份读取尾部最多 4 MB，合计最多 10,000 条事件。摘要最多 200 个调用，每调用最多 50 个阶段 | 工作台返回裁剪标志，尚无在调查授权下分页或按 request_id 精确读取的接口。 |
| 隔离和脱敏 | 诊断记录不存业务参数、结果正文、凭据或 SQL 值。工作台读取使用字段白名单，以 request/span 合并事件 | 业务工具权限与诊断读取权限需独立设计。当前读接口未建立调查、调用和工作空间的授权归属。业务回执仍遵守具体工具的授权和导出规则。 |

工具耗时包含嵌套阶段。并发请求耗时和子阶段耗时不能直接相加来推断调查墙钟。国调源调用计数区分本次工具与任务累计，任务状态也不证明底层 RPC 已取消。

## 典型回执

本机真实 MCP 调用的节选。该请求仅发现目录。

```json
{
  "status": "ok",
  "provenance": {
    "task_id": "debug-handoff-probe",
    "run_id": "review-1",
    "trace_id": "handoff-trace",
    "client_call_id": "handoff-call",
    "chain_scope": "task_correlated",
    "request_id": "fb7951d1207c41d899b15f1d40ba6b36"
  }
}
```

同一请求经工作台摘要查询可匹配到 1 条记录。以下为实际回执节选。全局轮转尾部裁剪导致摘要标记观测不完整。

```json
{
  "status": "available",
  "scope": "local_gateway_retained_events_only",
  "retention_limited": true,
  "summary": {
    "observed_requests": 1,
    "observation_incomplete": true,
    "calls": [
      {
        "request_id": "fb7951d1207c41d899b15f1d40ba6b36",
        "tool": "discover_gateway",
        "status": "ok",
        "elapsed_ms": 32.963,
        "root_observed": true
      }
    ]
  }
}
```

| 验收情形 | 当前证据与判读 |
|---|---|
| 允许 | Capstone 实际适配器接收同一实例目录 64 个工具。实测发送合法诊断关联，响应原样回显 task/run/trace/client_call_id 并有网关 request_id。 |
| 拒绝 | 本机主 MCP 无 Bearer 返回 401。工作台传单独 run_id 或 request_id 返回 400。后两项是参数约束，不能用于证明访问授权。 |
| partial / unavailable | 业务工具使用 status 和 gaps。国调任务保留部分结果或未知覆盖。在未发布提供方情况下，调用前先由目录判定不可用。此轮本机未重放国调现场错误。 |
| 超时 / 取消 | 内部摘要可汇总已观测的 query_timeout 和取消。国调契约声明 future_steps_only 和 remote_cancellation_confirmed=false。尚无通用跨连接查回。 |
| 截断 | 本机工作台观测到 retention_limited=true。摘要还声明 call_list_limited、stage_list_limited。读不到事件不能区分从未产生及已裁剪。 |
| 跨工作空间 | 未通过验收。主 MCP 有 provider 范围验证。工作台接口没有调查归属校验，不能为 Capstone 提供此保证。 |
| 旧网关 | 已有诊断关联是可选元数据。回执缺失时 Capstone 可保留业务结果并报告诊断阶段不可见。 |

## 网关侧缺口与接口对齐顺序

1. 建立诊断读取授权。以认证凭据绑定的主体或经服务端登记的调查授权作为可见性依据。任务、运行、trace、request ID 只作过滤和关联。先明确调查属主、域、来源权限、读授权期限及跨空间拒绝行为。工作台入口单独按运维权限限制。
2. 在现有 reader/summary 上加一个版本化调查只读回执接口。优先按当前有权的调查和 request_id 精确查，再提供有界分页。回执固定实例、发布和工具契约身份，附已观测阶段、错误分类、缺失原因和截断。将授权绑定到游标。仅公开白名单字段。
3. 补请求丢响应后的只读查回。允许以受权调用绑定及 client_call_id 找到原请求。区分尚在执行、结果已观测、不可见、裁剪和未知。原生异步任务继续使用既有 get/read 工具。不盲目重发。取消留存派发和源端确认边界。
4. 制作双侧联验用例和离线清单。覆盖成功、partial、unavailable、超时、裁剪、跨工作空间拒绝和旧版缺能力。脱敏及外带策略随部署显式发布，联验前确认实际实例和发布指纹。

本轮为接口盘点。Capstone 负责 /debug、Pi 探索与浏览器联验。网关缺口列在上文，现有业务接口与发布配置未修改。诊断相关回归 26 通过、1 失败。失败为既有平台自描述测试期待“目录工具集”文字，当前规则中未包含该字样。

## 调查绑定 v1 后续交付

网关侧开发实现、正式 Schema 和合成样例见 [调查绑定 v1](gateway-investigation-v1/README.md)。上文运行盘点保留原发布的观察结果。新接口需要用专用服务主体启用，真实 Capstone 浏览器联验仍独立进行。
