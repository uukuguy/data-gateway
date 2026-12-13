# 调查绑定 v1 网关接入

版本为 `gateway-investigation/1`。[正式操作及 JSON Schema](contract.json)与[合成请求和回执](synthetic-exchange.json)可复制至 Capstone 测试仓库。样例无现场数据和有效凭据。

## 服务端权限

现场在 `DATA_GATEWAY_ACCESS_FILE` 中为专用 Bearer 登记 provider 及稳定的 `investigation_subject`。示例条目如下，键为占位符。

```json
{
  "REPLACE_ON_SITE": {
    "providers": ["grid-default"],
    "investigation_subject": "capstone-local-dev"
  }
}
```

Capstone 后端校验当前工作空间、Thread 和调查归属，再提交账本里的 `workspace_id` 和 `investigation_id`。专用 Bearer 和句柄仅供两端服务使用。网关按专用主体、目标实例、句柄、工作空间、调查和当前 provider 可见性校验。主访问凭据和无调查主体的业务凭据不能使用调查接口。权限文件更新从后续 HTTP 请求生效。跨主机连接须运行在受保护的传输通道内。

调查绑定可用于已发布且具备明确只读、非破坏、封闭效果声明的 provider 工具。平台发现、目录读取和原生异步任务可以按其现有授权与契约独立使用。调查绑定授权不扩大业务权限。

### 多个调查主体共用上游连接

每个主体各自保存绑定及调用编号。即使工作空间、调查和客户端调用编号都相同，也必须使用当前主体的绑定查回。列表和日志的续页游标仅限原绑定及对应查询使用。收到 `receipt_not_visible` 时先核对绑定和当前提供方权限，不能推断原请求没有执行。

进入主网关队列的调用可能已登记，但尚未派发到上游。若派发前授权发生变化，直接 MCP 调用返回 `authorization_view_changed` 和 `executed=false`。当权限恢复且绑定仍然有效时，使用原编号查回拒绝记录。经允许导出的脱敏证据将这次拒绝归入 `access_denied`，该分类只描述发生时的调用。需要重新执行时先重新发现和预检，使用新的调用编号。原编号与原请求一起重发只返回登记结果。沿用原编号更改请求会收到 `call_conflict`。

## 操作顺序

1. 专用连接初始化，检查 `capabilities.experimental["data-gateway/investigation"]`。仅支持当前版本时读取声明的契约路径。缺此扩展时保留业务回执和旧版兼容行为。
2. 调用 `POST /investigations/v1/bind`，提交实例、归属和幂等键。同主体、实例和幂等键的有效绑定可复用。相同键配不同归属或范围返回 409。
3. 客户端先落账唯一 `client_call_id`，再调用业务工具。MCP 的 `params._meta["gateway/investigation"]` 携带绑定信息，`params._meta["gateway/diagnostics"]` 携带 `client_call_id` 和其他关联信息。网关在业务调用前以事务落账。相同调用重复提交返回 `isError=true` 的 `call_already_registered` 及原回执，供适配器转成续查状态。ID 相同但工具或参数不同返回 `call_conflict`。两种情况都无第二次业务派发。
4. 异常断连后调用 `POST /investigations/v1/read`，按原 `client_call_id` 查询。已取得网关 `request_id` 时也可按它查询，每次只传一个定位字段。需要枚举时用 `POST /investigations/v1/list`，每页最多 50 条，沿用同绑定返回的 `next_cursor`。列表只给回执摘要，单条查询可补阶段。
5. 调用 `POST /investigations/v1/close` 停止新派发。已登记调用继续结算。有效且仍获授权的关闭绑定可读。关闭和浏览器层的取消是独立操作。

## 原生 MCP 查询响应丢失

先按原调用编号读取回执，检查 `state`、`observed_status` 和 `error_code`。单独看到工具阶段失败，不能判定上游是否执行。下表适用于通过主网关直接调用已登记的原生 MCP 工具。组合工具还需分别检查已派发的子调用。

| 观察结果 | 含义与处理 |
|---|---|
| `unknown` 且无原因码 | 可能仍在排队或执行，也可能终态未写入。保留原编号继续查证。 |
| `observed` 且状态为 `ok` | 网关已观测成功。即使客户端未收到响应，回执也只提供执行信息，无法恢复业务正文。 |
| `unknown` 且原因为 `mcp_execution_unknown` | 已进入上游调用，网关无法确认结果。即使记录了耗时，`observed_status` 仍为空。按上游凭据查证，避免重放。 |
| `observed/error` 且原因为 `query_ref_mismatch` | 提供方在执行前拒绝了旧预检引用。核对请求与来源后重新预检。 |
| `observed/error` 且原因为 `query_rows_discarded_source_changed` | 提供方报告查询已执行，因来源或结构变化丢弃了结果。核对同批证据，停止使用旧计划，不自动重发。 |
| `observed/error` 且原因为 `query_rows_discarded_schema_unverified` | 提供方报告查询已执行，但无法完成结构复核，已丢弃结果。先排查元数据访问和请求预算，不自动重发。 |
| `observed` 且状态为 `failed`，原因为 `mcp_session_lost_before_dispatch` 或 `mcp_connect_failed` | 本次原生工具未派发。待连接恢复，重新发现并预检后，使用新编号发起请求。 |

两种结果丢弃码要求原生错误同时包含空的 `data` 对象、`error.scope.executed=true` 和 `error.scope.rows_discarded=true`，且未声明 `source_accessed=false`。单独的 `source_changed` 或 `schema_recheck_failed` 不足以确定是否执行。脱敏导出仅保留 `source_unavailable` 分类。

同一绑定内的重复提交只返回原登记回执。绑定关闭后不再接收新的业务调用，原有授权和有效期内仍可查回。

## 状态和保留

| 情况 | 回执 |
|---|---|
| 已观测工具返回 | 200，`state=observed`。查看 `observed_status`。部分数据保留 `partial`。业务正文留在原始业务响应的授权渠道。 |
| 已登记但终态无法确认 | 200，`state=unknown`，`observed_status=null`。可能仍在执行、已断连或结束回执未落账。可用相同绑定和原 ID 查回。 |
| 请求缺失、跨归属、撤权或游标不可用 | 404，`receipt_not_visible`。反馈统一，无法借查询判断目标是否存在。 |
| 已授权的绑定过期 | 410，`binding_expired`。绑定有效 24 小时。新建立的绑定只能读取它自己的新调用，旧请求无法按 ID 重新认领。 |
| 阶段被截断或未观测 | `truncated=true` 表示达到保留或读取边界。单条回执的 `phase_read_status` 为 `retained`、`not_observed` 或 `unavailable`。分页摘要为 `not_requested`。未发现阶段时保留空数组和状态。 |
| 存储暂不可用 | 503，`investigation_store_unavailable`。已派发调用的终态保留未知。 |

每个绑定最多 1,000 次调用。回执台账记录目标保留期为七天，从创建时间计算并在新建绑定时清理超期调用。读取同时受 24 小时绑定有效期约束。阶段信息另受内部诊断日志轮转及每次最多 50 阶段限制。所有调查回执 `automatic_retry=false`。已有业务异步任务仍按各自的状态及取消契约解释。

## 外带字段

契约的 `export.deployment_policy` 默认是 `undeclared`。Capstone 默认将回执字段留在现场。只有具有现场外带批准的部署可设置 `DATA_GATEWAY_INVESTIGATION_EXPORT=allow_sanitized`，此时仅可按契约导出允许字段。

| 分类 | 字段 |
|---|---|
| 经部署授权可导出 | 契约版本、观测状态、汇总时长、阶段可读状态、裁剪及禁止自动重试标记 |
| 仅现场 | 请求及客户端调用 ID、实例 ID、操作名、错误码、阶段明细和分页游标 |
| 未声明 | 软件版本、工具契约修订、其他未列字段 |
| 始终排除 | 服务凭据、调查句柄、业务参数、SQL 值和业务结果正文 |

Capstone 负责浏览器分页界面、制品导出、回放以及双仓版本匹配。独立合成样例可以进入本地测试仓库。现场端到端验收应核对实际部署策略和当前授权。

## Debug Pi 按调用读取诊断明细

日志使用独立契约 `gateway-investigation-logs/1`。[正式 Schema](log-contract.json)和[合成日志用例](synthetic-logs.json)可复制到 Capstone 测试仓库。原绑定 v1 稳定。适配器仅在握手声明 `data-gateway/investigation-logs` 时读取 `GET /investigations/v1/log-contract` 并启用 `POST /investigations/v1/logs`。

请求与原回执读取共用主体、工作空间、调查、绑定及单个调用定位字段。Capstone 后端填归属与句柄。可按组件、严重级别和带时区时间窗筛选，区间左闭右开。按 `next_cursor` 续页，限制仍按本页预算。游标绑定当前绑定、调用及过滤条件。有稳定 `record_ref` 时，可用 `around_record_ref` 读取同一调用、同一时间窗的相邻事件。前后文包含该时间窗内不同严重级别或组件的相关事件。

日志是已有请求诊断事件的安全投影。错误消息使用网关模板，未知错误使用通用模板。异常链只保留最多四级的允许异常类型，其他类型归类为 Exception。异常原文、堆栈、路径、SQL、请求/响应正文和凭据不会进入日志明细。当前范围为已登记调用的关联诊断事件。实例启动、崩溃等无法直接关联的混合日志需要独立权限和投影，留作后续扩展。

| 情况 | 回执 |
|---|---|
| 匹配调用仍有日志可读 | 200，`log_read_status=retained`。本次筛选可以返回空数组。 |
| 调用已登记但没有可观察事件 | 200，`log_read_status=not_observed`，记录为空。 |
| 文件尾部、事件数或其他读取边界造成裁剪 | `truncated=true`。锚点仍保留时可继续翻页。 |
| 已授权续页锚点离开可读范围 | 410，`log_cursor_unavailable`，可重新从该调用当前可见范围读取。 |
| 授权绑定过期 | 410，`binding_expired`。 |
| 调用查无记录、越权、跨绑定或伪造游标 | 404，`receipt_not_visible`。 |
| 文件暂不可读 | 200，`log_read_status=unavailable`，记为裁剪。 |

外带权限默认 `undeclared`。即使部署允许脱敏外带，逐条日志、错误消息、异常链、记录引用和游标仍仅限现场。可外带项仅是允许字段表中的状态及裁剪标志。合成用例中的异常链和消息可用于本地测试。大小、权限、轮转和缺失状态以明细契约为准。读取不会派发业务调用，所有反馈均禁止自动重试业务。

原首轮继续验收丢响应查回、跨工作空间拒绝和重复派发。日志接口开发已验证合成 HTTP/MCP 路径。运行联调部署与 Capstone 浏览器联验单独登记。

## 运行包源码身份

MCP `initialize` 的 `capabilities.experimental["data-gateway/identity"].source_sha256` 是可选的 64 位小写十六进制摘要，从当前安装包的 `release.json` 读取。可信清单或有效摘要缺失时，握手省略该字段。该字段独立于工具目录修订，调试客户端可在检查当前连接时读取。

[真实握手样例](source-identity-handshake.json)摘自本机离线镜像 HTTP 响应，包含发布标识。双架构离线包的 `source/` 目录直接作为 Capstone 源码导入工具的 `--gateway-release` 输入。离线包文档列出了现场导入命令和升级、回滚校验步骤。每个摘要保存在持久源码库的独立目录，供历史调查复用。

本机联验使用两个真实网关 HTTP 端点、Capstone 的 MCP 适配器、源码导入工具及源码解析器。覆盖连接切换、同端点同实例同软件版本且工具目录修订一致时的升级和回滚，以及源码缺失后现场导入并重新匹配。后端联验过程中 Capstone 客户端持续运行。浏览器与目标现场验收可使用相同判据。

自动同步源码的授权 MCP 接口见 [调试源码读取 v1](../gateway-debug-source-v1/README.md)。
