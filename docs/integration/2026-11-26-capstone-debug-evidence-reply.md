# Capstone 会话调试证据回传

## 普通会话如何登记与查回

当前发布使用 `gateway-investigation/1` 和 `gateway-investigation-logs/1`。普通会话可在 Capstone 后端调用转发层使用同一套登记接口。网关以派发前的绑定登记为准，与调用是否由浏览器 Debug 页或 Pi 发起无关。

1. Capstone 后端先校验工作空间和会话归属，再用具有 `investigation_subject` 的专用连接调用 `POST /investigations/v1/bind`。同一会话可维护多个绑定，并保存每次调用对应的原绑定及发布身份。服务凭据和绑定句柄由后端保管。
2. 业务转发前落账 `client_call_id`，按契约发送 `gateway/investigation` 与 `gateway/diagnostics` 元数据。仅当前授权发布且明确声明只读、非破坏、封闭效果的 provider 工具可登记。覆盖范围以实时目录和实际登记结果为准。
3. 丢响应时调用 `POST /investigations/v1/read`，使用原绑定和原 `client_call_id`。也可用已经取得的 `request_id`，两者择一。调用回执查回只读台账。重复业务提交返回已有登记或冲突状态，无第二次业务派发。使用不同绑定或工作空间查询返回 404。
4. 查回的是观测状态、阶段摘要与关联字段。业务正文由 Capstone 在首次响应时按实际权限现场保存。只收到回执、未保存正文时，在包清单记录原结果正文缺失。未登记的旧调用无法补登记。旧网关缺少握手能力声明时，使用已有现场材料并标明查回不可用。

[调查正式端点与 Schema](gateway-investigation-v1/contract.json) · [日志正式端点与 Schema](gateway-investigation-v1/log-contract.json) · [完整接入约定](gateway-investigation-v1/README.md)

## 现场数据补查入口

通过渐进发现 v1 核对当前授权工具，再读取对应 `input_schema`。兼容入口为 `describe_gateway_contract`。补查应登记当次实例、访问范围、发布及工具修订、查询范围和回执。发现原调用版本不同，可将补查结果作为独立的现场观察。

| 材料 | 数据库工具 | 国调工具 |
|---|---|---|
| 目录和结构 | `find_business_objects`、`search_data_catalog`、`describe_data_table` | `discover_national_bus`、`search_national_directory` |
| 指标、来源及口径 | `list_object_metrics`、`discover_metric_sources` | `discover_national_bus`、`discover_national_measurements` |
| 窗口和覆盖 | `get_metric_availability`、`discover_metric_sources` | `discover_national_measurements`、`get_national_measurement_query` |
| 查询计划、任务进度 | `prepare_data_query` | `get_national_query`、`get_national_measurement_query` |
| 最小样本 | `query_source_records`、`profile_data_table`、限定对象和短窗的 `query_object_series` | `query_national_model_records`、`sample_national_measurement_windows` |

现场样本和来源覆盖探查属于新的读取。复查原回执时使用调查接口。发布源码校验使用握手的 `source_sha256`。按当前声明及授权获取分块后校验总摘要。[渐进发现协议](Capstone渐进契约发现协议-v1.md) · [调试源码读取 v1](gateway-debug-source-v1/README.md)

## 外带范围和缺口

默认 `deployment_policy=undeclared`。部署明确设置 `allow_sanitized` 时，按各契约的字段允许列表投影。

| 材料 | 包内范围与裁剪 |
|---|---|
| 调查回执 | 允许版本、状态、汇总时长、阶段可读状态和裁剪标志。原调用 ID、实例 ID、操作名、错误码和阶段保留现场。七天是台账目标保留期。绑定仅有效 24 小时，每条回执最多读 50 个阶段。 |
| 调查日志 | 允许状态、关联方式和裁剪标志等列明字段。逐条日志、异常链和游标留现场。每页最多 50 条，单调用最多读取 2,000 条事件，另受轮转文件限制。 |
| 工具契约及发布身份 | 现场可记录当次修订与身份。调查契约未授予这些字段的外带权限。正式仓库契约和合成版本可作为测试材料。源码另按其独立契约授权。 |
| 查询元信息、统计、样本 | 调查契约未声明这些现场数据可外带。SQL 值、业务参数与结果正文始终排除在调查导出之外。补查结果的保留、脱敏和外带需独立的数据授权规则。 |

原始调用 ID 按现有契约留现场。导出包可用包内条目编号维持关系。如果离线只剩状态和裁剪标志，就无法单独验证首个错误阶段、责任侧和业务原因。联合验收需要另行明确能外带的阶段类别、错误类别和包内关联字段，并使用合成案例先核验。发现缺失、裁剪、未知或未授权时，逐项写入包清单。

## 合成验收材料

直接复用[调查合成请求与回执](gateway-investigation-v1/synthetic-exchange.json)和[日志合成请求与回执](gateway-investigation-v1/synthetic-logs.json)。补充验收用例可使用以下预期状态。

| 场景 | 验收方式 |
|---|---|
| 授权成功和响应丢失 | 派发前登记，丢弃业务响应，再按同一绑定和原 `client_call_id` 读取。检查业务派发次数为一。 |
| 结果未知 | 台账有登记且终态未落账时返回 `state=unknown`。补查继续使用原 ID。 |
| 日志裁剪 | 达到事件或轮转边界时保留 `truncated=true`，按有效游标续页。 |
| 跨绑定拒绝 | 替换绑定或工作空间，得到 404 `receipt_not_visible`。 |
| 外带未声明 | 握手后读实际契约，记录字段外带缺口。 |
| 旧发布缺能力 | 握手省略调查或日志扩展，包清单记相应能力不可用。 |

## 待双方确认的离线证据投影

建议给获准外带的回执增加独立的脱敏投影。包条目使用 Capstone 生成的包内编号关联同一调用的事件。网关基于可读的阶段事件输出粗粒度组件、阶段类别、观测状态和错误类别。所有类别使用固定允许列表。无法可靠归类时输出未知。组件表示异常发生时所处的执行阶段，责任归属由调查人员结合证据判断。历史阶段记录不足时输出缺失或裁剪标志。

候选组件范围为网关、提供方、数据库、缓存及执行器。候选错误类别为超时、访问拒绝、输入校验、来源不可用及未知。只在确有对应结构化证据时标记首个可确认异常阶段。包标识、分类字段与现有回执状态用于复现流程判断。原始调用 ID、内部工具名、源端错误原文、SQL、堆栈、业务参数及数据继续按现有规则留在现场。

建议用同一次模拟故障验证两条取证路径。现场路径保留完整授权证据。离线路径只给批准后的字段，然后分别核对异常阶段、证据是否齐全及结论能否复验。如果离线只能判断异常发生位置，包清单应记录业务原因无法由现有材料独立证明。该投影尚待批准，现行接入以实时契约的外带允许列表为准。

## 正式离线证据 v1

握手能力为 `data-gateway/investigation-evidence`，版本为 `gateway-investigation-evidence/1`。用专用调查主体读取 `GET /investigations/v1/evidence-contract`，再用原绑定及单个调用定位字段发起 `POST /investigations/v1/evidence`。鉴权沿用 v1 调查台账。包内关联编号由 Capstone 生成，作为包清单字段维护。

新投影独立使用部署策略 `DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT=allow_sanitized`。默认 `undeclared`，读取投影返回 403 `evidence_export_undeclared`。现场诊断与此前的回执外带授权各自保持原权限。允许外带的字段及枚举见正式 Schema。未知终态采用 `observed_status=unknown`，确认调用但无可读记录采用 `evidence_status=missing`，读取不可确认采用 `unknown`，裁剪单独标记 `truncated`。仅保留允许列表中已结束且观测到异常状态的阶段作为定位证据。读取发生裁剪时，首个异常字段为空。组件表示发生位置，责任和业务原因由现场证据判定。

同一合成故障的两份样例均指向数据库读取超时。现场样例含原调用关联字段和具体错误码。离线样例只表明数据库读取阶段发生超时，实际 SQL、执行计划和超时根因须在现场核对。治理字段以实时部署契约为准。

[能力声明](gateway-investigation-v1/evidence-capability.json) · [正式 Schema、字段枚举和外带规则](gateway-investigation-v1/evidence-contract.json) · [现场样例](gateway-investigation-v1/synthetic-evidence-onsite.json) · [外带样例](gateway-investigation-v1/synthetic-evidence-offline.json)

本机联调版本 `20261126-offline-evidence-v1` 已通过专用连接的实际握手与契约核对。现行外带策略返回 `undeclared`。批准外带、跨绑定拒绝、未知、缺失和裁剪由合成回归验证。

## 合成联验连接

本机另开独立合成实例 `18011`，运行离线证据 v1 的发布代码。Capstone 容器通过 `http://host.docker.internal:18011/mcp` 连接，宿主机通过 `http://127.0.0.1:18011/mcp` 连接。连接文件位于项目的 `runtime/debug-evidence-joint-fixture/capstone-connection.json` 与 `runtime/debug-evidence-joint-fixture/host-connection.json`，均仅供后端读取。连接具有 `grid-default` 合成业务授权及调查主体。用同一连接登记、派发、读回执和读投影。获准外带策略为 `allow_sanitized`。合成数据查询可用 `query_source_records`，表为 `main.OBJECTS`，列为 `ID`，上限为 1。

网关侧已通过实际 HTTP 验证握手、外带策略、同凭据业务派发、以原调用 ID 查回回执及投影、跨绑定拒绝和禁止重复派发。Capstone Pi 容器已通过该端点健康检查。离线超时定位继续使用同一合成故障的两份样例。Capstone 会话内丢响应与下载包联验还需在客户端执行。授权关闭用例继续使用现有 `18001` 的专用调查连接，其实时策略为 `undeclared`。
