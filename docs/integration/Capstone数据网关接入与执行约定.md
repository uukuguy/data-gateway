# Capstone数据网关接入与执行约定

2026-11-08。面向Capstone适配器与任务执行者。这是接入必读入口；不需把全部架构、研究和工具Schema放入系统提示。地址与凭据通过实例连接配置交接，不写入通用指导。

## 1. 职责与环境

Capstone负责用户目标、研究范围、候选解释、基线、分支、复核及报告。网关提供授权发现、精确契约、确定性数据操作、预算与诊断。工具说明不会自动修改客户端代码；请求关联元数据、缓存和恢复需适配器实现。

分别读取：部署用途、实例默认环境、每个provider源的origin和data_environment、实际时间覆盖。production表示真实业务来源，不等于实时生产；historical_copy表示历史副本。本机联调总线目前为历史副本，但通用指导不能把所有实例写成历史副本。数据库local-business-copy/snapshot_id不代表bus。合成、历史、实时不互相补齐或静默回退。

轻量目录的 `view=tools` 返回 `entry_tools`。提供方可在注册工具的 `metadata` 中设置 `discovery_entry: true`，同时显式声明 `annotations.readOnlyHint: true` 和 `annotations.destructiveHint: false`。网关保留原有内置入口，按提供方轮流推荐当前授权、已发布且符合工具集筛选的工具。相同筛选下各页的入口一致，最多 16 个。当前 Capstone 最多预取 6 个入口的精确契约。未进入推荐列表的工具仍可通过授权目录发现。推荐不触发业务读取。

独立 MCP 可在 `tools/list` 的单个工具上声明 `_meta["data-gateway/discovery-entry"] = true`，同时满足上述只读注解要求。网关在导入或刷新发布后按公开名称推荐，撤回标记后重新刷新即移除推荐。该标记不授予调用权限。独立目录和结构化查询服务都将 `describe_service` 作为入口。使用当前目录给出的完整名称，分别核对服务实例、来源身份、工具边界和预算。两个服务可以共用同一数据源。服务自述不能扩大网关已授权的工具范围。

独立 MCP 可用 `_meta["data-gateway/operation-role"]` 声明业务操作角色。网关通过 `capability.semantics.operation_role` 和 `tools/list` 传递。角色名称为 1 至 64 个小写英文字母、数字或连字符，以字母开头，斜杠后为 1 至 4 位无前导零的正整数版本。缺失或格式不符时不推断。角色由提供方声明，不授予权限，也不能替代只读注解与精确契约。

结构化查询服务按 `table-search/1`、`table-description/1`、`query-preflight/1`、`query-execution/1` 声明四种操作。先通过来源说明确认目标，再沿已发布配套工具关系核对每一步的角色和版本。两个服务都可提供表搜索与表说明，不能因此跨服务拼接路径。目录服务另声明对象类型、检索、详情、关系、指标及区域范围操作。未识别的版本不能当成已支持版本调用。

工具摘要的 `semantics.companion_tools` 提供相关工具的公开名称。独立服务在 `_meta["data-gateway/companion-tools"]` 声明最多 16 个原生名称，网关仅在同一提供方、同一连接和相同环境绑定内解析。普通注册工具可声明同提供方的名称或稳定 ID。停用、缺失、歧义和自身引用不会成为建议。摘要截断时可读完整契约。没有建议时回到当前授权目录，缺少所需能力则报告“当前授权目录无可用入口”，不要据此判断源端无数据。配套工具列表只用于导航，参数、前置条件和执行授权须单独核对。

独立服务可同时声明 `_meta["data-gateway/discovery-role"] = "source-description/1"`。网关对只读、非破坏、闭域且无参数的入口发布 `capability.semantics.exploration.role`。客户端可按该角色定位来源说明，无需预知工具名。使用当前授权目录中的完整标识，不能根据服务自述中的工具名称扩大权限。

两个独立服务的 `describe_service` 返回 `data_environment`、声明依据 `environment_basis` 和本次核验范围。未配置时为 `unknown`，旧服务缺少该字段时也按未知处理。`coverage_verified=false` 和 `freshness_verified=false` 表示自述没有核实覆盖或时效。后续每次读取均核对 `provenance` 中的来源、服务实例和数据环境。如果声明变化或冲突，停止合并并重新发现。生产来源要求不能由历史副本或未知标签满足。

有明确环境要求时，在每次业务调用的顶层传 `expected_data_environment`，包括预检、执行及续页。先检查当前工具的输入契约，缺少该字段时不要假设服务支持执行前校验。两个独立 MCP 在访问数据源前按本服务配置精确匹配。未声明返回 `data_environment_unknown`，不匹配返回 `data_environment_mismatch`，两者均不返回业务数据。此时重新发现可用来源，不得去掉约束重试。默认配置允许省略约束或传 `null`。`describe_service` 无需参数。该校验只核对配置声明，不证明数据时效和实际覆盖。

需要防止直调漏传约束时，可在各服务的 JSON 配置中独立设置 `require_read_constraints` 为布尔值 `true`，默认为 `false`。启用前须明确配置 `instance_id`、`source_id` 和已知的 `data_environment`。先确认客户端对所有业务调用均传递约束，再按实例启用。该策略独立于查询预检引用及版本检查。切换策略后须重启对应服务，并在工作台预览和应用工具契约刷新。客户端重新发现当前授权目录并核对来源。

服务说明中的 `data.require_read_constraints` 为真时，除无参 `describe_service` 外，所有工具均要求传入下述三项约束。MCP 输入契约将三项列为必填，环境须为已知枚举值，两个指纹均须为 64 位小写十六进制字符串。缺参、空值或格式错误会被客户端或网关提前拒绝。若跳过协议校验直接调用服务方法，缺参或空值会在访问数据源前返回 `read_constraints_required`，`error.scope.missing` 只列缺失参数名。应按原任务核对目标，不能直接接受意外变化的新身份。这些声明不授予访问权限。

智能体先读取当前服务的 `describe_service`。已声明环境时，`data.read_constraints` 给出下次业务请求可复用的三个顶层参数。先将其与任务要求、来源证据和已有接入基准核对，确认字段恰为下述三项，再逐项复制到本服务的请求中。不要把整个对象嵌入请求，也不要覆盖原有约束。环境未知时该值为 `null`。缺少约束或发现冲突时，依赖身份校验的自动流程应停止。切换服务时重新获取并核对。

若需固定来源，在每次业务请求顶层同时传入 `expected_source_sha256`、`expected_service_sha256` 和环境要求。使用已核对的对应提供方回执中的 `source_sha256` 与 `service_sha256`。两者分别对 `source_instance` 和 `service_instance` 按 Python 的 `hashlib.sha256(json.dumps(value, ensure_ascii=True).encode("utf-8")).hexdigest()` 计算，字符串引号参与计算。跨服务时分别核对服务身份，即便来源相同也不要沿用另一个服务的指纹。

服务在访问数据源前核对传入的各项约束。收到 `source_instance_mismatch` 或 `service_instance_mismatch` 时停止并核对原基准，勿去掉约束重试。默认模式下未传的字段不参与核对。身份取自服务配置，若更换了实际数据库却复用相同标识，身份检查无法识别。仍须核对数据版本和覆盖范围。

若携带调查绑定的调用丢失响应，按原调用编号查回回执。环境不匹配或未声明时，现场回执保留 `observed/error` 和对应错误码。脱敏证据将两者归入 `source_unavailable`，表示所需环境当前不可用。仅凭这个宽泛分类无法判定环境冲突、源端离线或实际执行情况。不要据此自动重发请求。

切换实例或权限变化后，重新读取目录和契约。优先查清当前提供方的对象类型、来源、标识作用域和查询条件，再据任务核实映射、单位及覆盖。不可把上一个实例的对象标识、历史缺口或无映射结论当作新实例的先验条件。

目录定义、已配置路由、已发布工具、源连通、窗口有记录、口径已确认是不同事实。live_data_verified=false若来自发现，仅表示本次发现没有验证取数。不能据两条专用路由限定整个报告年份，也不能由表年份推断真实覆盖。

### 独立目录和结构化查询 MCP 的交叉核对

在主网关使用当前授权目录中的完整工具标识。本机提供方为 `epri-catalog` 与 `epri-query`。两个服务都提供 `describe_service` 和 `describe_data_table`，应分别调用各自命名空间下的工具。先确认两项服务身份不同、来源符合预期。每次响应都要复核 `provenance.source_instance` 和 `service_instance`。共享同一业务副本只能验证两种访问方式是否一致，不构成独立来源佐证，也不保证共享事务快照。

1. 目录侧按名称查找，核对分页与同名候选。保留完整 `object_ref`，按该引用读取明细，从 `source_evidence` 取得表与键。来源不匹配时停止，不自行更换来源字段。
2. 在两侧分别核对表和所需列。目录可见性不能代替查询授权。结构化查询侧先预检，确认数据查询尚未执行，核对执行条件及扫描风险。
3. 用同一请求和 `expected_query_ref` 执行。请求或来源变更后重新预检。检查 `query_executed`、`whole_result_returned`、`truncated`、行数及对象键值，避免把截断结果当作唯一命中。
4. 原生服务保留自身的响应结构。即使 MCP 的 `isError` 为假，也要检查 `structuredContent.status` 和 `error.reason`。两个不同的输入错误可能都返回 `invalid_request`，具体原因需结合调用步骤判断。核查日志时用客户端传入的 `client_call_id`、运行标识和调用顺序关联主请求、工具执行与上游调用。上游传输成功不代表业务查询成功。

达梦查询若返回 `error.scope.rows_discarded=true` 和 `executed=true`，业务查询已经执行。核对 `source_changed` 或 `schema_recheck_failed` 的原因，停止使用旧计划，不自动重发。成功时 `data.schema_rechecked=true` 表示执行前后结构核对一致，仍不能据此认定跨查询快照一致。

#### 聚合中的空值与零值

预检包含 `aggregate_review` 时，检查 `count_status`。若要判断输入是否为空，将建议的 `append_counts` 追加到原聚合列表，再预检并使用新引用。执行后按[字段空值核查](../../services/epri-query-mcp/README.md#聚合结果的空值核查)区分没有记录、记录全为空、部分为空及非空数值。若缺少计数或核查结果矛盾，保留不确定性。分组统计只解释本次返回的组，无法说明缺失时段、单位或关联重复情况。

时间范围聚合还应核对 [重复时刻](../../services/epri-query-mcp/README.md#时间窗口的重复时刻核查)。若 `aggregate_review.time_windows` 提示同组存在重复时刻，先核对业务对象、来源和关联倍增。行数与预期采样点数相等也可能同时存在缺口与重复，只有核对时间网格后才能判断覆盖。

#### 关联统计的执行前核查

带关联的查询先检查 `join_review.duplicate_sensitive_outputs` 及关联字段对应的主键范围。若需要按原对象统计，且重复情况不明，可按[查询服务说明](../../services/epri-query-mcp/README.md#关联查询的重复键核查)单独预检并执行核查。保留原来的身份和来源约束。缺少有效键、核查不完整或出现未解释的重复时，暂缓给出按对象汇总的结论。保留原始关联结果与核查范围，不能用金额去重代替对象去重。

复合主键按表别名分别读取 `join_review.composite_key_projections`，核对预检和执行的精确契约均支持 `request.join_key_check` 后，使用完整键列核查。两个独立核查只有在来源、过滤、关联和版本均相符时才能合并解释。不能直接拼接字段或以单列去重数代替复合键组数。

#### 原生 MCP 的两条授权路径

- 主网关按 `providers` 控制提供方工具的可见性和调用。原生代理入口 `/mcp/services/{service_id}` 单独按 `mcp_services` 控制。工作台提供方下线只收回主网关发布。若要撤销同一调用者对两条路径的访问，须分别核对两项授权。
- 原生代理在请求转发前、响应头发出前和每次转发响应数据时复核授权及服务注册版本。已认证请求在响应头发出前失去授权时返回 HTTP 403，服务被停用、移除或替换时返回 HTTP 404。若已发出响应头，则停止转发后续数据并关闭本次上游响应。已交付的内容无法收回。空闲流在下一次有数据时复核。
- 代理中断后请丢弃未完成的消息。HTTP 状态和断流都不能单独证明上游没有执行请求。不要自动重放。恢复访问后重新建立会话并核对服务。
- Capstone 发现 `gateway_publication_changed` 时停止沿用旧目录。主网关在派发前识别到过期授权视图时返回 `authorization_view_changed` 和 `executed=false`。在受限授权下，未携带版本绑定的越权请求和未知工具使用相同拒绝信息，诊断原因是 `tool_not_authorized`。
- 工作台下线提供方时，客户端授权保持不变。用下线前版本调用会收到 `publication_changed` 和 `executed=false`。已获提供方授权但未携带版本的调用若命中下线工具，诊断记录 `tool_not_available`。拼写建议仅来自当前授权且已发布的工具。重新上线后应重新发现、预检再执行。单独授权的原生 MCP 代理仍可访问。
- 主网关将注册的 MCP 工具调用放入上游会话队列。出队、读取上游目录和派发工具前都核对该请求的授权和发布状态。若网关已切换发布版本，即使是其他工具变更，也要重新发现。授权按复核时的当前状态判断。直接 MCP 工具调用在派发前被拒绝时，返回 `executed=false` 以及 `publication_changed` 或 `authorization_view_changed`。诊断可能已有 `tool.execute`，但没有 `upstream.mcp`。组合调用中的单项未派发不能证明其余项都未执行。
- 平台组合读取会在后续读取和返回结果前复核授权。若此时发现撤权，响应为 `partial`，缺口原因为 `authorization_view_changed`。此时可能已有读取发生，不能据此推断整次请求未执行。先核对 `data.usage` 和诊断记录，重新发现授权目录后再决定如何续读。
- 下线或撤销提供方授权时，已经派发到上游的请求仍可能成功返回。按每次请求的终态分别判断。新请求的 `executed=false` 只适用于该请求，不能据此重放之前的调用。未收到先前调用的终态时，先核对诊断记录。
- 查询引用只绑定预检内容与来源版本，不能代替授权。授权变化后重新发现，只有目标工具仍可见时才重新预检和执行。不得因主网关拒绝就自动改用原生代理。

#### 表名错误时重新发现目录

查表结构、预检或执行因表名被拒绝时，先确认 `error.scope.executed` 为 `false`。网关核对报错路径及原表名后，可在 `_meta["data-gateway/recovery-tool"]` 提供同一连接当前授权的 `table-search/1` 公开名称。原始错误里的工具名属于上游服务，不能直接作为网关调用名。

参考客户端 `catalog_recovery_call` 处理查表结构失败的情况。重新获取目录，核对来源、角色链和精确输入契约，保留原来源及版本约束。表名有歧义时按原名检索，未知表时刷新目录。搜索下线或契约不匹配时停止。调用方仍需核对候选的完整表名、可读性和业务含义，不自动换表或重放查询。

#### 从执行入口核对预检

直接搜到独立结构化查询的执行工具时，沿已发布的 `companion_tools` 找到本服务的查询预检和来源说明，以操作角色和授权契约确认身份。关联提示可以双向出现，按任务所需角色选取，不能递归调用所有提示。预检不可见时停止需要预检的操作，不能借用其他提供方的同名工具或旧引用。重新上线后重新获取目录和预检计划。

当查询服务声明 `require_query_ref=true` 时，执行工具的 `expected_query_ref` 必填。客户端可能直接拦截缺参调用，此时应从当前授权路径定位预检工具。来源策略变化返回 `preflight_policy_changed`，需重新审阅来源。完整执行路径的必填声明与当前来源回执不一致时返回 `preflight_contract_mismatch`，检查服务版本和工作台发布的契约。仅探查元数据或预检时无需执行工具权限。

执行请求到达服务后若引用为空白或已失效，网关可在错误响应的 `_meta["data-gateway/recovery-tool"]` 中提示当前授权的预检工具。参考客户端 `preflight_recovery_call` 复核当前目录、执行与预检的关联、来源及未执行状态，只用调用方原请求和来源约束构造预检参数。校验失败即停止，不自动重放执行请求。

#### 主表字段依据变化后的查证

收到 `field_context_changed` 时，先核对原请求的 `expected_field_context_sha256` 和错误路径 `/request/expected_field_context_sha256`。只有 `executed=false` 且结果为空，才能按执行前拒绝处理。网关可通过 `_meta["data-gateway/recovery-tool"]` 提示同一提供方、连接和环境下当前获授权的 `table-description/1`。原生工具名可能与网关发布名不同，不自行拼接名称。

参考客户端的 `field_recovery_call` 从调用方保留的主表、列关键词及来源约束构造一次表描述参数。调用前复核当前授权路径和表描述的精确输入契约。不要从错误文本猜测关键词、改用关联表、删除版本约束或自动重发原查询。重新查证后仍须审阅字段含义，取得新摘要并重新预检。工具不可见、原关键词丢失或来源变化时停止。

若调用响应丢失，在原调查绑定下查回执行回执。只有明确记录 `field_context_changed` 时按上述方式复核。脱敏日志不保留表名、关键词或摘要，不能用于复原请求。若为 `query_rows_discarded_schema_unverified` 或 `query_rows_discarded_source_changed`，查询已经执行，结果已丢弃。状态未知时也不要自动重发。

#### 外部 MCP 的中文搜索提示

提供方可在工具的 `_meta["data-gateway/capability"].semantics` 下声明 `search_aliases` 和 `applicable_questions`。每个字段接受 1 至 6 条非空可打印文本，单条上限分别为 48、128 字符。网关导入时按字段检查、去除首尾空白并去重。无效字段整组忽略，刷新时撤回已删除的提示。授权目录只展示已发布且可见工具的提示。提示仅用于候选检索，不能授予权限、指定执行路径或替代操作角色、来源说明与精确契约。

提供方还可以在同一位置成对声明 `prerequisites` 和 `out_of_scope`，分别说明调用前提和结果不能支持的结论。每个字段均为只含一条非空可打印文本的数组，最多 128 字符。两项任一缺失或格式不符时，导入器忽略这对条件，仍单独校验搜索词和适用问题。

在 Capstone 搜索结果中查看 `published_selection.fields`。如果有条件被省略，先读取精确契约。提供方说明只帮助选择工具，授权仍以当前可见目录和服务校验为准。例如，指标定义提供单位与编码，具体时间窗是否有记录需另查。查询预检提供扫描风险，不能用它代替执行结果。

#### 单文件现场检查工具

在网关仓库运行 `make capstone-field-check`，将 `dist/data-gateway-check.pyz` 和 `dist/data-gateway-check.pyz.sha256` 交给现场人员。工具只包含检查代码，不含网关实例文件、数据、凭据、第三方依赖或 Capstone 软件。目标机使用已安装 Capstone 客户端及其依赖的 Python 3.12 或更高版本，无需安装业务数据网关或访问外网。

在接收目录中将 `CAPSTONE_PYTHON` 设为该解释器的绝对路径，`CONNECTION` 指向现场私有连接文件，`RECEIPT` 设为新回执路径。以下命令以达梦生产环境为例，运行前按现场实际环境选择参数。

```sh
sha256sum -c data-gateway-check.pyz.sha256
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz doctor
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz sources --connection "$CONNECTION" --expect live_production > "$RECEIPT"
```

来源回执通过 `publication_sha256` 绑定网关当前授权目录的 `publication_revision`，与实例、授权视图及工具契约指纹分别核对。即使工具名称和单工具契约相同，发布规则变化也可能使回执失效。仅发布版本变化时，使用旧基线会返回 `publication_mismatch`，在调用数据服务前停止。若在读取服务说明期间发生变化，工具丢弃本次说明。请重新生成并审阅来源回执，再核对配对和结构。旧版回执缺少该指纹，升级时需重新生成。发布版本反映当前目录内容，不能证明服务持续在线，也不代表数据快照版本。

校验失败时停止。macOS 使用 `shasum -a 256 -c data-gateway-check.pyz.sha256`。自检只检查客户端导入与所需接口，不访问网关。检查来源回执中的环境、服务和来源指纹，确认 `stop_reason` 为空后，用现场任务提供的 `TERM` 探查授权目录。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --term "$TERM"
```

`sources`、`pair`、`schema` 分别对应下文三个同名源码检查命令。只需单独核对配对时使用 `pair`。需要聚合预检时给 `schema` 增加下文的字段、窗口和 `--preflight` 参数。此包不提供合成数据执行与复算选项。退出码 2 表示参数有误或检查未通过，结合标准错误或回执中的 `stop_reason` 处理。不要把空结果解释为业务不存在。

#### 现场命令异常停止

命令解析成功后，若检查因异常中止，标准输出提供 `scope=field_check_stopped` 的 JSON 回执，退出码为 2。先读 `command`、`stop_reason` 和 `next_action`。回执不含异常原文或部分发现结果，不能用作下一步的来源或目录基准。`automatic_retry_allowed=false` 表示停止自动重试。若 `result_unknown=true`，先核对原调用结果。缺少这一标志也不能推断调用未发生。

| 停止原因 | 处理方式 |
| --- | --- |
| `invalid_receipt` | 核对输入文件、环境与基准。拒绝重复 JSON 键，重新获取完整回执。 |
| `gateway_arguments_invalid` | 核对当前输入契约及原任务要求的读取约束，避免原样重发。 |
| `gateway_connection_config_invalid`、`gateway_authentication_failed` | 分别检查连接文件和权限，或核对凭据与授权。 |
| `gateway_timeout`、`gateway_transport_failed`、`gateway_connection_failed` | 核对网关连接和服务状态。保留原任务停止状态。 |
| `source_description_unavailable` | 检查服务说明是否可用以及当前授权。该原因不能单独证明服务离线。 |
| `gateway_publication_changed`、`gateway_tool_not_admitted` | 重新审阅授权目录和来源，丢弃旧基准。 |
| `field_check_failed` | 未分类异常。在现场检查诊断信息，不向外传递错误原文。 |

#### 仅预检外键关联

将 `SOURCE_TERM` 设为能定位唯一源表的授权目录检索词，`TARGET_REF` 设为已核对的完整目标表名（含模式名）。源表须声明指向目标表完整主键的外键。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --term "$SOURCE_TERM" --foreign-key-target "$TARGET_REF"
```

工具按外键声明顺序预检左关联计数，核对请求指纹、两张表的结构及关联方向。没有来源版本号时，预检后再次读取外键及目标结构。此选项与聚合预检和目录关系核查分开使用。返回 `foreign_key_ambiguous` 表示同一目标有多条候选映射，需先核实业务含义。`foreign_key_unavailable` 表示当前授权元数据无法确认外键，映射快照也可能出现此结果。

成功回执的范围为 `authorized_foreign_key_preflight_only`。回执包含字段对数、指纹、扫描风险和复查状态，不带表名、列名或可执行的查询引用。全程不执行数据查询，不能据此确认关联基数或业务数据正确。

#### 按业务目录声明核对外键

已从 `pair --list-objects` 取得目录回执时，可以直接用对象类型和关系标识核对，无需提供物理表名。将 `DIRECTORY` 指向该回执，使用其中的 `OBJECT_TYPE` 和 `RELATION`。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --directory-receipt "$DIRECTORY" --object-type "$OBJECT_TYPE" --relation "$RELATION" --require-relation-fk
```

此模式要求关系只指向一个对象类型，且目录明确声明源字段和目标身份字段。即使多条外键指向同一张表，也仅接受与目录两端字段完全一致的唯一声明。当前目录定义单字段关系，复合键请使用上节的独立外键预检。旧目录缺少目标字段时返回 `relation_key_unavailable`，多目标时返回 `relation_target_ambiguous`，配对不符时返回 `relation_foreign_key_mismatch`。不能同时指定 `--foreign-key-target` 或聚合预检。

成功回执中 `evidence_binding.directory_foreign_key_matched=true` 表示两项元数据声明相符。`relationship_verified` 仍为 false，全程不读取业务行。未指定此选项时，原有 `--relation` 继续只核对字段和目标结构。

#### 现场核对数据库驱动

在已能导入 Capstone 客户端的网关项目环境中，指定现场连接文件 `CONNECTION` 和本次新建的回执路径 `RECEIPT`。以下示例适用于现场明确要求达梦且环境声明为 `live_production` 的场景。先核对来源回执，再执行配对。若有多个来源，配对时用 `--source-sha256` 指定已核准的来源指纹。

```sh
.venv/bin/python -m scripts.check_capstone_sources --connection "$CONNECTION" --expect live_production > "$RECEIPT"
.venv/bin/python -m scripts.check_capstone_pair --connection "$CONNECTION" --expect live_production --baseline "$RECEIPT" --expect-driver dameng
```

#### 按任务核对可见路径

在上面的配对命令后增加 `--purpose` 可单独核对本次任务所需的角色与输入契约。除显式使用 `--list-objects` 外，三种模式都只调用服务说明，不查业务对象、表结构或记录，也不提交查询预检。配对失败不会自动改用其他模式。

| 参数 | 目录服务需要的角色 | 查询服务需要的角色 |
|---|---|---|
| `--purpose metadata` | 对象类型发现 | 表搜索、表描述 |
| `--purpose preflight` | 对象类型发现 | 表搜索、表描述、查询预检 |
| `--purpose full`（默认） | 对象类型发现、对象查找 | 表搜索、表描述、查询预检、查询执行 |

`requested_purpose` 记录检查范围。成功后，`checked_policy` 分别报告目录和查询服务是否强制读取约束。仅 `full` 报告执行端是否强制预检引用。值为 `false` 表示服务允许省略，`null` 表示来源回执缺少该声明。配对成功不代表已启用强制策略。若任务要求服务端强制执行，请确认对应项为 `true` 后再继续。使用 `--list-objects` 时只接受 `metadata`，省略参数时自动采用该范围，成功输出仍为独立的目录回执。

来源回执会保留服务声明的 `require_read_constraints`。复核时若策略改变或消失，则返回 `read_constraint_policy_changed` 并停止。旧回执未记录策略而当前服务要求强制校验时，也必须重新审阅来源。服务端缺参拒绝在调查证据中归类为 `input_validation`。

配对和结构核查会按来源回执中各提供方的策略，逐项核对本次路径上业务工具的 `inputSchema.required`。强制模式要求三项读取约束全部必填，普通模式允许全部省略。若声明与发布契约不符，返回 `read_constraint_contract_mismatch`。即使重新生成了来源回执，也需要在工作台核对上游实例、预览和刷新工具契约后再重新发现。检查只覆盖本次路径，不能从仅查元数据的结果推断执行工具也已同步。

来源回执对已声明的驱动保存 `driver_sha256`。后续声明改变或消失时返回 `driver_changed`。旧回执缺少该指纹时无法追溯驱动变化，现场应重新生成。配对时指定的驱动必须由两端分别声明，缺失或不符时分别返回 `driver_unavailable` 或 `driver_mismatch`。未指定驱动时，两端声明不一致也会停止，两端均未声明时只做兼容性配对。

这两步只调用服务说明并核对授权目录和契约。即使配对成功，也不能证明两端连接同一物理库、快照一致或业务数据正确。达梦尚不支持 SQLite 文件版本校验，要求该保障的任务仍须停止。

#### 多个来源时核对候选服务

未指定来源和服务时，`pair` 遇到多个来源会返回 `source_selection_required`。查看 `candidate_sources`，每项包含已审阅的 `source_sha256`、两类服务指纹 `candidate_services` 和同源候选组合数 `pair_count`。该步骤仅检查当前授权目录，不调用服务工具。`pair_count` 只统计当前请求的用途。每个来源的 `role_pair_counts` 分别统计三种用途的候选组合。单一来源无法唯一配对且未指定服务时，回执顶层也会给出这些计数。例如只有 `metadata` 非零时，当前可见的角色路径只支持进一步核对结构探查。计数为零也可能源于角色歧义、标识重复或工具未发布，无法仅凭计数判断权限或业务数据是否存在。

- `pair_count` 为零时，检查该来源的工具发布、角色声明及服务实例标识。不要拼接不同来源的目录和查询服务。
- 即使只有一个来源有候选，也要核对任务和来源回执后显式指定 `--source-sha256`。候选尚未通过精确契约、驱动或实时身份复核。
- 仅列出能与同源另一实例组合的服务。一个服务指纹在同一来源对应多个提供方时，该指纹不参与候选。两类列表如有重叠，选取时必须使用两个不同的指纹。

#### 同一来源有多组服务时选择实例

普通 `pair` 或 `pair --list-objects` 返回 `no_unique_pair` 时，查看 `candidate_services.directory` 和 `candidate_services.query`。这两组指纹只表示授权目录中存在相应的角色路径。此时工具尚未核实候选服务的精确契约和当前来源声明。列表为空也可能表示缺少所需角色。不能按排列顺序选取实例。

部署多个同类电科院 MCP 时，每个服务的配置文件应分别设置唯一的 `provider_id` 和 `instance_id`。前者与网关注册时填写的提供方标识一致，后者用于服务指纹核对。未设置 `provider_id` 时目录和查询服务分别声明 `epri-catalog` 和 `epri-query`。只在工作台更换注册名会导致上游分类被拒绝，预览时应核实分组。连接同一来源时保留相同的 `source_id`，多个实例不能充当独立数据来源。

将指纹与已核准来源回执中同一 `source_sha256` 下的 `descriptions[].service_sha256` 及现场服务配置核对。确认用途后，按目录服务在前、查询服务在后的顺序指定两个服务指纹。多个来源时仍须指定来源指纹。下例沿用前文的生产环境参数。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz pair --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --source-sha256 "$SOURCE" --pair-services "$DIRECTORY_SERVICE" "$QUERY_SERVICE"
```

`pair --list-objects` 和 `schema --from-pair` 均可沿用相同的 `--pair-services`。使用 `--directory-receipt` 核对对象时，工具自动沿用已审阅的目录和查询服务指纹，无需重复填写 `--pair-services`。若显式填写，必须与回执一致。来源回执覆盖多个来源时，仍须显式指定 `--source-sha256`。选择只缩小本次查找范围。若同一指纹对应多个提供方、任一服务已不可见、来源不同或授权视图变更，检查停止，不自动切换到其他实例。

#### 用已核准的双服务回执直接探查

现场有成对的目录和查询服务时，可以在审阅来源回执后用 `--from-pair` 合并配对和表结构核查，省去手工复制查询服务指纹。下面的 `TERM` 来自现场任务。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --query "$TERM"
```

同一来源必须有唯一的目录和查询路径，且服务实例不同。工具按当前授权目录复核两端角色链、精确契约、驱动、来源和读取约束。回执中有多个来源时须补充 `--source-sha256 "$SOURCE"`。在选定范围内仍有多条可选路径时停止。当目录服务未授权时，可按下节显式指定经核准的查询服务。

工具按本次操作核对可见角色。下表省略两端都需要的来源说明角色。

| 操作 | 目录服务所需角色 | 查询服务所需角色 |
| --- | --- | --- |
| `pair --list-objects`、`schema --from-pair` 仅核对结构 | 对象类型发现 | 表搜索、表结构描述 |
| `schema --from-pair` 聚合或外键预检 | 对象类型发现 | 表搜索、表结构描述、查询预检 |
| 普通 `pair` 完整配对 | 对象类型发现、对象检索 | 表搜索、表结构描述、查询预检、查询执行 |

只看目录和结构时，无需开放业务记录查询。目录自身的表浏览工具不能充当第二个独立服务。元数据核查成功只表明本次所需的角色和契约可用。未授权预检或执行时，要求这些能力的操作仍会停止，工具不会自行降级或调整权限。

此模式允许下文的字段检索、关键词搜索和聚合预检，不调用业务查询执行，也不能与 `--service-sha256`、`--verify-synthetic` 或 `--reference` 合用。成功的结构和预检回执在 `evidence_binding` 中保留来源回执内容指纹、来源和查询服务指纹、环境及驱动。配对模式另含目录服务指纹。SQLite 的 `revision_sha256` 绑定查询服务本次目录与结构读取的版本，不证明目录服务读取过同版业务记录。达梦的 `source_revision_bound` 为 `false`。失败时丢弃部分证据，不输出绑定结果。

#### 按对象类型核对关系字段

未知对象类型和关系名时，先从已核准的双服务回执列出当前可选项。此步骤需要明确指定驱动。SQLite 会同时要求两端声明支持来源版本核验。将 `DIRECTORY_RECEIPT` 设为新的清单文件路径，与来源回执 `RECEIPT` 分开保存。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz pair --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --list-objects > "$DIRECTORY_RECEIPT"
```

普通 `pair` 只读服务说明。加上 `--list-objects` 后，工具还会调用目录服务的 `object-types/1` 并复核授权视图。先检查退出码和 `stop_reason`，配对成功后目录读取仍可能失败。成功时 `object_types` 仅列出目录可查的类型标识、显示名称和关系状态，不含表名、字段名或对象记录。空列表不代表现场没有业务对象。

`unavailable_type_counts` 按原因统计当前目录声明为不可查的类型数，不列出这些类型的名称、物理表或上游错误原文。统计只覆盖本次授权目录返回的条目。若已从任务中获知类型标识，`schema --from-pair --object-type` 会对该类型返回相应的 `stop_reason` 和 `next_action`，不会继续查表或取数。

| 原因 | 核查方向 |
|---|---|
| `source_table_not_discovered` | 当前可见目录未发现映射表。核对授权范围、模式名和对象映射，无法仅据此区分未授权和缺表。 |
| `source_table_ambiguous` | 多个表名与映射相符。核对完整名称和大小写。 |
| `source_not_connected` | 已登记来源尚不可读。检查数据源连接。 |
| `object_schema_not_supported` | 当前结构缺少映射要求的身份字段。重新核对列定义。 |
| `object_type_unavailable` | 服务未提供可识别的原因。先核实目录声明和来源。 |

旧版回执缺少原因统计，升级后重新运行 `pair --list-objects` 再使用 `--directory-receipt`。若服务同时声明可查和不可用原因，工具以 `invalid_object_mapping` 停止。

根据任务核对 `label`，用同一项的 `object_type` 设置 `OBJECT_TYPE`，按需从 `relations` 选择状态为 `schema_ready` 的关系名设置 `RELATION`。目录声明尚未核对查询侧授权，`query_schema_checked` 和 `relationship_verified` 均为 `false`。下例通过查询服务继续核对结构。提供 `--directory-receipt` 后，工具会在搜索物理表之前重新读取对象目录，自动核对已审阅的清单。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --directory-receipt "$DIRECTORY_RECEIPT" --object-type "$OBJECT_TYPE" --relation "$RELATION"
```

自动核对覆盖来源回执、两个服务、环境、驱动、对象清单、底层映射指纹以及 SQLite 文件版本。即使显示名称相同，映射或可比版本变化也会返回 `directory_receipt_mismatch`。此时重新发现并审阅清单，保留旧回执供比对。早期清单缺少 `directory_mapping_sha256` 时也需重新生成。成功回执记录清单内容指纹 `directory_receipt_sha256`。指纹用于一致性检查，不证明审阅者身份或达梦数据快照一致。省略该参数时只按本次授权目录发现，不核对历史清单。

只核对身份字段时省略 `--relation`。对象映射替代 `--query`、`--exact-table`、`--column` 和 `--term`。查询服务声明布尔参数 `exact_table` 时，工具用它精确定位目录指定的表，避免同名前缀的归档表干扰。旧服务仍要求搜索结果唯一且表名完全一致。工具从目录服务读取映射，向同来源的查询服务搜索完整表名并检查 `identity_fields` 和指定关系的 `source_field`。表名不一致或搜索结果不唯一时停止。SQLite 将目录映射返回的版本约束带到查询服务，达梦仅复核双方声明与当前可见结构。

使用 `--object-type` 时，回执中的 `directory_mapping_sha256` 记录本轮目录映射指纹。达梦缺少可比的数据版本，工具会在结构检查或聚合预检结束后再次读取目录并复核授权。若映射发生变化，返回 `directory_mapping_changed` 并丢弃本次结果。重新运行 `pair --list-objects` 并审阅映射后再继续。成功时 `directory_mapping_rechecked=true` 仅表示两次返回的映射一致。

达梦对象映射检查还会复核查询服务中源表和所选关系各目标表的列定义与主键。普通结构检查与聚合预检在复读目录后复核这些表，每张表在复核阶段只读一次。外键预检沿用预检前后的双端结构与外键检查。结构变更时普通映射返回 `mapped_schema_changed`，外键预检返回 `preflight_schema_mismatch`。请丢弃本次证据并重新发现。若表已不可见或身份字段缺失，按相应的读取或字段错误处理。复核后还要检查当前授权视图。

`mapped_schemas_rechecked=true` 仅表示两次读取的映射表结构一致，无法排除期间的短暂变化或记录变化，`source_revision_bound` 仍为 `false`。旧版服务可能返回缓存，请同步更新目录和查询服务，并重新生成达梦对象结构回执。SQLite 继续使用版本约束，不额外读取目录和映射表结构。

`schema_ready` 表示目录中的源字段和所有候选目标类型结构齐备。现场工具还在查询服务逐一核对源表关联字段和每个候选目标的身份字段，单次检查最多接受 5 个目标类型。自关联复用源表结构，多个类型共用同一张表时只读一次结构，分别检查各类型声明的身份字段。检查期间沿用同一来源、查询服务和可用的版本约束。

目录声明了 `target_field` 时，普通关系检查也要求该字段与每个候选目标的某个身份字段逐字相同。显式空值、大小写不符或只有部分目标匹配时，直接检查返回 `relation_key_unavailable`，目录清单也会拒绝矛盾的映射。源引用字段同时属于身份字段时只核对一次。成功回执中的 `target_field_checked=true` 表示查询服务的各目标表结构包含所声明的目标身份字段。旧目录未声明该字段时，普通检查保留 `target_field_checked=false`，不得据此推断连接键。使用旧关系回执进行预检前，请重新生成结构回执。

若查询服务无法读取某个目标表或返回的表名不符，检查以 `relation_target_unavailable` 停止。目标缺少身份字段时返回 `relation_target_fields_missing`。失败时不保留部分核对结果，也不继续聚合预检。成功回执中的 `target_types_checked` 统计目标类型数，`target_schemas_sha256` 绑定每个目标类型的表名、身份字段、列定义和主键。工具未查具体记录，不能证明目标唯一、关系成立、历史归属或电气连通。旧版目录缺少结构声明时请先更新目录服务。

#### 只查现场表结构

从本次来源回执中选取经核准的查询服务，分别将该行的 `source_sha256` 和 `service_sha256` 设为 `SOURCE` 和 `SERVICE`。用现场任务提供的表名片段或完整限定名设置 `TERM`，不沿用本地对象清单。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --source-sha256 "$SOURCE" --service-sha256 "$SERVICE" --query "$TERM"
```

工具按授权角色找到搜索与表结构入口，刷新目录，默认最多取两个候选。无匹配时检查现场命名与可见范围，多匹配时用更精确的限定名。默认仅唯一可读表进入字段和主键核查。工具不调用查询预检或执行，返回前复核授权视图与契约。命令行输出状态、来源绑定、表和结构指纹、字段数及主键列数，不输出原始标识。指纹仅用于同一来源与服务下的结构比较，不能证明业务语义相同。SQLite 还会绑定搜索与描述的文件版本，达梦没有跨调用快照保证。

已核对完整物理表引用时，可将 `--query "$TERM"` 换为 `--exact-table "$TABLE_REF"`，保留模式名及大小写。工具要求查询服务支持精确匹配，并在读取结构前逐字核对返回的表名。缺少该能力返回 `exact_table_unsupported`，不自动扩大检索范围。若服务已升级而契约尚未更新，先刷新授权目录并重新审阅来源回执。

如果业务方提供了字段清单但没有表名，可以省略 `--query`，重复指定 `--column`。例如将两个现场字段名分别设为 `KEY_FIELD` 与 `VALUE_FIELD`。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --source-sha256 "$SOURCE" --service-sha256 "$SERVICE" --column "$KEY_FIELD" --column "$VALUE_FIELD"
```

先确认搜索契约支持 `required_columns`，再按全部字段精确匹配，区分大小写。匹配多表时可以同时提供 `--query` 缩小范围。表结构返回后再次逐项核对字段，若字段已消失则停止。字段同名不能证明单位、统计粒度或业务含义一致。

当任务只有业务关键词时，智能体可从问题中提取 1 至 5 个有区分度的词，先确认搜索契约支持 `metadata_terms`。现场探查命令可以只传关键词，也可配合 `--query` 或 `--column`。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --source-sha256 "$SOURCE" --service-sha256 "$SERVICE" --term "$SUBJECT" --term "$MEASURE"
```

每个词都要在同一张表的元数据中按字面命中，不会自动翻译、扩展同义词或搜索业务记录。达梦检索表名、列名和两者的注释，SQLite 仅检索表名和列名。搜索结果的 `metadata_matches` 按从零开始的词序号给出一处匹配依据。命令行回执仅保留匹配来源类型。注释命中是服务声明的线索，客户端只能复核表名和列名，无法独立核实注释。即使只返回一张表，也需单独确认业务口径。没有命中不能推断现场没有该业务。

**原生 MCP 在多列间继续查证。** 当表描述中的 `field_candidates.numeric` 或 `field_candidates.calendar` 为 `multiple` 时，先在 `table-description/1` 的精确输入契约中确认支持 `numeric_terms`、`calendar_terms`。沿用授权表的完整 `table`、已核准的来源约束和可用版本，分别传入数值指标与日期口径的字面关键词数组。每组最多 5 个词，所有词须命中同一列的列名或达梦列注释。表搜索的 `metadata_matches` 可能跨列，不能代替这一步。

仅在 `field_matches` 中对应角色的 `status` 为 `unique` 时取 `column`。按 `matched_on` 核对各词的匹配依据，`column_comment` 仅代表服务报告注释命中。再用授权列定义复核名称、类型和主键，按业务要求确认单位及时间口径。可把确认的原始列名交给现场工具的精确字段选项。若服务缺少新参数，则从当前可见列定义人工核对。遇到 `schema_changed` 时丢弃旧候选，重新发现。

现场包支持同样的按列核对。下例从主题、指标和日期口径出发，无需预设表名、列名。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --term "$SUBJECT" --numeric-term "$MEASURE" --calendar-term "$DATE_ROLE" > "$SCHEMA_RECEIPT"
```

`--numeric-term` 和 `--calendar-term` 各可重复 1 至 5 次，同一角色不能同时指定名称、片段或类型唯一选项。若没有提供其他表搜索条件，工具用两组词和字段片段去重后检索目录，合计超过 5 个词时需补充表搜索条件。服务缺少所需参数时返回 `unsupported_contract`，不自动降级。此模式只允许元数据和预检。

回执的 `field_match_sources` 用 `numeric` 和 `time` 记录各词命中依据，`field_terms_sha256` 绑定按角色分组且去除首尾空白的原始词序。回执不输出关键词、列名或注释。确认后沿用原命令并追加 `--schema-receipt "$SCHEMA_RECEIPT" --preflight avg --window "$START" "$END"`。即使仍选中相同字段，换词后也需重新审阅。

SQLite 依据全部列名复核命中数和类型。达梦允许列注释补充命中，工具会在返回前重查本轮已比较的表，发现结构或命中证据变化时以 `field_evidence_changed` 停止。即使关键词仍命中相同列，达梦可见列注释改写也会改变摘要。错误的列名、类型、计数或匹配依据会触发 `invalid_field_evidence`。这些核对均不能独立证明业务语义。

按列关键词选择后，现场包会在预检请求的 `expected_field_context_sha256` 中传入表描述的 `field_context_sha256`。原生客户端须保留该值并在执行时传入同一请求和预检引用。服务会核对主表引用、全部列定义、主键和达梦可见列注释。发现 `field_context_changed` 时重新发现结构，勿删除约束后重试。执行后复核失败时丢弃结果，不自动重放。离线 `compare` 也会核对回执和结果中的同一摘要。该摘要不能证明业务数据未变化，也不覆盖关联表的注释。

当任务明确要求数值字段或时间字段时，可在上述搜索条件上追加 `--numeric-field "$VALUE_FRAGMENT"` 或 `--time-field "$TIME_FRAGMENT"`，也可同时使用。两者按字段名片段匹配，忽略大小写。这个模式最多比较 5 张候选表的结构，全部候选须在同一页返回。每种要求须在同一张表内唯一匹配，数值类型与求和、平均预检共用识别规则，时间类型限 DATE、TIME、DATETIME、TIMESTAMP，后三者可带 0 至 9 位精度声明。不会把文本列自动转换为时间或数值。

只有业务主题、没有表名和列名时，可以用 `--term` 缩小范围，再按声明类型寻找唯一候选。下例只读授权元数据。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --term "$SUBJECT" --unique-numeric-field --unique-time-field > "$SCHEMA_RECEIPT"
```

- `--unique-numeric-field` 要求表中恰有一个数值列。若该列参与主键，返回 `numeric_identity_requires_review`，防止把身份编号当作度量。主键列和其他数值列并存时也不会自动排除主键来消除歧义。
- `--unique-time-field` 要求恰有一个 DATE、DATETIME 或 TIMESTAMP 列。单独的 TIME 无法定位日期，不参与此模式。
- 每种类型可独立选择按类型、片段或精确名称查找。至少提供一个表、对象、关键词或列名线索。按类型查找只用于元数据核对和预检，不能触发合成执行。

`inferred_field_positions` 按类型列出推选字段在本次结构 `columns` 中从零开始的位置。按相同来源与结构指纹复核对应列的业务含义和单位，不能跨版本沿用位置。主题词可能只命中表名，唯一数值列也可能只是编码。确认候选后，可用原参数加 `--schema-receipt "$SCHEMA_RECEIPT" --preflight avg --window "$START" "$END"` 复核结构并生成预检。此过程不读取业务记录。

有已核准的列名时，使用 `--exact-numeric-field` 和 `--exact-time-field`。两者逐字匹配，保留大小写并复核声明类型。每种类型可独立选择精确名称或片段，不能同时指定两种方式。未指定完整表名或目录对象时，精确字段会与 `--column` 去重后一起送入授权目录，在分页前筛选，最多 8 个不同列名。已指定完整表名或对象时，工具直接核对该表的结构。

只知道列名片段时，可以直接从字段开始。下例不需要提供表名或完整列名。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --numeric-field "$VALUE_FRAGMENT" --time-field "$TIME_FRAGMENT"
```

仅提供字段片段作为搜索条件时，工具依次数值、时间取词，去除首尾空白、忽略大小写并去重，再用 `metadata_terms` 在分页前筛选。每个片段限 64 个字符。服务未发布该参数时以 `unsupported_contract` 停止。表名或注释命中仍须复核真实列名与声明类型。若提供了其他搜索条件，则沿用这些条件检索，再按字段片段核对结构。

核对多个字段时，先排除明确缺少任一必需字段或其类型不符合要求的表。例如，要求时间戳时，只有文本时间列的表即使包含多个数值候选，也不会阻断其他表的选择。其余表若有候选列类型未知，检查以 `field_type_unavailable` 停止。

若返回 `candidate_set_incomplete`，需缩小目录搜索范围。若返回 `field_not_unique`，应查阅授权结构并给出精确字段名。若返回 `table_not_unique`，需补充可区分表的条件。成功回执记录比较表数及匹配的字段类型。`exact_field_types` 列出采用精确匹配的字段类型，`field_bindings_sha256` 对实际选定的字段映射按键排序、紧凑 JSON、ASCII 转义后计算 SHA-256。映射键为 `numeric` 和/或 `time`，值为列名。回执不输出字段原名。唯一结构匹配仍须核实单位、时间口径和统计粒度。

#### 从唯一候选生成聚合预检

需要核对查询能否编译时，显式指定 `--preflight` 和一个数值字段。已核准表与列时可直接使用下列命令。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --exact-table "$TABLE_REF" --exact-numeric-field "$VALUE_COLUMN" --exact-time-field "$TIME_COLUMN" --window "$START" "$END" --preflight avg
```

分两步审阅时，先保存同一组筛选条件生成的结构回执。核对成功后再指定 `--schema-receipt`。例如在同一终端依次执行以下命令。

```sh
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --numeric-field "$VALUE_FRAGMENT" --time-field "$TIME_FRAGMENT" > reviewed-schema.json
"$CAPSTONE_PYTHON" -I data-gateway-check.pyz schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --from-pair --numeric-field "$VALUE_FRAGMENT" --time-field "$TIME_FRAGMENT" --schema-receipt reviewed-schema.json --window "$START" "$END" --preflight avg
```

使用 `--from-pair --schema-receipt` 时，工具会沿用结构回执中的目录和查询服务指纹。即使同一来源有多个查询服务，也无需再次指定 `--pair-services`。若手工指定的服务组合与结构回执不符，调用服务前即返回 `schema_receipt_mismatch`。同时提供的目录回执若指向另一组服务，则返回 `directory_receipt_mismatch`。基线包含多个来源时仍须显式指定 `--source-sha256`。原服务不可用时不会尝试其他服务。

工具重新发现并逐项比对完整结构回执，包括来源基线、表与结构指纹、字段绑定和可用的版本信息。重新发现成功但回执不同，返回 `schema_receipt_mismatch`，不提交预检。匹配成功时在 `evidence_binding.schema_receipt_sha256` 记录所用回执指纹。该核对仅绑定已审阅的元数据结果，无法证明数据内容未变化，也不代表业务口径、窗口或聚合操作已获确认。

下例按现场任务提供的时间范围预检平均值。只请求授权路径上的服务说明、目录、表结构和查询预检，不调用查询执行。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect live_production --expect-driver dameng --source-sha256 "$SOURCE" --service-sha256 "$SERVICE" --term "$SUBJECT" --numeric-field "$VALUE_FRAGMENT" --time-field "$TIME_FRAGMENT" --window "$START" "$END" --preflight avg
```

可选聚合为 `sum`、`avg`、`min`、`max`。时间字段和窗口必须成对提供。指定窗口时只选含日期的列，排除仅表示日内时刻的 TIME。边界使用来源本地日期（YYYY-MM-DD）或带日期的时间戳，含起点、不含终点。客户端接受空格或 T 分隔的时分、可选秒及最多 9 位小数秒，拒绝时区偏移和超过 9 位的小数秒。实际数据库能否保留该精度需现场核对。两者都省略时预检全表聚合。输出限制为一行，不能限制实际执行时的扫描量。

预检前后均复核授权目录。客户端核对请求、表结构、输出和未执行标记，缺少指纹或内容不一致即丢弃计划。服务明确禁止执行时以 `execution_risk` 停止，`execution_allowed` 缺失或类型错误时以 `preflight_evidence_mismatch` 停止。成功回执标记 `authorized_aggregate_preflight_only`，追加请求指纹、计划引用摘要 `plan_sha256`、扫描风险和未执行状态，不导出可复用的查询引用。旧服务缺少指纹时需先更新服务。聚合口径、数据覆盖和执行成本仍需独立验证。

#### 核对同一窗口的输入数量

当业务验收需要区分无记录、全空值和真实零值，或排查重复时间点时，在带窗口的 `schema --preflight` 命令上追加 `--with-counts`。它只生成预检，不触发取数，不能与 `--verify-synthetic` 合用。去重计数可能增加扫描、排序或内存成本，执行前需重新评估计划。未指定该选项时沿用原来的单指标请求。

使用该选项时，预检回执标记 `window_counts_requested=true`。授权客户端须按下列顺序在同一请求中提交四个聚合项，保持表、窗口、字段摘要和输出上限不变，并按新计划引用执行。不要将不同调用的汇总和计数拼在一起。

| 输出别名 | 聚合操作 | 字段 |
|---|---|---|
| `metric` | 已选的 `sum`、`avg`、`min` 或 `max` | `t.` 加数值列名 |
| `records` | `count` | `*` |
| `observed` | `count` | `t.` 加同一数值列名 |
| `distinct_times` | `count_distinct` | `t.` 加窗口时间列名 |

#### 离线核对现场聚合结果

现场人员先独立确定核对窗口、业务口径和基准明细，保存带窗口的 `schema --preflight` 成功回执。由已获授权的客户端按同一计划执行，保留原生查询返回的完整 `structuredContent` 对象（含 `status`、`provenance` 和 `data`）。这三个文件都留在现场受控目录，尤其是含查询引用的原始结果和含明细的基准。不要把凭据、完整 MCP 会话或网关日志作为输入。

```sh
"$CAPSTONE_PYTHON" -I -S data-gateway-check.pyz compare \
  --preflight "$PREFLIGHT" --result "$RESULT" --reference "$REFERENCE"
```

该命令只用 Python 3.12 及以上标准库，不连接网关、不执行查询。旧回执缺少计划摘要时须重新预检。检查会核对来源、服务、环境、表结构、字段、请求和计划摘要，并要求完整返回一行，输出列与预检逐项一致。执行回执只能核对调用状态，不能代替原始结果。SQLite 还须匹配文件版本，达梦须有执行后结构复核标记。摘要用于排查错配，无法鉴别伪造文件，也无法证明数据处于同一事务快照。

基准为 JSON 对象，字段如下，须全部提供。

| 字段 | 内容 |
|---|---|
| `source_sha256`、`service_sha256`、`data_environment` | 独立核准的目标来源与查询服务指纹、环境标签，与预检的 `evidence_binding` 对照 |
| `source_revision` | SQLite 使用准备基准时的 `sqlite-v1:…` 版本，达梦填 `null` |
| `table`、`numeric_field`、`time_field` | 完整表引用和两个原始列名，不加查询别名 |
| `op`、`window` | `sum`、`avg`、`min` 或 `max`，以及和预检相同的起止时间字符串数组 |
| `rows` | 该窗口的完整基准明细，每项为 `[来源本地时间字符串, 数值或 null]`，保留重复项，含起点、不含终点，越界即拒绝 |

数值可用 JSON 数字或十进制数字字符串，建议高精度值用字符串。有效数字位数和十进制指数绝对值均限制为 4096。复算忽略空值，空集或全空返回空值，零单独比较。按精确分数比较，无自动容差，数据库舍入也可能产生 `aggregate_mismatch`，需复核原始精度和口径。

带计数的预检会自动启用三项比对。工具按基准明细计算总行数、非空值数和不同时间点数，分别以 `record_count_mismatch`、`nonnull_count_mismatch` 和 `distinct_time_count_mismatch` 报告差异。时间点按来源本地日期时间比较，精确到纳秒，同一时刻的等价写法只计一次。只有汇总与三项计数都通过才返回 `window_counts_matched=true`。未启用计数的旧计划仍可核对汇总，该标记为假。若验收要求核对计数，应同时检查标记和退出码。

总行数为零表示筛选范围内没有记录。总行数大于零而非空数为零表示全空。两种情况下聚合值都应为 `null`。重复时刻可来自不同对象，不能据此自行删行。即使三项计数都一致，仍可能存在时间位置或明细内容差异，`coverage_verified` 保持为假。

返回码 0 表示已请求的核对全部通过，2 表示输入不合格或结果不一致。输出仅包含结论和停止原因。相同汇总可能对应不同明细，基准独立性、覆盖、单位、业务语义和生产验收仍由现场核准。

#### 从验证任务目录复算报告指标

对于本仓库验证客户端已完成且指定了数据环境的任务，可用报告中 `metrics[].id` 直接查证。该入口使用任务保存的原生预检和执行回执，无需手工摘录结果或重新连接服务。现场须独立准备上文定义的基准文件。

```sh
"$CAPSTONE_PYTHON" -I -S data-gateway-check.pyz compare-task \
  --task-dir "$TASK_DIR" --metric-id "$METRIC_ID" --reference "$REFERENCE" --require-trace
```

保留同一次运行的 `run.json`、`document.json`、`effective-requirements.json`、`discovery.json`、`evidence.json` 和 `mcp-trace.jsonl`。工具按指标指针定位执行结果，核对服务自述、来源与版本、预检、实际请求和输出，再按基准行复算。任务失败、证据失效、结果截断、引用错位或来源不符时停止。输出仅包含核验状态和原因。原始文件须留在受控目录，工具无法鉴别整套文件是否被伪造。

现场验收使用 `--require-trace`。工具核对客户端会话、连续序号、记录数量、分页目录及各次调用的授权范围、发布版本和工具契约版本，再将所选指标涉及的服务自述、预检和执行证据逐条与原始调用参数及结构化响应比对。通过时 `publication_trace_matched=true`。这只证明留存文件相互一致，不能证明当前仍有授权。记录缺失或不一致时返回 `invalid_task_trace`。带版本绑定的任务默认执行该检查。对未记录版本的旧任务，可省略该选项单独复算，结果中 `publication_trace_matched=false`。

支持直接引用单表单窗口聚合的数值指标，指针须形如 `/data/rows/0/输出别名`，不支持关联查询或额外筛选。允许单独返回一个汇总，或在同次查询中附带总行数、非空值数和不同时间点数。列别名和顺序可变。成功时退出码为 0，`task_metric_matched=true` 表示原始数值与复算相符。只有三项计数也通过时才有 `window_counts_matched=true`。未带计数的查询可能漏掉空值行而汇总不变。默认仅核对结构化数值，不判断正文、模型自主性或生产覆盖。

**核对交付文件中的指标展示**

保留同次生成的 `report.html` 或 `report.md`，在原命令上追加 `--display-reference "$DISPLAY"`。由现场核验方独立指定展示要求，`$DISPLAY` 文件只包含四个字段。示例中的编号和单位应按现场口径替换。

```json
{"id":"value","label":"窗口汇总","unit":"MWh","decimals":3}
```

`id` 必须与 `--metric-id` 一致，`decimals` 为 0 到 6 的整数。无单位时使用空字符串。工具先复算原始指标，再按验证客户端的千分位和舍入规则检查展示文本。HTML 核对指标卡、摘要和正文占位符。Markdown 核对摘要与正文，若指定指标没有出现在占位符中则返回 `metric_not_displayed`。Markdown 不生成独立卡片，标签仅与任务指标定义比对。

仅在退出码为 0、`task_metric_matched` 和 `display_matched` 均为真时认定本次双重核对通过。未要求展示核验或数值核验已失败时，`display_checked` 为假。展示定义不符返回 `display_definition_mismatch`，交付文件内容不符返回 `display_artifact_mismatch`。即使展示检查失败，已完成的数值与计数核验仍保留各自结果。检查针对原始报告模板中的文本，手工改版可能导致不匹配。工具不执行脚本、不判断浏览器可见性，也不核实单位本身的业务含义、手写结论或图表。其他指标只用于还原排版，需分别指定编号核验。

**复算二次计算指标**

命令不变，`--metric-id` 选取引用 `calculate` 结果 `/value` 的指标。由现场核验方独立确定计算口径，在 `--reference` 文件中提供对象，包含 `operation` 和按计算顺序排列的 `inputs`。每个输入可为上文的完整单窗口基准对象，也可为下一层计算对象。不要根据任务记录反填预期操作或输入顺序。

| 操作 | 基准输入与计算方式 |
|---|---|
| `difference`、`ratio`、`percent_change` | 两个输入依次为本期、基期。分别计算本期减基期、本期除以基期、比值减一再乘 100。后两项拒绝零分母，变化率还要求来源和服务一致 |
| `scale` | 一个输入，另提供数值字段 `factor` 作为乘数 |
| `sum`、`mean`、`min`、`max` | 一个或多个输入，按对应操作汇总 |

例如核验两个窗口的差值时，可将两份现场基准按本期、基期顺序组合为一个文件。在受控目录中执行以下命令。

```sh
"$CAPSTONE_PYTHON" -I -S - "$CURRENT" "$BASELINE" > "$REFERENCE" <<'PYREF'
import json, pathlib, sys
parts = [pathlib.Path(path).read_text(encoding="utf-8") for path in sys.argv[1:]]
print('{"operation":"difference","inputs":[' + ','.join(parts) + ']}')
PYREF
```

核验器逐项核对引用顺序、查询和基准，再按验证客户端的数值规则复算中间值及最终值。原始窗口聚合仍以精确分数核对，后续计算保留客户端浮点运算规则，未增加容差。部分结果、循环引用、输入次序不符、计算结果变化均会停止核验。只有所有原始查询都带三项计数且逐项相符时，`window_counts_matched` 才为真。核验通过不代表两个窗口的业务口径或单位具有可比性。

#### 核对智能体回答引用的单个聚合结论

如果需要验收回答中的数字，先用 `--with-counts` 预检。客户端保存原始结果文件，在回答生成时同步保存一份结构化结论。客户端负责在引用时计算文件摘要，智能体负责给出实际使用的字段、窗口、聚合操作、数据状态和数值。核验阶段不要从基准或查询结果反填回答。

```sh
"$CAPSTONE_PYTHON" -I -S data-gateway-check.pyz compare \
  --preflight "$PREFLIGHT" --result "$RESULT" --reference "$REFERENCE" --claim "$CLAIM"
```

`$CLAIM` 指向现场私有 JSON 文件，只接受以下八个字段。

| 字段 | 核验要求 |
|---|---|
| `result_sha256` | 所引用的 `$RESULT` 文件原始字节的 SHA-256 小写十六进制摘要。重排 JSON 或改变换行会使引用失效 |
| `table`、`numeric_field`、`time_field`、`op`、`window` | 与基准中的表、列、聚合和窗口逐项相同 |
| `state`、`metric` | 无记录用 `no_rows` 和 `null`，有记录但全部为空用 `all_null` 和 `null`，有非空值用 `value` 和未舍入的数值，零也归入 `value` |

先核对原始证据和基准，再核对结论。缺少计数时返回 `claim_requires_counts`。引用、上下文、状态、数值不符时分别返回 `claim_citation_mismatch`、`claim_context_mismatch`、`claim_state_mismatch`、`claim_metric_mismatch`。结论文件格式错误会返回 `invalid_claim`。即使 `aggregate_matched` 为真，仍须检查退出码为 0 且 `structured_claim_matched` 为真。该步骤不解析自然语言或判断业务口径，`business_answer_verified` 保持为假。

#### 合成环境中的同源复算

仅在隔离的 SQLite 合成环境中使用 `--verify-synthetic`。使用该环境新生成的授权回执和对应指纹。下例会读取时间窗内的合成明细并执行聚合。

```sh
.venv/bin/python -m scripts.check_capstone_schema --connection "$CONNECTION" --baseline "$RECEIPT" --expect synthetic --expect-driver sqlite --source-sha256 "$SOURCE" --service-sha256 "$SERVICE" --term "$SUBJECT" --numeric-field "$VALUE_FRAGMENT" --time-field "$TIME_FRAGMENT" --window "$START" "$END" --preflight avg --verify-synthetic
```

两项请求分别预检。明细只取数值和时间列，最多 1000 行。每次执行前复核授权目录，携带各自的查询引用和同一个文件版本。预检为高扫描风险、明细被截断、版本变化或授权失效时停止，不自动重发。停止回执不代表没有执行过部分请求。

客户端核对每条时间、总行数和非空行数，再按返回数值的十进制表示用有理数复算。严格比较不使用容差，数据库舍入可能导致不一致，需再核对精度。回执用 `empty`、`all_null`、`zero` 和 `nonzero` 区分结果，不含明细、指标值或查询引用。通过仅说明本次同源明细与汇总一致，不能证明源数据完整、业务口径正确或独立来源一致。

#### 用预先准备的基准检查共同漏数

如果明细和汇总同时漏掉相同记录，同源复算仍可能通过。可在上述合成验证命令中追加 `--reference "$REFERENCE"`，用独立准备的测试输入核对明细。单独传入基准不会开启取数。基准文件只由客户端读取，不发送给服务，也不写入回执。

基准为 JSON 对象，须包含以下全部字段。

| 字段 | 取值依据 |
|---|---|
| `source_sha256`、`service_sha256` | 已核准的合成来源和查询服务指纹 |
| `source_revision` | 测试库准备完成时的文件版本，可用 `watch_sqlite` 的 `guard()["expected_source_revision"]` 获取 |
| `table`、`numeric_field`、`time_field` | 预期的完整表引用、原始数值列名、原始时间列名，不含查询别名 |
| `op`、`window` | 预期聚合操作和与命令行一致的起止时间字符串数组 |
| `rows` | 预期窗口内的全部 `[时间字符串, 数值或 null]` 对，最多 1000 条，保留重复项 |

测试输入应在调用前确定，不能从本次响应反推。基准文件里的小数与科学计数法按原始十进制数值逐项比较。例如 `1.0` 与 `1` 相等，`1.00000000000000001` 与 `1` 不等，`1e-400` 与 `0` 不等。若基准在写入文件前或明细在服务返回前已经舍入，工具无法恢复丢失的精度。范围不符时在执行前停止。比对忽略行序，时间字符串须完全相同，每个时间和值的组合须出现相同次数。明细有差异时返回 `reference_rows_mismatch`，不再执行汇总。成功后的 `reference_rows_matched=true` 仅表示提交的测试基准一致。工具无法验证文件来源的独立性，`independent_source_verified` 保持为假。

#### 目录与查询服务之间的版本核对

本地 SQLite 联调先核对两个服务各自的实例身份、来源名称和实际文件绑定。在同一组取数中，从首次依赖文件的目录或查询响应开始，逐次核对 `data.source_revision`。目录对象、区域成员、指标定义、两端表结构、查询预检与执行都参与比较。服务说明及静态区域发现和解析跳过。若预检版本不同，停止执行，重新查目录并预检。不得仅凭目标对象名称、编号或总量未变就沿用此前的目录。

`sqlite-v1` 比较仅适用于同机同一组文件，不能用来比较不同主机的副本、达梦连接或其他网关工具的版本。服务授权、区域分页引用与单次查询绑定仍须各自验证。

若任务还要直接读取本机 SQLite 复算，在首次直接读取前就记录文件版本，不能等到首次 MCP 响应才确定基准。联调驱动用同一组只读连接分别跟踪元数据和业务库的 `PRAGMA data_version`。连接之间不比较该数值。每次调用前后及生成回执前复查，任一来源变化就废弃整次核验。此检查限于能直接访问本机副本的验证驱动，远程调用者不能据此推定跨服务事务一致性。

#### 明细与汇总之间中断

1. 核对服务、来源和驱动。独立 SQLite 查询服务返回的 `data.source_revision` 用于比较同组明细与汇总。每个请求仍用自身预检返回的 `query_ref` 执行。将版本与明细保留在受控工作区，未取得汇总时标为未完成。
2. 收到 `service_busy` 且 `error.scope.executed=false` 后，服务恢复时显式重新预检缺失的汇总。仅当版本仍相同才补取汇总，执行响应也要再次核对。若结果未知，先查证，禁止自动重放。
3. 若标记缺失、无效或改变，停止合并。先前证据仅供查证，重新开始整组取数。行数、非空数与合计相同也可能对应不同明细。文件版本相同不能证明共享事务快照。该校验由本仓库 Capstone 联调驱动执行，正式智能体须独立实现。

#### 上游会话中断

主网关通过会话池调用原生工具时，可按请求标识查看诊断终态。以下原因来自网关，不能作为业务缺测证据。

| 诊断原因 | 含义 | 处置 |
|---|---|---|
| `mcp_connect_failed` | 派发前的连接或发现失败，有限重连仍失败 | 检查服务就绪状态，恢复后重新发起请求 |
| `mcp_session_lost_before_dispatch` | 连接任务退出，当前请求尚未进入原生工具调用 | 服务恢复后可发起新请求 |
| `mcp_execution_unknown` | 已进入原生工具调用，无法确认上游是否执行 | 网关不自动重放。按业务凭据查证执行结果，避免重复操作 |

`upstream.mcp` 记录原生工具调用。排队、连接和工具发现期间可能没有该事件。仅凭事件缺失不能推断请求未执行，须核对终态原因。

#### 区域成员与分组计数

- 先用目录服务解析区域范围。读取成员时从首页保留 `scope_ref`，续页传 `expected_scope_ref` 并按 `next_offset` 前进。若返回 `region_scope_changed`，停止拼接并从首页重新查证。分页过程中检查根节点、来源、总数和每个成员的对象标识，名称不能充当唯一键。
- 根节点也计入成员总数。下级按父级字段逐层核对，第一层按根标识过滤，第二层和第三层分别自连接一次和两次。当前结构化查询最多允许两次连接，更深的层级不能据此认定完整。多个根有重叠时需单独处理去重，不能直接相加。
- 每层先按对象标识核对成员与父级关系，再按父级比较记录数和去重标识数。若两者不同，应先排查重复记录和连接放大。即使二者相同，也要检查每个成员是否属于正确的父级。
- 查询结果有截断时不能将已返回的组当作完整集合。调整范围或上限后重新预检，用新引用执行。当前目录的父子关系不能证明历史归属、运行状态、量测覆盖或业务可加性。

#### 从机组清单核对厂站归属

- 先确认两个服务和设备清单使用同一来源，并检查当前查询契约是否支持 `in`。将已验证的机组标识去重后分批，用 `t.ID` 过滤。一次请求的所有 `in` 数组合计最多 100 项，不能传空数组或空值。每批独立预检并使用本批查询引用。输出行数上限无法限制扫描量。
- 从机组的 `ST_ID` 同时左连接电厂和变电站的 `ID`，分别读取 `CONNECTIVE_PG_ID` 和 `PG_ID`。先检查两类厂站合计只有一个匹配，再判断电网归属。提前按区域过滤可能掩盖跨区重号，内连接可能丢失无匹配的机组。
- 逐批检查截断、缺行、重复行、标识集合和归属路径。出现歧义或缺失时不得宣称整份清单归属已确认。复验脚本见 [本机设备查证](../validation/2026-12-13-agent-benchmark.md)。

#### 变压器绕组的两条厂站路径

主网关的 `get_business_object` 对已解析的绕组返回 `data.station_check`。使用 `winding_station_ref` 和 `transformer_station_ref` 比较完整厂站引用。主变引用见 `transformer_ref`，主变侧证据见 `transformer_station_status` 和 `transformer_station_evidence`。直接关系仍在 `data.relations`，并未自动选定归属。

| 核对状态 | 处理 |
|---|---|
| `consistent` | 两条引用一致。该结果不能证明电气拓扑或历史归属。 |
| `conflict` | `partial`，缺口为 `winding_station_conflict`。用两条引用分别读取厂站及其电网关系。 |
| `unverified` | `partial`，缺口包含 `winding_station_unverified`。先检查直接关系的缺口和主变侧解析状态，无法唯一解析时保留待核。 |

执行中若检测到 `source_changed`，重新读取绕组详情。独立目录服务的契约只承诺直接关系，需分步核对。

从绕组读取直接关系 `station` 和 `transformer`，再从主变读取 `station`。结构化查询保留绕组的 `ST_ID`，按 `TRANSFM_ID` 左连接主变的 `ID`，另取主变的 `ST_ID`。两侧分别在电厂与变电站中核对唯一身份，再沿各自的电网字段判定范围。两个直接关系分别解析成功，仍可能指向不同厂站。

- 厂站或电网不一致时，保留两条路径和差异数。分级汇总时单列待核项，避免按两条路径重复计数，也不要自动指定其中一条为权威归属。
- 主变和绕组分别发现指标。绕组的分钟映射不能用于主变。核对年度记录数时按来源区分，宽表行数不能换算为有效分钟数。没有匹配行的结论应限定到已查对象、分区和副本。
- `minimum_missing_record_slots` 只衡量首末记录之间的缺口下界。回答全年覆盖问题时，另查年初至首条、末条至年末的缺口，分别报告无记录和已存空值。跨年对照先核实对象、指标和来源一致。范围外对照只验证查询路径，不能代表区域内设备。

#### 机组指标定义与时窗证据

- 机组指标须同时满足有效对象定义 `1101 / GENERATOR`、量测对象编码 `1101` 和对象表 `SG_DEV_GENERATOR_B`。仅有表名可能混入电网定义。若返回 `metric_object_binding_unverified`，应先核对对象字典，不能以同名或同表指标替代。
- 查询指定编码未返回定义时，只能说明当前对象没有匹配的定义。已返回且未作废的定义若没有 `query_options`，说明当前没有可用的查询映射。单位未确认时保留缺口。独立目录返回的定义也不证明总线可读。
- 有映射时，按采样间隔选择引用并核对来源、时窗、分区和实际样本。只有已执行且完整扫描的相应时窗才能支持无样本的判断。缺少分区、读取中断、无效点或缺点都应保留具体缺口。电厂曲线不能代替单台机组曲线。

- 来源发现若有 `missing_annual_partition`，保留可用分区的证据并列明 `missing_tables`。此时 `scan_complete=false`，日报 `all_windows_queried=false`。历史索引中的 `legacy_scan_flag_corrected` 表示按原记录的缺表清单修正旧标记，未重新查询源库。
- 扫描完整与样本完整分别判断。按来源分别报告期望点数、有效点、空值和缺点。即便另一个来源覆盖完整，也不能替代当前来源的空值。

#### 年度记录与实际样本覆盖

1. 调用 `get_metric_availability` 时按年份、来源分别读取 `record_count` 和首末记录时间。遇到 `partition_missing` 或 `partition_not_connected`，工具返回 `partial`，保留已读取年份。只有已连接并完成查询的年份才可能返回 `no_matching_records`。
2. `record_interval_seconds` 是存储记录间隔。宽表按桶计，长表按原生采样间隔计。`record_span_slots` 为首末记录之间含两端的预期位置数，不含首条之前和末条之后。端点无法解析、未对齐或不确定时，位置数和缺口下限都返回空值。
3. `minimum_missing_record_slots` 取位置数减记录数与零的较大值。它只给出缺失位置的下限。重复记录可能掩盖缺点，整桶为空也计作一条记录。下限为零时仍需按目标时窗调用 `discover_metric_sources`，核对缺点、空值和来源。禁止按首末跨度计算有效分钟覆盖率。
4. 全年问题读取各来源的 `calendar_year_bounds`。按映射时区从当年元旦零时算至次年元旦零时，不含右端。全年有 `record_slots` 个记录位置。`leading_missing_slots` 和 `trailing_missing_slots` 分别计入首条之前与末条之后的位置，两者加上首末之间的缺口下限即 `minimum_missing_slots`。端点无法核实或越出分区年时，整个对象为 `null`。该统计仅适用于所查分区，不能排除其他分区存有同年的记录。
5. 若已确认年表每行代表一小时，且 `V00` 至 `V59` 是 60 个分钟字段，可按对象、指标过滤并按来源分组。每批同时查询总记录数和各列非空数。核对两批来源集合、记录数和来源版本后再合并。零计入非空值。仅按已返回的记录计算空值个数，缺失的整小时单独列出。
6. 逐列计数无法还原每个小时的空值分布。要报告全空小时或部分空值小时，须另行逐行核对分钟字段和时间戳唯一性。非空数不代表数值质量合格，不能据此代替分钟时窗核验或推算机组出力。

#### 原始序列和统计的空窗处理

| 缺口原因 | 证据和处理 |
| --- | --- |
| `missing_annual_partition` | 请求范围缺少年度表。查看 `scope.missing_tables`，保留可读区间的有效点，不能推断整个时窗无记录。 |
| `no_records` | 当前对象、指标、来源和时窗未观测到样本，不能外推到其他来源或时窗。 |
| `no_valid_samples` | 收到样本但有效点数为零。核对 `received_points`、`valid_points` 和分来源覆盖报告，禁止按零出力处理。 |

没有有效值时查询返回 `unavailable`。跨年仍有有效点时保留这些点并返回 `partial`。统计外层可能只提示 `query_partial`，具体缺表范围见对应子结果的 `gaps`。有效零值参与计数。

数据库原始序列读取 `calculation`，统计请求读取对应子结果的 `calculation`。其中 `invalid_points` 为收到但无效的点数，`unobserved_points` 为预期采样网格上未收到点的位置数。旧字段 `missing_points` 保留预期点数减有效点数的口径，最小为零。偏离网格的点单列于 `off_grid_points`，不能填补网格上的缺口。对齐桶的同名字段口径见下节。

#### 多来源对齐和日报复查

- 对齐时按每个请求的指标引用和来源标识检查 `series`。即使一条序列没有有效值，也要保留该序列。对齐桶中的 `invalid_points` 记录已观测但无效的点，`missing_points` 记录没有观测点的位置。缺表或读取失败时，还需按该序列的 `gaps` 判断原因。
- `common_coverage.complete_bin_indices` 是所有请求序列均完整的时间桶序号，从 0 开始。同一时刻某个来源缺点或无效时，其他来源的有效值只能用于各自的独立结果。
- 日报的 `all_windows_queried` 表示请求时窗是否都完成扫描。判断样本覆盖仍要看每个来源的 `coverage`。命中缓存时沿用原始查证结果及其来源时间，不能当成重新读取。

日报的 `data.items[]` 和历史索引的 `data.entries[]` 都提供 `assessment`。先读取本窗 `scan_complete`，再按 `sample_status` 判断。字段解释可从两个工具的 `usage.sample_quality` 获取。

| `sample_status` | 可用结论 |
|---|---|
| `complete` | 本窗已报告的来源均完整。不能据此推断其他来源存在或所有日期都覆盖同一批来源。 |
| `incomplete` | 扫描完成，至少一个已报告来源采样不完整。按来源核对缺测、空值、重复和偏离采样网格的点。 |
| `no_records` | 扫描完成且没有返回来源。不能将该窗作为零值参与计算。 |
| `unverified` | 未能核实覆盖。检查 `result.gaps`、`result.data.missing_tables` 和来源的 `coverage.reason`，不要推断无业务记录。 |

`reported_sources` 和 `complete_sources` 分别统计该窗返回的来源和其中证实完整的来源。旧回执缺少来源列表时，两项均为空。历史索引仅解释原观测，`live_data_revalidated=false`。需要重新读取时用日报 `cache_mode=refresh`。跨年窗口若前一天没有记录、后一天缺年表，只能对前一天报告无记录。

#### 按来源复算发电有功日均值

以北京时间自然日、等间隔一分钟的 MW 采样为例。先核对指标、单位、来源、采样网格和版本。每个来源单独计算，零值参与，空值和未观测位置不补零。出现重复、冲突或偏离网格的样本时先核对质量，不套用以下核验结果。

- **各来源有效分钟均值**。分别请求 `query_object_series` 的小时和日统计，取 `count` 与 `mean`。核对每小时有效数之和等于当日有效数。用各小时均值乘该小时有效分钟数，求和后除以当日有效分钟总数。有效数为零的小时不参与，整日无有效分钟时不报告数值。小时样本数不等时不能直接平均各小时均值。
- **共同有效分钟均值**。逐个时间戳核对两个来源，只保留两边都有效的分钟。每边仍使用自己的原始数值，分别计算均值。报告各自有效数、共同有效数和因配对排除的有效数。没有交集时不报告配对均值。

含空值日保留覆盖不足的说明。均值只描述选中的有效采样，不能直接作为整日发电量。配对改变了样本范围，即使均值相同，也应保留对应的分母。

每小时核对 `received_points`、`invalid_points` 和 `unobserved_points`。已排除重复、冲突和偏离网格的分钟样本后，如某小时有效数为零，按下表处理。

| 一小时内的记录 | 收到 | 无效 | 未观测 | 单独查询该小时 |
|---|---:|---:|---:|---|
| 有记录，60 个值均为空 | 60 | 60 | 0 | `no_valid_samples` |
| 没有记录 | 0 | 0 | 60 | `no_records` |

两者在更长时间窗的小时统计中都应保持 `count=0`、`mean=null`。有有效点的其他小时仍可参与均值。若一天只剩一个小时有效，应明确写出「该日已观测 60 分钟的均值」及其覆盖范围。若整日没有记录，先核对来源发现是否扫描完成、是否缺少分区，再报告该日无匹配记录，不能把零条记录当作零功率或停运证据。

#### 跨日有效分钟均值

对于等间隔分钟采样，先确定任务要求的分母。要求各天等权时，报告有有效点的日期数和每天的覆盖率。要求整个时窗内有效分钟的均值时，按以下步骤复算。

1. 按北京时间自然日确定左闭右开的窗口。用 `get_metric_coverage_report` 核对每个日期的扫描状态与各来源有效数。扫描完成但来源为空的日期保留 `no_records`。存在年表缺失或扫描未完成时，标明证据不足，不按空日处理。
2. 对每个来源分别调用 `query_object_series`，请求 `resolution=day` 的 `count` 和 `mean`。逐日核对有效数及空值、未观测数。对有效分钟数大于零的日期，将日均值乘有效分钟数后求和，再除以所有日期有效分钟总数。若总数为零，不计算均值。
3. 同一来源、指标、版本和时窗再查 `resolution=period`，核对整窗统计和分日结果中的 `summary`。同时列出各日有效分钟数、空档位置与总有效数。日均值直接平均会让只有一小时记录的日期和完整日期获得相同权重。

#### 用结构化查询 MCP 复核分钟列汇总

对于已确认每行对应一个整点、60 个数值字段依次对应分钟、同一来源在该小时仅有一行的宽表，可按下列步骤核验。先检查字段声明和单位。文本列不能直接套用数值聚合。

1. 固定对象、指标和时间范围，时间使用包含起点、不含终点的 `gte` 和 `lt`。按来源分组，保留每组的 `COUNT(*)`。本机独立查询契约每次最多输出 40 列，按每批 12 个分钟字段分别请求 `count`、`sum`、`avg`，加分组键及行数共 38 列。
2. 各批分别预检，执行时带上对应的 `expected_query_ref`。核对来源版本、来源集合、每来源小时行数与完整返回标志。按来源标识和字段名合并，不能依赖返回顺序。任一批截断、版本变化或重复返回来源，都应停止拼接。
3. 将同一来源各列非空计数相加得到有效分钟数。各列读数总和相加后除以有效分钟数，再用各列均值按各自非空数加权交叉核对。全空列的计数为零，和及均值为空。有有效样本且总和为零时保留零。所有列均无有效样本时不计算均值。

数值引擎可能舍入小数。需要精确核对时留存原始十进制读数。以上读数总和仅用于复算分钟均值，不能直接作为发电量。

#### 查证峰谷首次出现的分钟

1. 按来源分别查询整窗统计和日桶汇总，核对有效数、极值和首次出现时刻。缺失整点和空值都跳过，保留零值。窗口有缺测时，只能报告已观测分钟内的峰谷。
2. 对本机电厂小时宽表，将 60 个分钟字段分两批读取，每批带上来源和整点时间。分别预检并绑定查询引用，确认无截断、两批来源与整点键完全一致且各自唯一。根据字段后缀定位分钟，按实际时间排序。不要用返回行号配对，也不要直接对各列的独立最值推断时刻。
3. 用原始十进制读数分别找出峰、谷的首次与末次出现时间并统计次数。按来源回查对应的一分钟原始序列，核对时间、单位和 `source_value`，重合的时间只读一次。不同十进制数可能舍入到同一个 float64 值。若精确排序和网关统计的首次时刻不同，应标明精度差异，不能据此认定原始读数并列。

#### 查证并列峰谷是否连续

按来源、版本、单位分别保留完整的分钟时间轴。数值相同且时间相邻才合并。跨整点、午夜或请求边界时也按相邻分钟判断。对每个极值，从首次出现前一分钟到末次出现后一分钟回查，范围裁剪到原查询窗口。记录各段分钟数、两侧邻点类别以及段间不同有效值、空值和缺行各占多少分钟。分钟采样只能说明连续观测到相同读数，不能证明采样间隔内的设备状态。

- 邻点有其他有效读数，说明该分钟的观测值不同。空值或缺行只能证明观测中断。若到达窗口边界，窗外情况未知。
- 对小时宽表，先核实对应年度分区存在、来源明确、查询未截断。用整点键判断是否缺行，用分钟字段判断行内是否为空。缺少分区时单列分区缺口。
- 没有有效值时，时序响应可能只有质量计数。若混有缺行和空值，按独立查到的同类连续区间拆开复核，对照 `received_points`、`invalid_points` 和 `unobserved_points`。仅有合计数时不能反推缺失位置。

#### 极值段触及窗口起点时如何回查

1. 保留原窗口的起止时间、来源、版本、单位和原始十进制极值。另查前一日，从紧邻原窗口的最后一分钟向前逐一比较。遇到不同读数、空值或缺行即停止。若前一日全都相等，只能报告本次回查范围内的下界。跨年时先核实上一年度分区，不能把当前分区里找不到上一年记录解释为缺测。
2. 分列原窗内连续分钟数、窗外紧邻的相同分钟数和扩展后的连续分钟数。回查不改变原窗的最小值、出现次数、首次时刻或均值。前一日出现更低读数时也沿用原窗口极值做比较。
3. 若同一时段有第二来源，按相同时间轴分别核对两侧的有效读数、行内空值和整点缺行。分开报告双方有效的分钟数及其中读数相等的分钟数。缺口前后各一小时只用于检查边界，不能将它们重复加进总时长。双方同时缺行不能说明停机，也不能用任一侧补写另一侧。

#### 比较缺口两侧完整时段与边界小时

固定目标来源和对照来源的顺序。以目标来源的原始十进制极值划定比较范围。缺口前包含紧邻原窗口的延续段。恢复后从首个有记录的分钟开始判断，若读数已不同或为空，不把稍后重现的极值接到恢复点。若相同，比较到第一次读数变化、空值、缺行或窗口终点为止。对照来源缺测时保留该分钟的位置。

对两个来源使用相同的左闭右开区间。按分钟调用 `align_object_metrics`，核对共同有效分钟的位置与数量，检查没有插值或跨来源填补。再用逐分钟 `source_value` 作十进制比较。每个双方有效的分钟仅归入一类，按顺序判断双方均为零、相等非零、仅目标为零、仅对照为零、非零异号、同号非零且不同。六类之和须等于共同有效分钟数。缺行与行内空值另行记录，不能计为数值不同。

前后各一小时按同一规则单独复算。报告时列明完整段和边界小时各自的共同有效分钟数。若恢复后连续段不足一小时，注明边界小时另含段外读数。某一小时的相等比例不能直接代表整段。

#### 区分浮点统计和十进制超限

`query_object_series` 和 `query_database_series` 的 `usage.sample_quality.numeric_comparison` 说明比较方式，`decimal_verification` 给出精确复核方法。统计中的 min/max 按 float64 比较，并列时取首次出现时间。above_count 统计严格大于阈值的有效样本数，above_days 统计有此类样本的不同北京时间日期数。

例如三个连续读数为 `1`、`1.00000000000000001`、`0.99999999999999999`，阈值为 `1`。网关会返回首分钟同时为峰谷，超限数为零。按原始十进制复算，峰在第二分钟，谷在第三分钟，超限一次。需要精确判定时，以相同来源、版本和单位分段读取整个窗口的原始 `source_value`，直接按十进制解析字符串及业务阈值。只查网关标出的峰谷分钟会漏掉本例的两个差异。若上游已舍入，复算只能覆盖实际返回的精度。

#### 核对超限样本数和天数

- 先核实业务阈值、单位、比较方向和适用来源。没有运行限值依据时，可用观测值做统计验证，并明确标记为测试阈值。不同来源各自选出的阈值不能用来比较运行风险。
- 同一来源和阈值分别查整窗与北京时间日桶，保留 `count`、`above_count`、`above_days` 和覆盖信息。相等读数不计入。分钟采样的 `above_count` 代表超过阈值的有效分钟样本数，无法据此判断有几次连续越限事件。单个日桶的 `above_days` 只能是 0 或 1。合并分段结果时对有超过阈值样本的北京时间日期去重，尤其注意同一天被拆成多段的情况。
- `count=0` 时，即使两个超限计数都是 0，也应标记为无有效观测。有观测且 `above_count=0` 时，只能说明已观测样本中未发现超过阈值的读数。若有缺测，保留覆盖缺口，不能据此断言全天未超限。

#### 合并同一天内拆开的查询

例如先查零点至中午，再查中午至次日零点。如果两段都出现超过阈值的样本，两次 `above_days` 都是 1，合并后仍是 1 天。分段回执只有整段天数时，跨日区间可能无法辨别重复日期。此时按 `resolution=day` 重查，参考 `usage.split_days.merge_day_buckets`。

1. 保留每个请求的独立回执。核对对象、指标、映射、来源、版本、单位及阈值，拒绝混用不同条件的结果。重试同一时间段时只能采用一份有效结果。
2. 按查询起点排序，用实际 `window_start` 和 `window_end` 核对左闭右开区间连续无重叠，覆盖整个目标窗口。同一天被切开时，两个日桶的自然日起点相同，不能按自然日起点丢弃其中一段。
3. 将日桶 `start_time` 转为北京时间日期，按日期累加有效样本数与 `above_count`。累计 `above_count` 大于零的日期个数才是整窗天数。合并时保留无有效观测的日期及各段缺测信息。日期去重只适用于天数，不能丢弃重复日期内的有效样本。

#### 先核对整批来源版本

日报与历史索引都返回 `data.source_revision`。它对应主网关的来源、快照、驱动标识和量测映射。核对成功项的 `metric_ref.revision` 及各次请求的来源版本，再按窗组合。同一页索引续读还须保留 `index_ref`。独立 MCP 的 `sqlite-v1` 摘要有自己的计算范围，不能和主网关的字段直接比较。

- 外层 `source_changed` 表示请求期间检测到来源变化，本次不返回可拼接数据。丢弃这批结果，重新发现指标，核实映射后按新版本从头查询。读取历史索引也从首页重新开始。
- 若整批来源稳定，只有子项返回 `metric_revision_changed`，则按下节处理过期引用。恢复后若发现来源版本变化，不能和原批次的成功项拼接。

SQLite 版本检查包含业务库、元数据库及非空 WAL 文件的文件标识、大小和修改时间。空 WAL 和共享内存文件不参与。版本一致不保证多个请求共享数据库事务，也不能据此推断其他数据库驱动可以识别每次写入。

#### 只处理日报中未完成扫描的窗口

`get_metric_coverage_report` 返回 `partial` 时，保存已完成的子结果，读取 `data.incomplete_windows`。每项的 `query_index` 从 0 开始，定位原请求的 `queries`。用序号及该项的 `start_time`、`end_time` 一起匹配 `data.items[]`，从 `result.gaps` 查看完整原因。单独提交一个窗口时，新请求的序号从 0 重新计算。跨请求关联须保留原序号和时间边界。

| `action` | 处理方式 |
|---|---|
| `rediscover_metric` | 过期或无效引用需重新调用 `list_object_metrics`。核实对象、定义、单位和采样间隔后，用新引用查询该窗。若快照已更换，先检查旧结果是否仍适用于任务，不能跨版本直接拼接。 |
| `split_window` | 来源超时或样本数超限。缩短该窗，保持相邻左闭右开区间无重叠。 |
| `retry_window` | 报告预算耗尽。将该指标时窗单独提交。 |
| `check_partition` | 先核对缺年表清单。恢复后按窗刷新。 |
| `inspect_gaps` | 先查该项错误与来源状态，再决定如何恢复。 |

已完成扫描的 `no_records` 和 `incomplete` 不进入清单。清单为空只说明各窗均完成扫描。若整个请求在参数校验阶段被拒绝，先根据外层错误修正请求。

#### 日报与索引是否指向同一次观测

保存日报各项的 `observation_ref`、`metric_ref`、起止时间、原始 `result` 和整份报告的 `source_revision`。首次读取索引时就要按来源版本、指标和时窗匹配，并核对两端非空的 `observation_ref`。同一来源版本、同一窗口、相同内容甚至相同观测时间，都可能来自不同次扫描。

| 情形 | 应如何处理 |
| --- | --- |
| 标识一致 | 继续核对原结果、缺口和质量判断。命中索引不代表重新查过源库。 |
| 标识不同 | 保留两份证据，分别标明原日报与当前索引。不得用当前索引覆盖原回执。 |
| 未找到条目或任一标识为空 | 无法确认同一次观测。保留原回执，必要时明确重新扫描，另存新回执。 |

`ok` 或 `partial` 子结果在新扫描时分配标识，失败项和未带标识的历史索引记录为 `null`。命中缓存沿用原标识。`refresh` 重新扫描并尝试更新缓存与索引。`bypass` 跳过结果缓存，仍可写入索引，因此之后的缓存命中可能与当前索引不同。`cache_written` 和 `index_written` 分别表示本次是否写入结果缓存和索引。命中缓存时两项均为假。两处写入各自独立，任何一项成功都不能保证条目持续保留。延迟返回的窗口仍携带原观测，写入时若已有更新的观测就跳过该处写入。重查时逐窗比对 `observation_ref`。缓存从扫描完成时计龄。时间相等时各处以最后写入为准，跨主机时钟偏差可能影响顺序。`index_ref` 只用于核对分页期间的选择集。

遇到存储故障时，按窗口保存原回执，再决定是否重查。

- `data.cache_storage=memory` 时，`cache_written=true` 只说明写进当前进程的内存。已配置的历史索引仍可独立读写。进程重启后可能命中降级前的磁盘记录，跨进程或重启后都要核对 `observation_ref`。
- `index_written=false` 时，索引可能仍是上次的观测。先核对首页和原回执。需要让两处对应同一次新观测时，待存储恢复后仅对目标窗口执行 `refresh`，检查两个写入标志、存储方式和重新读取的标识。原回执单独留存。
- 未配置持久缓存路径时，索引返回 `coverage_index_not_configured`。此时保留日报，不重复刷新。

#### 日报与索引的授权范围

量测日报和历史索引按当前数据提供方授权。两个主体都有同一提供方权限时，同一来源、指标和窗口可以命中同一份日报缓存，也可核对同一条历史记录。调查主体不同不会自动划分业务数据。需要按主体隔离的材料不能仅靠设置不同的调查主体来隔离。

收到 `gateway_publication_changed` 或 `authorization_view_changed` 时，停止使用旧目录，重新发现当前可见工具。工具不可见时停止调用。缓存模式、已知工具名、`metric_ref`、`observation_ref` 和 `index_ref` 都不能授予访问权限。恢复授权后，先重新取得工具契约，再按原筛选与分页引用续读。期间若有刷新，按下节处理分页失效。

已派发的本地日报刷新可能在撤权后继续扫描后续窗口、写入共享缓存和索引，并向原调用方返回结果。不能将撤权当作取消在途调用。撤权后新发起的请求仍需通过当前授权检查。获授权的其他客户端在刷新完成前可能读到旧观测，应按窗口比对 `observation_ref`。该行为仅在本地 SQLite 日报路径验证，不能外推到尚未派发的上游 MCP 排队请求。

#### 持久化覆盖索引续页

1. 调用 `list_metric_coverage_index`，可用当前 `metric_ref` 筛选。首页保存 `index_ref`、`source_revision` 和 `total_entries`。同一指标和时窗再次刷新时，索引替换原观察记录。
2. 保持筛选，将上一页的 `next_offset` 与首页的 `index_ref` 分别传入 `offset` 和 `expected_index_ref`。允许调整页大小。未传引用时仍可按偏移量查询，但并发更新可能导致重复或漏读。
3. 遇到 `coverage_index_changed` 时丢弃已拼接的页，从首页重新读取。遇到 `metric_revision_changed` 时先重新发现指标。按指标筛选时，其他指标的刷新只有在造成当前记录被淘汰等实际影响时，才会使当前引用过期。
4. 遇到 `coverage_index_unavailable` 时保留原回执和分页位置。`gaps[0].scope.recovery=retry_same_page_after_recovery` 表示待存储恢复后，用原筛选、页大小、偏移和分页引用重试失败的那一页。若收到 `coverage_index_changed`，按第 3 步重读。等待期间不要推进偏移或刷新日报。
5. 遇到 `coverage_index_invalid` 时停止拼接。`gaps[0].scope.recovery=repair_index` 表示需要检查和修复索引。保留已取得的独立回执，修复后从首页重新核对。上述故障均无可用数据页，不能计为零条记录。
6. 读取结果是历史观察。检查 `observed_at_epoch` 和原始子结果的 `provenance`、`gaps`。没有索引条目无法证明源库没有数据。需要重新查证时对目标时窗调用 `get_metric_coverage_report` 并指定 `cache_mode=refresh`，随后重新读取首页。

## 2. 发现、契约与缓存

任务选中此服务后再initialize。支持渐进发现v1时，使用握手声明的轻量分页目录定位工具，按需取得精确input_schema/output_schema和usage；不拼接工具公开名称。已有同版本缓存则复用，避免SDK隐式tools/list；参考客户端用公开send_request并保留Schema校验。

缓存至少区分实例、授权视图、工具身份和精确工具版本。publication_revision、单工具版本、summary_revision和旧全局contract_revision用途不同，不能互换。调用携带扩展版本约束，版本或授权变化时更新快照后重新评估计划；已执行的非幂等源请求不能因此原样重发。标准客户端可用discover_gateway/describe_gateway_contract/check_gateway_contract。

摘要足够时直接读精确输入契约；组合不清楚才补usage，解析结构需要时取输出契约。unknown_fields不猜，truncated_fields按需补读。输出Schema缺失的原生MCP保留内容及未知，不伪造结构保证。

## 3. 选择与组合

按问题、语义、源策略和实测成本选择目录、专用业务、结构化查询或只读SQL；不要依次失败后才使用通用入口，也不越过提供方权限。bus已有自己的目录和通用查询；独立目录/查询MCP是可选且另行授权的服务。

| 引用 | 使用边界 |
|---|---|
| 生产query_ref | 明确量测查询；用于生产fetch、生产探索或匹配的源聚合任务 |
| bus_query_plan的query_ref | 仅用于对应结构化/SQL execute，不能直接当量测query |
| dataset_ref | 时序制品；计算前核对kind、series_kind、来源、指标、单位、窗口和步长 |
| result_ref | 保存位置；可能是records、analysis、events、dataset等，不是通用时序参数 |
| 探索plan_ref | 预算及覆盖账本；不能交start_measurement_analysis |
| 分析/聚合/特征plan_ref、job_ref | start创建任务，显式advance推进，get只读；检查任务state而不只看外层status |

原始源端records可通过convert_bus_records_to_measurements声明准确字段/槽位、身份、时间和单位依据后转dataset；派生网关records不适用。不得仅因都有result_ref就随意串接。已有制品优先在网关复用，只按需读取摘要与少量证据。

### 区域成员和设备清单分页

1. 对已登记的区域调用 `resolve_region_scope`。对具体电网调用 `find_business_objects`，确认对象后使用完整的 `object_ref`。目录归属不能证明历史归属、设备在运、量测覆盖或统计口径。
2. `get_region_members` 和 `list_region_objects` 各自从首页开始。续页保持原区域和对象类型，把同一工具上页的 `next_offset` 和 `scope_ref` 分别传入 `offset` 和 `expected_scope_ref`。当 `next_offset` 为空时停止。
3. 设备清单的 `region_scope_ref` 用于核对成员范围。清单续页仅使用清单自己的 `scope_ref`。遇到 `region_scope_changed` 或 `inventory_scope_changed` 时停止拼接，核对来源、区域和类型，再从对应首页重新读取。保留旧页作为独立证据。

### 数据库量测的来源和单位

1. 用完整的对象引用调用 `list_object_metrics`。核对指标、是否作废、单位和采样间隔。出现 `metric_revision_changed` 时，用原对象重新发现并核对口径，勿仅替换版本字段。
2. 用相同的指标引用和半开时间窗口调用 `discover_metric_sources`。分别核对各来源的有效点、缺失、冲突及覆盖。发现多个来源时须根据业务依据显式选源。依据不足时保留候选，不能只按列表顺序选取。
3. `query_object_series` 返回 `ambiguous_data_source` 时，整个窗口的结果不可用。即使各分片各自只有一个来源，也不能把不同来源的分片拼成一条曲线。按来源分开查证，保留各自的 `data_ref`。
4. `provenance.source_selection` 中的 `explicit` 表示请求指定了来源，`single_observed` 表示窗口内只观察到一个有标识的来源，`unspecified` 表示没有指定且未确认唯一来源。采样功率均值与极值使用原功率单位。缺少区间均值和时间覆盖依据时，不折算电量。

### 同一来源的统计复用

- 数据库量测的 `data_ref` 标识序列定义。同一来源的不同时间窗可能有相同的 `data_ref`。查证具体结果时还需核对窗口、来源、版本、单位、覆盖及请求标识。后续查询仍需传入发现得到的完整 `metric_ref`。
- 原始点始终直读。只需统计时，在一次请求中列出所需统计项。后续调整统计项或缩短窗口可用 `cache_mode=use`，网关按月复用有效样本。统计命中仍会校验定义和字典，不能据此断言没有数据库访问。
- 查看 `data[0].result` 的 `calculation.cache.fetched_intervals` 和 `provenance.source_query_ids`。首项为本次补取的区间数，后者在复用时列出采样请求。完全命中时区间数为零，本次仍有独立的 `request_id`。部分命中需同时保留历史和本次取样依据。
- 数据或元数据的快照版本变更后，旧数据库指标引用会返回 `metric_revision_changed`。重新发现定义、来源与覆盖，不跨版本拼接。升级到本次版本后也需重新发现旧引用，旧月缓存、覆盖报告与覆盖索引不再命中。

#### 指标发现、原始时序、统计和对齐使用同一来源版本

主网关的数据库量测工具使用与覆盖日报相同的来源版本。比较不同工具的结果时，先核对版本，再核对对象、来源、单位和时间范围。

| 工具 | 版本核对位置 |
|---|---|
| `list_object_metrics` | `data.definition_revision` 与每个可查询选项的 `metric_ref.revision` |
| `discover_metric_sources`、`get_metric_availability` | `data.source_revision` 与输入的 `metric_ref.revision`，缺年表时也要核对 |
| `query_object_series` | `provenance.source_revision` 与输入的 `metric_ref.revision` |
| `query_database_series` | `provenance.source_revision`，同时核对映射、对象与指标标识 |
| 上述两个工具的统计响应 | 外层版本与 `data[0].result.provenance.source_revision` |
| `align_object_metrics` | `data.source_revision`、各项 `data.series[].provenance.source_revision` 及其输入指标引用版本 |

指标分页先核对 `stable_ordering`。续页保持原对象、查询和筛选条件，将首页的 `definition_revision` 作为 `expected_definition_revision`，上页的 `next_offset` 作为 `offset`。分页期间收到 `metric_revision_changed` 或 `source_changed`，丢弃已读页，回到首页重查。版本只标识来源和映射，无法识别客户端更换了筛选条件。独立目录 MCP 使用自己的契约。

执行中检测到来源变化时，整窗返回 `source_changed`。重新发现指标，核对定义和单位后重查整个窗口。对齐需要重新查询所有参与项。不能将已经读到的月份、单项统计或共同覆盖桶与新版本合并。升级前未做分段版本核对的数据库月缓存不再复用，首次查询可能重新取样。

#### 跨月或扩窗时核对取样请求

1. 先检查 `calculation.cache.intervals_complete`。为控制回执大小，`intervals` 按时间最多返回前 64 段，`interval_count` 是总段数。明细不全时应缩短查询窗口再查证。新查询有独立的请求标识，不能将其当作旧请求的完整明细。
2. 每段的 `start` 和 `end` 是与本次请求相交的左闭右开区间。`source_query_id` 和 `acquired_at` 对应该段的取样请求及获取时间。`reused` 区分已有样本与本次补取。多个时间段可能来自同一次取样请求。复用时，外层来源摘要 `provenance.source_query_id` 与 `source_queried_at` 指向最早获取的输入，时间顺序以段明细为准。
3. `stored` 表示处理该月时已在缓存中或成功写入。月份的 `stored` 只有在本次涉及的各段都已保存时才为真。全空补取段不保存，下次仍需重查。缓存到期或容量淘汰可能影响后续复用。
4. 每段按本次裁剪后的范围统计应有点数 `expected_points`、收到点数 `received_points`、有效点数 `valid_points`、无效点数 `invalid_points`、偏离采样网格的点数 `off_grid_points` 和未观测点数 `unobserved_points`。整小时未收到记录和收到 60 个空值都可能命中已有缓存，前者未观测 60 点，后者无效 60 点。业务完整性仍需核对 `calculation.coverage`、质量计数和 `gaps`。例如从 6 月 1 日零点向前扩三分钟，5 月末三分钟可能来自本次请求，6 月初五分钟可能复用早先请求。

跨年时，按映射时区把元旦零点计入新年。对照 SQL 用左闭右开范围取行，再校验时间戳对齐和唯一性。相邻年表即使同为整点，也可能分别存到秒和微秒，直接比较时间文本会漏行。若上一年末的独立补取段全空、新年段已有缓存，缩窗可返回 `partial_hit`。分段核对空窗是否重新读取、新年段是否保留原取样请求及获取时间。空窗如已包含在更大的有效缓存段内，也可能直接命中。

#### 读取量测质量口径

在发现摘要的 `semantics.composition_constraints` 查看缺测口径，按当前修订读取用法分段的 `usage.sample_quality`。标准调用用 `describe_gateway_contract` 的 `section=usage`，渐进式读取用当前工具的 `usage` 分段。工具契约修订变化后重新获取语义，即使输入输出 Schema 未变也不能沿用旧说明。

| 工具 | `missing_points` 的含义 | 另需核对 |
|---|---|---|
| `query_object_series`、`query_database_series` | 应有点数减有效点数，最低为零 | `invalid_points`、`unobserved_points`、`off_grid_points` |
| `discover_metric_sources` | 每个来源网格上未观测的位置数 | `scan_complete`、`null_points` 和冲突计数 |
| `align_object_metrics` | 各序列每桶未观测的位置数 | `source_status`、`invalid_points`、冲突计数和共同完整桶 |

#### 按自然时段核对单指标统计

使用 `query_object_series` 按小时、日或月统计时，先取 `data[0].result`。若整窗不可用，按其 `gaps` 和 `calculation` 报告原因，不补造统计桶。有结果时查看 `data.summary` 与 `data.points`。

- 每桶的 `start_time`、`end_time` 为北京时间自然边界，`window_start`、`window_end` 为与查询窗口相交的左闭右开范围。`partial_bucket` 只表示边界被裁剪。样本是否齐全由该桶的 `calculation.coverage` 表示。
- `statistics.count` 只计有效值。遇到零个有效点，均值和极值为空。结合 `invalid_points`、`unobserved_points` 及整窗分区缺口解释原因。这里的 `missing_points` 是应有点数相对有效点数的缺口，与多指标对齐的同名字段口径不同。
- 按有效点数加权复核整窗均值，跳过无有效点的桶。取样区间与统计桶可能有不同边界，应按各自时间范围核对原始点，不能按数组位置配对。

### 多指标对齐与共同覆盖

- 跨年缩窗时保留整窗选定的对象、指标和来源。某一半窗来源发现为空时，先核实扫描完成且无缺表，再用原来源核对该时段。按所有来源完整桶的交集计算共同分钟，不能只保留有记录的来源。两个半窗分别从 0 编号，合并前按时间对齐。
- 调用 `align_object_metrics` 时，每项都要给出完整 `metric_ref` 和明确的 `source_id`。使用带时区的左闭右开窗口。桶宽必须是各项原生采样间隔的整数倍，窗口从共同采样边界开始并包含整桶。
- 每条序列的 `sample_seconds` 为原生间隔。每桶的 `missing_points` 只计未出现的采样时刻。空值、冲突、偏离采样网格和额外重复记录分别计数。缺测桶可能有样本均值，请同时检查 `complete`。相同值重复出现只贡献一次，重复仍导致覆盖不完整。
- `common_coverage.complete_bin_indices` 从 0 开始，仅列出所有序列均完整的时间桶。使用同一索引分别查看每条序列的起止时间、均值和极值。先检查各项 `source_status`、`gaps`、单位和来源证据。共同覆盖不能证明业务口径一致，也不能证明不同采样间隔的每个采样时刻相同。
- 例：两条序列分别每 60 秒和 120 秒采样，按 120 秒对齐。每个完整桶应分别有 2 个和 1 个有效点。不能把慢序列的单个点复制成两点，或把样本均值直接折算为电量。

### 同指标多来源数值核对

- 固定同一对象、指标、单位、来源版本和时区。按来源与采样时刻配对，先排除重复、偏离时间网格或来源不明的记录。缺行、已存空值和零分别计数。
- 共同完整桶说明各方在该时段有完整采样。比较原始值时，读取 `query_object_series` 的 `source_value`，按十进制数值比较。不要用对齐桶的浮点均值证明原值精确相等。分别报告双方同为零、相等非零、单侧为零、非零异号及同号不同值。
- 统计连续时段时，保持来源顺序固定，按本地日历分钟判断相邻性。整点换行可以连续，缺行、任一空值或类别变化都会断开。按年统计时在年界截断。最长段如有并列，报告并列数和抽查规则，复核段内每分钟及两侧可查证的相邻位置。
- 若业务未约定容差、方向和权威来源，只报告数值差异及比较范围。不按相等率选择来源，不自动换算方向或跨来源补点。抽查结果不能直接外推全年。

## 4. 长范围、预算与失败

七天是单个量测源查询边界。split_long_range=true可准备同一明确年表内最多366天的不重叠query_refs；先prepare，再规划预算。不同指标分别规划，引用数、源请求数、展开样本数和输出组数分开核算。跨年选择明确已配置年表；不自动猜表或保证不同路由指纹可直接比较。

超过直接计算预算时用检查点聚合或特征。当地日统计须显式给bucket_origin对齐带时区午夜，默认UTC；固定秒宽不是自动日历。均值按sum/count合并；持续时间、积分、爬坡保留跨片状态，不把局部最长时长相加。超过单任务预算后分任务仍须保留边界，当前没有任意跨任务连续状态合并工具。生产探索额度只约束显式关联fetch，不是整个研究的全局配额；Capstone另记全任务成本。

源错误先读reason/message、stage、request_sent/source_outcome、elapsed/timeout、可复用引用和retry_policy。连接未建立不等于无数据，超时不证明远端取消。同页失败/未知不盲重试，源聚合不确定请求停止；恢复网络或修改合法范围后再明确规划。缺页、缺测、截断和未知单位不提升为完整。

恢复保存：任务目标、源与环境、契约版本、准确输入、当前累计分支、计划/任务/输出引用、预算、失败状态及下一步。先核对上下文，再恢复；不因重连重新取全部数据。引用是证据地址，不是逐用户授权令牌。

### 分段调用的执行回执查回

仅在网关声明调查能力、当前主体有权绑定时使用。调查绑定和会话登记由 Capstone 后端保管。以下流程适用于已在派发前登记的调用。

网关在读取登记、生成阶段日志和返回查回结果时复核授权。若凭据授权变化或本次可见的提供方范围缩小，查回返回 `404 receipt_not_visible`，不交付部分结果。即使下线的是同一授权范围内的另一提供方，也请按当前范围重新查回。若脱敏证据导出在生成过程中关闭，返回 `403 evidence_export_undeclared`。以上状态均不能证明原调用未执行。保留原编号和绑定，核对当前授权及发布状态，不自动重发业务调用。

1. 为每段分配独立操作名和 `client_call_id`。在 `SessionCallJournal` 预留工作区、线程、尝试、操作、绑定及工具参数摘要。另在授权环境保存准确输入，摘要本身无法还原查询。通过 `call_registered` 发起调用。
2. 业务响应丢失时，用原绑定和客户端编号查回。读取回执也失败时，保留 `unknown`，不自动重发。恢复连接后重新打开登记库，用原工具和参数核对登记，先按客户端编号读，再按返回的 `request_id` 核对同一笔请求。分页日志沿用该笔请求的游标。
3. 核对实例、工具、契约修订、执行状态及阶段。回执只证明网关观测到的执行情况。`observed/ok` 也无法恢复丢失的数值正文，`partial` 还需核查原响应的缺口。没有原始结果或有效的数据引用时，不把该段计入已完成的数值合并。
4. 同一绑定和客户端编号重复提交相同请求，只能取得原登记回执。更改窗口后沿用原编号会冲突。确需重新取数时，使用新操作和新编号，保存新旧请求的关联，核对来源版本后再选择哪份结果参与复算。不要把两次读取重复计数。

#### 双来源对齐请求丢响应后如何合并

工具目录的摘要提供合并提示。选择 `align_object_metrics` 后，读取工具契约的 `usage.split_alignment`。其中 `example` 演示了前段末桶不完整时的索引换算。

| 段 | 总桶数 | 段内共同完整索引 | 对应整窗索引 |
|---|---:|---|---|
| 前段 | 4 | 0、1、2 | 0、1、2 |
| 后段 | 3 | 0、1、2 | 4、5、6 |

整窗索引 3 对应前段的不完整桶，保留该位置，不能让后段第一个桶占用它。多段合并时累计所有先前分段的总桶数。

- 在会话登记时按顺序保存每段 `align_object_metrics` 的 `queries`、窗口边界和 `bin_seconds`。相同调用标识下交换来源会触发冲突。使用新标识时反向查询合法，合并方仍须按原计划核对来源顺序。
- 丢失正文后，执行回执只用于核实调用。显式补取时逐段比对实际返回的 `series[].metric_ref`、`source_id`、子项来源版本、顶层 `data.source_revision` 和桶时间。即使查询参数正确，也要防止把旧正文或反向正文放到新请求下。
- 每段 `common_coverage.complete_bin_indices` 均从零编号。合并前加上此前所有分段的 `total_bins`，包含不完整桶。按来源保留完整桶顺序，与同版本整窗核对。任一来源版本变化时，重新发现并复查全部分段和整窗。
- 需要判断仅哪一侧为零时，保留固定的来源顺序，另外读取同版本的 `query_object_series` 原始分钟值。共同有效位置相同也可能出现方向相反的结果。

#### 中间段没有共同完整桶时

先读 `usage.split_alignment.empty_common`。若 `complete_bin_indices=[]`，逐项检查 `source_status` 和 `gaps`，再看各自的 `bins`。

- `no_records` 表示该窗口未观测到记录，`no_valid_samples` 表示有记录却没有有效读数。双方各自有有效值但时间错开，也可能没有共同完整桶。保留各自的缺行、空值和有效零值。
- 返回 `partial` 时，若某一项是 `error` 或含 `source_read_error`，先排查该来源。分区缺失、超过读取预算和只有回执也不能确认为已核实的缺测。补查成功后，即使共同完整索引不变，单个来源的有效分钟数也可能不同。
- 已核实的空段要保留全部时间位置。例如三段各有 3、5、4 个桶，中段无共同完整桶，两侧均完整，整窗共同完整索引为 `[0,1,2,8,9,10,11]`。不能删除中段后把第三段首桶移到索引 3。

#### 窗口超过对齐工具的单次上限时

先固定目标窗口和桶宽。单次 `align_object_metrics` 最多 24 小时、2,000 桶，还要满足响应大小预算。无法直接查询整窗时，可用以下方法交叉检查。

1. 从同一时间起点按固定长度切片，再按已核实的缺口起止位置切片。两种切法都应覆盖原窗，段与段之间没有重叠或空洞。每段按同一来源顺序、指标版本和采样周期读取。
2. 将每种切法的段内索引还原成整窗位置。逐来源核对每个桶的起止时间、数值、有效数、空值、未观测位置及质量标记，并把共同完整索引逐项与原始时间轴复算结果比较。
3. 分片数、空交集片数和 `partial` 片数会受切点影响。报告实际缺测位置和分钟数，避免用失败或部分完成的请求数估算缺测时长。同一数据副本上的两种切法只能验证查询与合并的一致性。

#### 补取前核对来源版本

旧回执可查只说明当时发生过该次执行。若原始响应丢失，先区分两类目标。

- 要解释历史结果时，优先找原业务响应或绑定到原观测的可核验结果。若只剩执行状态，新查询无法证明当时的读数，应标明缺少原始证据。
- 要得到当前窗口结果时，保留原调用记录，使用新操作和新编号。旧引用返回 `metric_revision_changed` 或查询返回 `source_changed` 时，停止沿用本批统计，重新发现对象、指标和来源，核对单位、采样间隔及阈值，再按新版本重查所有相关分段和整窗。不要只补缺失的一段。

合并前比对每段 `metric_ref.revision`、外层及统计子结果的 `provenance.source_revision`。即使读数变化前后有效样本数、超阈值样本数和天数都相同，也不能跨版本拼接。整窗缺测仍按实际覆盖报告。

### 查回和续读电网拓扑包

此流程适用于已发布电网模型工具且任务已返回产物的环境。量测查询的执行回执不提供 ZIP 下载能力。

1. 用 `get_network_model_job(job_ref)` 核对原任务。排队或运行时按 `poll_after_seconds` 轮询。成功后保留 `artifact_ref`，调用 `get_network_model_artifact` 获取清单。按清单核对 `baseline.model_revision`、用途和质量。拓扑包可能为 `partial`，可以下载，不能据此宣称潮流计算条件已满足。
2. 记录引用、清单 `bytes`、`sha256`、到期时间和已验证的下一字节偏移。从首片起，每次调用 `read_network_model_artifact` 都建议把原清单的 `data.sha256` 作为 `expected_sha256` 传入（64 位小写十六进制）。只接受引用、`total_bytes`、摘要和请求偏移均一致的片段。严格解码 base64，核对解码长度与片段 `bytes`。未到末尾时 `next_offset` 必须等于当前偏移加本片字节数且严格前进。
3. 重连后重新发现当前授权工具并重读清单。来源已刷新时，尚在保留期且未被淘汰的旧包仍可能可读，应明确标记为原版本。即使引用相同，重建后的 ZIP 字节也可能不同。清单变化或返回 `model_artifact_invalid` 时丢弃残片，必要时重新构建，从零开始。撤权后停止读取，不能将半包登记为可用输入。
4. 末片 `next_offset=null` 后核对实际总长度与整包 SHA-256。摘要不符时不使用该包。只有完整校验后才能交付给下游。Capstone 接收组件的 `input_ref` 和 `receipt_ref` 分别指向已登记输入与传输回执，不能拿它们代替网关的产物引用。

构建任务的 `succeeded` 只说明该次构建成功。下载前核实清单，每片都检查回执。清单和读片工具的 `gaps[].reason` 可区分以下情况。

| 原因 | 恢复操作 |
|---|---|
| `model_artifact_expired` | 包已过期。放弃残片，按原需求重新提交构建。 |
| `model_artifact_unavailable` | 清单或 ZIP 不可用。核对当前实例与原任务返回的引用，确认无误后按需重建。仅凭缺失无法区分从未存在与已被清理。 |
| `model_artifact_invalid` | 清单或 ZIP 校验失败。保留错误回执，放弃残片并重建。 |
| `model_artifact_changed` | 当前摘要与指定摘要不同。先重读清单，核对基线后决定是否接受新包。 |

重建后重新核对来源版本和模型基线。若原任务必须使用旧版本且无法复现，报告证据缺失，不要用新包代替历史结果。

若收到 `model_artifact_changed`，说明当前清单摘要与请求指定的摘要不同。网关不会返回片段。丢弃残片，重读清单并核对 `baseline.model_revision` 和任务要求，从偏移 0 开始新下载。不可替换摘要后沿用旧偏移。省略参数或传 `null` 时仍可读取当前包，网关无法判断客户端手中的残片是否来自旧包。

网关首次读取某个拓扑包时会核对清单和整包 SHA-256，即使从非零偏移开始。后续请求在同一服务进程内可复用校验结果。文件身份、长度、修改时间、状态变更时间或清单摘要变化时重新校验。客户端仍须独立验证实际接收到的完整字节。服务端校验不能覆盖响应发出后的传输变化。

若收到 `model_artifact_invalid`，保存失败回执并停止使用旧残片。重新构建后先读取新清单，按当前任务要求核对基线，从偏移零开始下载。若仅客户端摘要不一致，先重新核对清单和传输记录，不要把文件传输问题解释为来源数据变化。

## 5. 交付及材料导航

每条定量结论关联对象/指标/实际窗口、单位依据、dataset/result引用、请求诊断request_id、算法和覆盖结论。事实、计算结果、解释线索、待验证问题分别表达；目录/缓存/多个接口访问同一底层数据不算独立证据。源业务内容留在授权环境，不直接交外网模型。

| 需要解决的问题 | 按需阅读 |
|---|---|
| 本机推理服务的上下文预算 | [本地模型推理说明](Capstone本地模型推理说明-2026-11-23.md) |
| 迎峰度夏报告如何组织 | [任务指导](Capstone迎峰度夏分析任务指导.md) |
| 适配握手、缓存和版本约束 | [渐进发现协议](Capstone渐进契约发现协议-v1.md)与[scripts/progressive_mcp_client.py](../../scripts/progressive_mcp_client.py) |
| 参数示例、引用与失败细节 | [调查与长程执行指南](Capstone服务总线调查工具与长程执行指南.md)；精确参数仍读运行契约 |
| 为什么这样组合 | [Provider设计逻辑](服务总线Provider设计逻辑与组合使用指引.md) |
| 宿主与注册实现 | [网关架构](../architecture/数据网关架构设计.md)、[契约发布设计](../architecture/工具集契约与发布设计.md)；开发者参考 |
| BI方法与未实现建议 | [研究稿](../research/2026-11-06-BI实践与服务总线探索设计.md)；不要求每次任务加载 |

流程验收、模型自主编排、Capstone实际适配器联合验收和真实业务覆盖分别记账，不互相替代。

## MCP 服务命名与实例识别

- 握手 `serverInfo.name` 固定为 `sgai-grid-data-gateway`，所有实例一致。
- `serverInfo.title` 为 `业务数据网关 · <实例名>`，实例名取部署环境名称。
- 客户端通过 `capabilities.experimental["data-gateway/identity"].instance_id` 区分实例，不以名称或地址作为唯一身份。
- 更新部署保留已有 UUID；新建独立实例使用独立状态目录生成新 UUID，不复制原身份文件。
- Python 包名及启动命令仍为 `data-gateway`。现有运行实例需随下一次部署生效。
