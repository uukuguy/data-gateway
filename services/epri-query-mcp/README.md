# 电科院结构化查询 MCP

可独立安装和运行的参数化只读查询服务。当前支持达梦和 SQLite；不需要目录 MCP 或数据网关进程。

同一网关接入多个同类服务时，在各自的 JSON 配置中设置唯一的 `provider_id`（默认 `epri-query`，1 至 64 个英文字母、数字、下划线或连字符）。注册时填写相同的提供方标识，预览确认工具分组后再上线。每个实例还需独立的 `instance_id`，共享同一数据源的实例保留相同的 `source_id`。已注册服务应保持标识稳定。

`data_environment` 由本服务配置，可选 `live_production`、`historical_copy`、`historical`、`synthetic`、`recorded_sample` 或 `unknown`。缺省为 `unknown`。请按实际数据来源设置，不根据驱动、地址、实例名或来源 ID 推断。先读取 `describe_service`，核对后续结果的 `provenance.data_environment`、`source_instance` 和 `service_instance`。来源声明不证明时效或覆盖，切换环境后须重新验证。

有明确环境要求时，在每次业务调用的顶层传 `expected_data_environment`，包括预检、执行及续页。先检查当前工具的输入契约，缺少该字段时不要假设服务支持执行前校验。两个独立 MCP 在访问数据源前按本服务配置精确匹配。未声明返回 `data_environment_unknown`，不匹配返回 `data_environment_mismatch`，两者均不返回业务数据。此时重新发现可用来源，不得去掉约束重试。默认配置允许省略约束或传 `null`。`describe_service` 无需参数。该校验只核对配置声明，不证明数据时效和实际覆盖。

需要防止直调漏传约束时，可在各服务的 JSON 配置中独立设置 `require_read_constraints` 为布尔值 `true`，默认为 `false`。启用前须明确配置 `instance_id`、`source_id` 和已知的 `data_environment`。先确认客户端对所有业务调用均传递约束，再按实例启用。该策略独立于查询预检引用及版本检查。切换策略后须重启对应服务，并在工作台预览和应用工具契约刷新。客户端重新发现当前授权目录并核对来源。

服务说明中的 `data.require_read_constraints` 为真时，除无参 `describe_service` 外，所有工具均要求传入下述三项约束。MCP 输入契约将三项列为必填，环境须为已知枚举值，两个指纹均须为 64 位小写十六进制字符串。缺参、空值或格式错误会被客户端或网关提前拒绝。若跳过协议校验直接调用服务方法，缺参或空值会在访问数据源前返回 `read_constraints_required`，`error.scope.missing` 只列缺失参数名。应按原任务核对目标，不能直接接受意外变化的新身份。这些声明不授予访问权限。

智能体先读取当前服务的 `describe_service`。已声明环境时，`data.read_constraints` 给出下次业务请求可复用的三个顶层参数。先将其与任务要求、来源证据和已有接入基准核对，确认字段恰为下述三项，再逐项复制到本服务的请求中。不要把整个对象嵌入请求，也不要覆盖原有约束。环境未知时该值为 `null`。缺少约束或发现冲突时，依赖身份校验的自动流程应停止。切换服务时重新获取并核对。

若需固定来源，在每次业务请求顶层同时传入 `expected_source_sha256`、`expected_service_sha256` 和环境要求。使用已核对的对应提供方回执中的 `source_sha256` 与 `service_sha256`。两者分别对 `source_instance` 和 `service_instance` 按 Python 的 `hashlib.sha256(json.dumps(value, ensure_ascii=True).encode("utf-8")).hexdigest()` 计算，字符串引号参与计算。跨服务时分别核对服务身份，即便来源相同也不要沿用另一个服务的指纹。

服务在访问数据源前核对传入的各项约束。收到 `source_instance_mismatch` 或 `service_instance_mismatch` 时停止并核对原基准，勿去掉约束重试。默认模式下未传的字段不参与核对。身份取自服务配置，若更换了实际数据库却复用相同标识，身份检查无法识别。仍须核对数据版本和覆盖范围。

## 安装与启动

```sh
make help
make install-dameng
make run CONFIG=/etc/epri/query.json HOST=0.0.0.0
```

参考 `config.example.json` 设置来源与服务实例身份、明确模式及允许表。数据库凭据文件含 `server/port/user/password`；令牌文件为至少24字符随机令牌。凭据应由服务用户独占读取，不放进镜像。应配置独立只读账号；既有数据库账号权限须单独核验，不能由 MCP 接口只读注解推定。

## 查询流程

服务配置 `require_query_ref` 只接受布尔值，默认 `false`，可从 `describe_service` 查看当前值。启用后，`execute_data_query` 的 MCP 契约将 `expected_query_ref` 声明为必填的非空字符串。漏传、空值或空串可在客户端或 MCP 参数校验时被拒绝。进入服务方法的缺失、空值或空白引用返回 `query_ref_required`，在编译查询和访问数据源前停止。策略切换后须重新发布工具契约并刷新来源回执。调用方应先预检，再传入同一请求及返回的引用。非空引用仍须匹配当前计划。关闭该配置时允许直接执行，传入的引用仍会校验。

达梦在预检、执行前和读取结束后核对主表及关联表的对象类型、列定义和主键。已有精确完整表名时按名称核对表或视图，短名需要重新检查授权目录中的同名项。表结构参与 `query_ref` 计算，即使未选择的列发生变化，旧引用也会失效。

读取结束后只复核元数据，不重放业务查询。发现计划绑定变化时返回 `source_changed`，无法完成复核时返回 `schema_recheck_failed`。两者均丢弃本次结果，并在 `error.scope` 中标记 `executed=true` 和 `rows_discarded=true`。成功响应的 `data.schema_rechecked=true` 仅表示执行前后检查一致，无法证明同结构视图的逻辑、数据内容或检查间隔内的结构始终不变。

预检的 `request_sha256` 对校验后、未填充未传默认值的请求计算。每个 `tables[].schema_sha256` 对该表的 `[columns, primary_key]` 计算，保留列及主键顺序。两者均按 Python `json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=True)` 编码后取 SHA-256 小写十六进制。客户端可与本次请求及先前表结构对照，任何不符都应放弃计划。执行时仍需用 `expected_query_ref` 绑定预检。

字段不存在时，`error.scope.path` 指向请求中的字段位置。已知别名时，`next_action` 给出需重新描述的表，先核对当前字段含义再重新预检。别名不明时返回 `review_aliases`，应先检查基础别名 t 及各关联表的声明顺序。服务不会猜测替代列或改写后执行。

此设置用于防止调用方漏传引用。引用按请求和来源计算，不能证明调用方实际看过预检结果，不能替代授权、人工审批、预算检查或事务快照。

1. `describe_service` 查看当前限制。
2. `search_data_catalog` 发现获授权物理表，`describe_data_table` 取得准确字段和索引。
   已有完整表引用时，用 `query` 传入目录给出的 `schema.table`，同时设置 `exact_table=true`。服务在授权目录中按大小写精确匹配，之后才检查字段、关键词和分页。找不到时返回零项，不回退到模糊匹配。省略该开关时，`query` 仍按不区分大小写的子串搜索。

   同名表需按目录中的完整 `table_ref` 保留大小写。查表结构或预检遇到歧义时，`error.scope` 给出 `candidate_count`、最多 8 个授权示例 `example` 和 `examples_truncated`。通过当前服务的表搜索入口按 `next_action.arguments` 分页复核，确认 `readable` 和业务范围。未知表可刷新目录，拼写建议仅限可读表，指定模式时不会跨模式推荐。服务不会自动改写或执行请求。

   `metadata_terms` 接收 1 至 5 个关键词，每词最多 64 字符。去除首尾空白后按不区分大小写的字面子串匹配，所有词必须命中同一张授权表。SQLite 查表名和字段名。达梦还查 `ALL_TAB_COMMENTS` 与 `ALL_COL_COMMENTS`，依赖对应目录权限。每词返回一处依据，不返回注释原文。字段命中附带字段名。候选仅用于继续查证，`business_semantics_verified` 固定为假。可同时用 `query` 和 `required_columns` 限定范围，减少读取元数据的开销。
   没有表名时可传 `required_columns`，指定 1 至 8 个不重复的字段名，每个最多 128 字符，区分大小写。服务在授权范围内先筛选同时包含所有字段的表，再分页。可叠加 `query` 表名片段以减少元数据访问。SQLite 快照使用声明字段，仍须核对 `readable`。达梦按模式分批查列目录。搜索不读业务行，返回条数限制不限制元数据检索量。

   `describe_data_table` 同时返回 `field_candidates`。它只检查本次授权列定义，不另查业务记录。`numeric` 统计声明为数值类型的列，`calendar` 统计 DATE、DATETIME 和 TIMESTAMP 列，不计只含时刻的 TIME。每项的 `count` 记录已识别的列数，只有 `status=unique` 才返回原始列名 `column`。

   | 状态 | 智能体下一步 |
   |---|---|
   | `unique` | 结合任务核对字段含义、单位和时间粒度，再决定是否预检 |
   | `multiple`、`primary_key` | 有多个候选或唯一数值列参与主键。查阅字段定义和业务口径，不按列顺序选取 |
   | `incomplete_types`、`ambiguous_names` | 按 `missing_type_count` 核对缺失声明，或核查忽略大小写后重名的列 |
   | `unavailable`、`none` | 检查表的可读性和类型声明，必要时重新发现其他授权表 |

   不同表要分别核对。即使类型唯一也可能是非主键编码，`business_semantics_verified` 保持为假。旧服务缺少此字段时可读取 `columns` 与 `primary_key` 独立核对。

   多列均符合类型时，可在 `describe_data_table` 传入 `numeric_terms` 和/或 `calendar_terms`。每组 1 至 5 个字面词，每词最多 64 字符，去除首尾空白后不区分大小写，组内不重复。每组所有词都要命中同一候选列。SQLite 只查列名，达梦同时查该授权表的列注释，需要访问 `ALL_COL_COMMENTS`。表名、表注释、其他列和业务记录均不参与。达梦读取注释时会复核列名、顺序和类型，发现变化以 `schema_changed` 停止，需重新发现结构。这项核对不提供事务快照。

   原始 `field_candidates` 保持完整，`field_matches` 仅列出指定角色的筛选结果。仅当状态为 `unique` 时返回 `column` 和按输入顺序排列的 `matched_on`。同一个词同时命中列名和注释时优先报告 `column_name`，仅注释命中时报告 `column_comment`，不输出注释原文。空结果仅表示本次可见元数据未命中。多个命中应补充有区分度的词或明确列名，不能默认采用首项。

   按列关键词选择主表字段时，将表描述返回的 `field_context_sha256` 复制到 `request.expected_field_context_sha256`，预检和执行使用同一请求，并在执行时提供 `expected_query_ref`。摘要覆盖主表完整引用、列定义、主键及达梦所有可见列注释，包含其他可能成为候选的列。SQLite 不读注释，仍需按来源版本约束请求。

   预检或执行前摘要变化时以 `field_context_changed` 拒绝，重新发现并核准字段。达梦执行后还会复核，失败时丢弃结果，`executed=true` 表明查询已运行，不要自动重放。未指定该参数时沿用原查询策略。该约束只覆盖主表，不包括联接目标的注释、业务数据版本或事务一致性。

3. `prepare_data_query` 预检，保留 `query_ref`。
   SQLite 快照中以文本保存的 NUMBER、DECIMAL、NUMERIC（含精度和小数位声明）按数值筛选、排序、分组、去重及比较极值。精确边界请传十进制字符串。返回值保留源文本，等值分组可能返回任一等价写法。升级后涉及这些字段的旧查询需重新预检。SUM、AVG 仍受引擎运算精度限制。

   对时间列使用 `range` 时，TIME 需要日内时刻（如 `08:30:00`），DATE、DATETIME 和 TIMESTAMP 需要带日期的 ISO 边界。支持 TIME、DATETIME、TIMESTAMP 带 0 至 9 位精度声明。类型与边界不匹配时，预检指出出错的边界位置，不自动补日期。SQLite 按时间比较这些声明的字段，升级前涉及带精度时间筛选的查询需要重新预检。
4. `execute_data_query` 传同一个请求及 `expected_query_ref` 执行。

`query_ref` 绑定请求、服务实例、数据环境与驱动可观测的来源标识。升级到此版本后，旧引用需要重新预检。SQLite 对元数据文件、数据文件及各自非空 WAL 检查文件标识、大小和修改时间。若旧引用与当前预检不匹配，返回 `invalid_request`，`error.scope` 中的 `path` 为 `/expected_query_ref`、`executed` 为 `false`、`next_action` 为 `prepare_again`。此时应检查原请求及来源约束，重新预检并使用新引用。不要移除引用后重试。预检可能读取元数据，未执行仅指本次业务查询。若预检或读取期间检测到来源变化，返回 `source_changed` 并丢弃结果，`scope.executed` 分别为 false 或 true。应重新预检，重新取得本次比较所需的明细和汇总。

先从 `describe_service` 的 `data.source_revision_mode` 判断是否支持跨调用版本核验。`sqlite-v1` 表示文件版本摘要，`unavailable` 表示无法核验。若任务要求版本一致且声明缺失或无法核验，在读取记录前停止。

同一来源的连续读取可在首次成功后，把 `data.source_revision` 作为后续请求的顶层 `expected_source_revision`。仅在工具契约声明时传入。版本变化返回 `source_revision_mismatch`，应放弃本轮结果并从首次读取重新开始。达梦暂不提供可比的数据版本，带约束时返回 `source_revision_unavailable`，不得自动去掉约束重试。文件版本不能保证事务快照，也不能替代身份校验或查询预检。

SQLite 的表搜索、表描述、预检和执行成功时，在 `data.source_revision` 返回同一来源版本标记（`sqlite-v1:` 加 64 位十六进制摘要）。核对各自服务实例后，可对同机、相同来源标识和同一组实际 SQLite 文件跨请求比较该字段，包括独立目录 MCP 的读取结果。明细与汇总有各自的 `query_ref`，仍须分别绑定。仅在确认 `service_busy` 且 `error.scope.executed=false` 后，才可在服务恢复时重新预检并显式补取缺失的查询。若新预检与保留明细的版本不同，应重新获取整组数据。达梦不提供此版本标记。

引用无法查回历史快照。文件属性检查可能因 WAL 检查点而要求重新预检，也无法识别文件属性完全相同的变更。达梦来源标识只包含连接身份。两种来源均不保证跨请求事务一致性，`transaction_snapshot_verified` 保持 false。

```json
{
  "request": {
    "table": "SG_DATACENTER.SG_CON_PWRGRID_B",
    "columns": ["t.ID", "t.NAME"],
    "filters": [{"field": "t.ID", "op": "eq", "value": "从目录取得的原始ID"}],
    "limit": 10
  }
}
```

`tools/list` 中包含完整嵌套查询参数 Schema。最多2个等值关联、30个条件、40个输出、1000行和2MB；条件支持 eq/ne/gt/gte/lt/lte/range，range左闭右开。另支持 `in`，例如 `{"field":"t.ID","op":"in","value":["a","b"]}`。数组不能为空或含 null，单次请求所有 `in` 合计最多 100 个值。分批查询需逐批预检，核对完整返回和标识集合。聚合支持 count/count_distinct/min/max/sum/avg；聚合时 columns 必须与 group_by 一致。无原生 SQL、写操作或通用函数入口。

结果信封为 `status/data/error/provenance`。结果截断由 `data.truncated` 和 `whole_result_returned` 表达，不代表业务数据完整性。预检指纹不是事务快照，预检也不保证耗时。

单SQL默认20秒，总调用60秒。SQLite进度回调和达梦驱动原生超时负责中止。超时查看可用索引与时间切片建议，不原样无限重试。输出行数限制不限制扫描行数；独立服务没有网关聚合预处理缓存，也不启动后台全表构建。

查询服务是单独授权的数据访问通道，不是总线失败或无权限时的自动替代。不同来源的对象 ID 不能直接混用；同源结果不构成独立佐证。

## 测试与打包

```sh
make install                 # SQLite/合成测试无需达梦驱动
make test
make build
make image                  # 默认 linux/amd64，依赖下载需要网络
# 已缓存依赖时：make install UV_FLAGS=--offline
# 使用现有解释器：make test PYTHON=/absolute/path/to/python
```

`uv.lock` 和 `requirements.txt` 固定依赖。离线构建使用 `Dockerfile.offline`、纯Python基础镜像、Linux amd64 `site-packages/` 和本项目 `wheels/`；不继承网关应用层。代码来源见 `COPYING-SOURCES.json`，驱动修复须同时核查目录项目。

每个达梦连接在查询前执行 `SET TRANSACTION READ ONLY`，设置失败即关闭连接并拒绝查询，退出时回滚。参见[达梦只读事务说明](https://eco.dameng.com/document/dm/zh-cn/pm/management-affairs.html)。这约束服务当前事务，不改变数据库账号本身的权限。

Makefile 默认只显示帮助，不启动服务、不连接内网。`run` 必须显式指定 CONFIG；`test` 使用临时 SQLite 和合成夹具，不读取部署凭据。可用 `make -C 项目目录 ...` 从其他目录调用。

### 聚合结果的空值核查

`sum`、`avg`、`min`、`max` 的预检和执行结果包含 `data.aggregate_review`。通过 `count(*)` 取得筛选及关联后的输入行数，通过 `count(字段)` 取得非空行数。多个聚合使用同一字段时共用计数。去重计数不能替代非空计数。

- `count_status=append_counts` 时，可把 `append_counts` 中的项追加至原 `request.aggregates`，保留筛选、关联、分组及来源约束，重新预检并使用新的 `query_ref`。服务不会自动改写请求或补查。
- `output_limit` 表示一次补齐会超过 40 个输出，先减少投影。`ready` 表示已包含所需计数。
- 执行后，`fields[].result_rows_by_input_state` 按字段统计各状态的**结果行数**。无分组时通常只有一行，分组时每行代表一个组。输入无记录为 `empty_input`，全部为空为 `all_null`，部分为空为 `some_null`，没有空值为 `no_null`。缺少计数为 `unknown`，计数与输出矛盾为 `inconsistent`。若没有返回任何组，统计为空。
- `scope=returned_groups_only` 仅覆盖已返回的组。`invalid_scalar_result` 表示未取得完整的单行聚合结果。即使 `complete_result` 也不能证明时间覆盖完整、关联无重复或业务口径正确。数值 0 是非空值，不能用来替代缺失记录或空值。

### 时间窗口的重复时刻核查

对声明为日期或时间的字段，`range` 使用左闭右开区间。起止相同、倒置或同字段多个范围无交集时，预检会指出冲突的筛选条件。达梦的同一字段不能混用带偏移量和不带偏移量的边界。`TIME` 只表示日内时刻，不能据此核准日期范围。

带时间范围的聚合预检会在 `aggregate_review.time_windows` 中标明字段和筛选条件下标，并在缺少时建议补齐行数及时间去重计数。去重可能扫描完整输入，需由调用方评估预算。独立的关联键核查保留原有投影。

- `status=observed` 时，每组用 `count(*) - count_distinct(时间字段)` 计算同一时刻多出的行数。返回组的合计为 `repeated_time_rows`，出现重复的组数为 `result_rows_with_repeats`。未分组时按一组计算。
- 缺少计数时返回 `unknown`，计数冲突时返回 `inconsistent`。截断时只核对返回组。重复时刻可能来自不同对象、来源或关联展开，不能自动删行。无重复也不能证明采样完整，仍需逐一核对业务键、采样周期、预期时间点和数据质量。

### 关联查询的漏行和重复键核查

带 `joins` 的预检返回 `data.join_review`。其中 `edges` 逐项列出字段类型、主键匹配范围及右表过滤条件在原请求中的下标。主键匹配 `full` 只表示字段覆盖声明的完整主键，`partial` 表示只覆盖复合主键的一部分。没有主键证据时为 `unknown`，有主键但该字段不属于主键时为 `none`。内关联和关联后的过滤可能减少行数。`duplicate_sensitive_outputs` 提示重复行可能影响哪些计数、合计和平均值。

#### 从授权元数据核对外键

达梦连接没有可核对的数据版本。每次调用 `describe_data_table` 都会重新核对表或视图的可见性并读取列定义和主键，无需等待目录缓存过期。若列定义已不可见，返回 `schema_unavailable`，应重新发现授权表。结构刷新不提供数据快照，旧计划被拒绝后仍需重新预检。

在 `describe_data_table` 中显式传入 `include_foreign_keys=true`，仅按当前表向外查找指向已授权、可读表完整主键的声明。该操作不查询业务记录。每项 `foreign_keys` 给出 `target_table` 和按外键声明顺序排列的 `pairs`，每对含 `source_column` 与 `target_column`。按原顺序使用全部配对，不能分别按列名或目标主键顺序排序。

- 若原表声明外键指向待关联表，在该条 `joins` 中指定 `foreign_key_direction="left_to_right"`。若新表声明外键指向已有表，则用 `right_to_left` 并交换每对字段的左右方向。首对填入 `left` 和 `right`，其余依次放入 `additional_pairs`。不指定方向时仍允许自行核实的显式关联。
- 指定方向后，预检及执行时必须能重新确认完整配对。达梦读取后也会复查，声明消失时丢弃数据。预检的 `edges[].confirmed_foreign_key_direction` 只表示已核对声明。仍需核查数据完整性、重复和漏行。
- 当前查直接连接的 SQLite 表及达梦启用的外键和主键，要求标识符拼写与目录一致。仅支持唯一约束的目标不在范围内。每次最多检查 1000 行约束元数据、40 个可见目标表，每项最多 40 对字段。视图、未连接表及映射快照返回 `foreign_key_scope=unavailable`。空列表不能证明两表之间没有业务关系。

#### 多字段等值关联

若当前工具契约中的 `joins` 支持 `additional_pairs`，可在同一个关联中提交多对字段。原有 `left` 和 `right` 是第一对，最多再加 39 对。各对在同一条 `ON` 内用 `AND` 连接。所有左字段属于第一对的左别名，所有右字段属于新表别名，每一侧字段不可重复。下例字段名仅说明请求格式。

```json
{"table":"schema.target","alias":"r","kind":"left",
 "left":"t.A","right":"r.X",
 "additional_pairs":[{"left":"t.B","right":"r.Y"}]}
```

预检的 `edges[].key_coverage.left` 和 `right` 分别报告全部字段合起来覆盖的主键范围。`missing_fields` 给出缺少的主键字段，主键未知时为 null。单个字段的 `primary_key_match` 仍按该字段单独判断。任一对的声明类型不同，整条关联的 `declared_types_differ` 为 true。

只有现场关系定义或其他可核实依据才能确定字段配对。即使两边均为 `full`，仍可能配错字段。服务不会自动补键或把空值当成相等。增加或调整配对后必须重新预检，原引用失效。

#### 一条语句同时核查主表及关联结果

若无法取得可比较的数据版本，优先使用 `join_review.coverage_projection`。仅在主表有可见的完整主键（1 至 40 列）时提供。先审核 `base_count_check.omit_filter_indexes` 和扫描成本，主表计数分支只保留主表条件，可能扩大扫描范围。关联分支保留原查询全部关联及筛选条件。两边都可能扫描全部匹配行。

将 `coverage_projection` 覆盖到原请求上，保留原始 `joins`、`filters` 和来源约束。核查请求的 `join_coverage_check` 必须等于按声明顺序排列的完整主表键。即使服务允许普通请求跳过预检，此操作也必须单独预检，并携带新的 `expected_query_ref` 执行。服务在同一条只读数据语句内分别分组并汇总，再合并两行计数，返回一行六个计数。预检、结构复查仍会读取元数据。

- `count_status=compared` 时，`base_key_coverage.missing_nonnull_keys` 为关联和筛选后减少的完整键数。主表键有空分量或重复时，`missing_base_rows` 为 null。关联后的重复和空键行数见 `observed_key_counts.t`。其他别名需单独核查。
- `inconsistent` 或 `incomplete` 时不推断缺失行数。若全部为左关联且只有主表过滤条件，主表键减少也属于矛盾。
- 一条语句可减少跨调用期间的数据变化影响。它不证明事务快照、业务关系正确或其他查询读取了同一批数据。核查与业务汇总仍是不同语句。

#### 分开核查各表的键

如需核查，单列主键可在原请求上覆盖 `key_check_projection` 中的四项，保留表、关联和过滤条件。核查按过滤后的完整关联结果统计，取消原分组。该对象为空时不要自行选取复合主键中的一列。新请求须另行预检、评估扫描成本并用新引用执行，仍需携带原来源约束。即使只返回一行，去重统计也可能扫描整个输入。

执行成功后，`observed_key_counts` 按别名报告空键行数和重复的非空键行数。后者等于非空键计数减去非空键去重计数。单列核查仅覆盖 `single_key_fields` 中的键，`unchecked_aliases` 未核查。缺少结果不能当成零。空键可能来自左关联未匹配或源字段为空。重复键不能定位是哪一步引入重复，零重复也不能证明未丢行、关系正确或跨调用快照一致。应按业务统计对象决定能否聚合，服务不自动去重。

若要判断关联后减少了多少主表键，仅比较总行数可能漏掉同时发生的丢行和重复。可用 `join_review.base_count_check` 单独统计关联前的主表。先审核 `omit_filter_indexes` 中的关联表条件，去掉这些条件可能扩大扫描范围。服务不会自动执行。按下例构造全新请求，只保留主表过滤条件。

```python
hint = review["base_count_check"]
baseline = dict(hint["projection"], table=hint["table"],
                filters=[request["filters"][i] for i in hint["keep_filter_indexes"]])
```

单独预检，核对返回的 `request_sha256` 与提示一致、主表结构与原预检一致，再按同一来源约束和新引用执行。只比较来源版本一致且完整的结果。来源版本无法确认时保留不确定性。

- `single_base_key` 和 `composite_base_key` 下，先确认 `base_rows = base_nonnull = base_distinct`。此时 `base_distinct - t_distinct` 表示关联及过滤后减少的主表键数。关联条件可能有意排除部分对象，需再核对业务口径。负数或计数矛盾时停止推断。
- `composite_base_key` 的投影使用 `base_key_check`，按声明顺序核对主表完整复合主键（2 至 40 列）。不得与关联、`join_key_check`、其他输出列、分组或聚合混用。任一分量为空都不计入 `base_nonnull` 和 `base_distinct`。关联后须使用同一主表的 `composite_key_projections["t"]` 核查。两次核查都可能扫描全部输入。
- `row_count_only` 仅比较行数，主表缺少可核查的完整主键时无法据此判断键覆盖。

复合主键请从原预检的 `join_review.composite_key_projections` 选择一个表别名，将该项的全部字段覆盖到原请求，再单独预检。例如 `probe = {**request, **review["composite_key_projections"]["t"]}`。只接受同一别名下按声明顺序排列的完整主键（2 至 40 列）。不能只选前缀、混用不同别名、同时提交其他列、分组或聚合。逐个别名核查时都从原请求开始，保留相同来源版本。

`join_key_check` 在数据库内按全部键列分组，再汇总成一行，不拼接键值，不返回键明细。`joined_rows` 为关联过滤后行数，`别名_nonnull` 为所有键列均非空的行数，`别名_distinct` 为完整非空键的组数。任一分量为空都计入 `null_key_rows`。结果的 `composite_key_alias` 标记本次核查的别名。分组遵循源数据库的比较规则，仍受查询超时限制。
