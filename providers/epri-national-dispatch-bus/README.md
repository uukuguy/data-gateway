# 国调总线 · 电科院

独立提供方 `epri-national-dispatch-bus` 的实现目录。当前交付可恢复执行底座、只读模型/目录适配和原生网关工具。66已注册4个工具集、14个工具。组织模型暂未授权；原始量测已接入，详见 docs/releases/2026-11-09-national-measurements.md。

## 代码边界

- `planning.py`：显式来源/时区/语义绑定，按最大窗口及自然年生成半开分片。
- `execution.py`：SQLite事务检查点、独占推进、显式失败恢复、取消、总请求/单页/推进时间预算；结果按追加序号游标读取。
- `source.py`：有界持久Java会话及模型记录规范化；代理错误和业务错误分开，保留编码与显示值。
- `java/NationalBusReadBridge.java`：运行于现场JRE8及既有SDK之上；只接受六类模型的getDataList，不接纳任意Java调用或SQL。显式UTF-8输出，避免现场locale损坏中文名称。
- `acceptance/user-query-cases.json`：38条用户查询意图，复用内网指令的查询形态；实际对象、指标、时间和预期值必须从国调源重新取得。目前所有意图标为not_run，不把底层测试视为自然语言任务通过。

原始生产记录、SDK、连接配置和凭据不进入此目录。宿主网关构建包含Python包；Java class需通过本目录Makefile单独构建并随现场SDK配置交付。

## 执行约定

`plan_query(source_fingerprint,start,end,max_window_seconds,timezone,query)`产生QueryPlan。
`QueryEngine.create(plan,max_source_calls=...)`创建持久任务。
`advance(job_id,fetch,source_fingerprint=...,max_calls=...,max_elapsed_seconds=...,retry_failed=False)`推进；fetch接收`(shard,cursor,timeout_seconds)`并返回Page。

适配器必须遵守传入的超时和页预算，返回明确序列身份、单位、带时区时间和quality=valid/invalid/unknown。未知源质量标志不得默认解释为valid。任务完成表示源分页执行结束，不自动证明采样覆盖；Page.coverage_verified仅可由实际覆盖证据赋值。

每页记录、聚合及下一游标原子提交。重复时间点按序列身份去重，值/单位/质量冲突拒绝。统计按序列和单位分组，保存count/sum/min/max及极值时刻，均值从总sum/count计算；未知与无效质量分别计数。sum只是样本和，不是电量。均值采用50位十进制上下文，非终止小数会舍入；未提供积分、分位数或事件算法。

`cancel`阻止后续提交与源请求，不声称远端SQL/RPC已取消。源请求失败不会自动重试；已提交页保留，显式恢复从其下一游标继续。总请求预算包括失败和结果未知的源尝试，耗尽后不自动增加预算。

`summary`的聚合组也支持有界游标分页，避免多对象结果一次全部回传。

`read(job_id,cursor=...,limit=...)`采用(job,seq)索引续读，避免深OFFSET扫描；任务推进中新序列不会使旧游标移位。结果可能未完成，需读取state及partial。此版本的SQLite schema为研发初版；正式接入前需冻结版本/迁移协议和保留/清理策略。

## 验证

运行 `make test`、`make validate`。前者仅用合成记录及本地进程，JDK存在时额外验证ASCII默认环境下的中文输出。后者使用三年合成时序、注入源失败、重启与独立公式核对，不访问生产源。

`make bridge`用JDK构建Java8 class；现场只有JRE即可运行。`scripts/validate_national_bus_source.py`为显式现场验证入口，须提供java、classpath、cwd、evidence-dir；不要在本机配置跨网代理来传回业务响应。现场JRE若只读挂载到隔离容器，需同时保留其tzdb.dat符号链接指向的时区库；测试容器还须具有明确的主机名IPv4映射。

## 当前工作台入口

66工作台 http://192.168.72.66:18787/ ：“网关能力总览”中显示“国调总线 · 电科院”，可独立开关3个工具集；“工具调用验证”可调用8工具；“历史验证记录”的已保存案例提供4个国调示例。工作台原生参数表单/JSON、状态、结果、诊断和证据下载均复用公共组件。

公开工具：discover_national_bus、search_national_directory、query_national_model_records、prepare_national_query、advance_national_query、get_national_query、read_national_result、cancel_national_query。源端明细/聚合任务持久保存，支持字段投影、结构化条件、分组和count/sum/avg/min/max；每次推进最多8页/30秒，显式总请求预算。实际源扫描成本未知，不把输出分页当低成本承诺。部分源count或分页改变时停止并报告，不自动跳过。

## 部署组成

provider目录及contracts挂载到网关和工作台，配置toolset_sources追加3个原生契约路径；tool_connections独立配置见config/providers/epri-national-dispatch-bus.example.json。SDK桥接独立Compose服务，使用现场JRE8与SDK，只监听Docker宿主172.17.0.1:19021，以专用令牌认证；不对用户或模型暴露SDK报文或任意SQL。SDK共享会话排队也受调用截止限制；队列超时不延后启动源请求。

已有实例的配置变更必须按scripts/instance_config.py的基线校验/rebase语义迁移，先核对旧Settings指纹并备份active.json，只替换base指纹，保留entries/policy。不能删注册状态重建。66部署回执见docs/releases/2026-11-09-national-provider.md。

## 当前未闭环

源字典检索、模型查询持久任务、源端聚合和正式MCP/工作台现已接入；完整字典同步/离线检索及通用SQL大表自动分区仍未完成。原始量测按年及有界窗口拆分，后台持续执行并保存结果。SDK中isNull=1代表数值存在；time为记录时间，collectTime单列保留，单位和业务质量未知；组织模型暂未授权；不自动使用内网关系或数据补齐。真实源COUNT聚合与小范围明细已验收，电网及机组原始量测、短范围跨年量测已通过真实源验收；多年大范围全量性能和完整自然语言端到端性能尚未验收。

## 面向智能体的指导

提供方自描述集中在 `src/epri_national_dispatch_bus/self_description.json`，同步至4份契约；用 `scripts/generate_national_contracts.py`重新生成描述与schema。智能体从发现结果、工具description/inputSchema及provenance.next_actions获得操作指导。量测发现可限定method/object_ids/metric_id，读取本源已有成功证据的数据源绑定；附原时间窗可生成prepare参数。它不是全部源键的穷举，新对象缺证据时明确报告，不猜数据源、不改日期。

空结果与覆盖未知返回partial及明确gap；后台源span与job/shard关联。详见 `docs/releases/2026-11-09-national-agent-guidance.md`。


### SQL执行预算与后台推进（2026-11-10）

准备结果的 `plan.execution_policy` 持久记录分类、单次源等待和累计源执行预算。默认如下：

| 类型 | 单次秒数 | 任务累计源执行秒数 |
|---|---:|---:|
| metadata：元数据目录 | 10 | 60 |
| model_detail：普通模型明细 | 30 | 300 |
| history_detail：历史明细 | 60 | 900 |
| aggregate：普通聚合 | 60 | 900 |
| historical_aggregate：历史大表聚合 | 120 | 3600 |

实例连接配置可加入 `query_policy`，例如 `{"historical_aggregate":{"source_timeout_seconds":90,"max_total_source_seconds":1800}}`。单次硬上限120秒，累计硬上限7200秒，另受max_source_calls限制。分类由元数据表、年度历史表/月表及结构化aggregate标志决定；不是任意SQL正则猜测。已有计划保留其准备时预算，配置修改不悄悄改变在途任务。

同步advance仍有30秒/最多8页的交互预算；上页耗时表明无法容纳下一页时暂停，保留结果。长查询用 `advance_national_query(job_id=...,background=true)` 启动一次，随后 `get_national_query` 只查进度、`read_national_result` 只读已存页。每个provider实例最多一个结构化后台worker。后台页可获得完整类型预算，客户端连接无须阻塞到SQL结束。

桥接内部携带有界截止并预留返回时间；长查询与交互调用使用两个独立、各自串行的SDK进程。任务取消不宣称远端SQL已取消。进程中断后在途结果未知的页会被持有并保守记入一次超时预算，需要显式retry_failed，绝不自动重发。

### 年度交付的口径与时间语义

`discover_national_bus(business_goal="负荷", business_scope="全口径优先", ...)`
按当前对象表的源指标定义优先解析唯一全口径发受指标。未提供口径仍要求明确；
全口径缺失、目录不完整或多候选时停止，不自动回退调度指标。
返回源原名和 selected_scope 后，仍须按对象/指标发现实际数据源，并验证原窗口覆盖。
该选择不把发受电力解释为全社会终端用电。

原始量测使用 dataType=0。`sample_minutes=60` 不执行小时均值计算；
任务准备、状态、结果与下载报告的 `temporal_semantics` 明确记录原始采样、
未聚合以及预期时间网格。点数相同但时间偏离网格不能证明覆盖完整。
默认原始 CSV 保留源值。显式调用 `prepare_national_export(source_job_id=..., source_kind="hourly_mean")`，可从已完成且采样步长小于60分钟的量测任务生成独立小时均值 CSV。按对象/指标/来源分别计算有效样本算术均值，保留空桶并披露输入步长、有效/未知/无效点数、时间网格和窗口完整性；不完整桶的均值只代表已有有效样本，不补零。该过程只读已持久化数据，不重新取源。

### 量测任务恢复与源证据运维

量测任务在源请求前写入尝试记录。每次尝试有独立 ID、分片和游标，状态可从 `get_national_measurement_query` 的 `recent_attempts` 查看。`reserved` 表示已登记，`dispatched` 表示进入源调用，`committed` 表示结果页及证据摘要已随游标一起提交，`failed` 表示该次处理失败，`unknown` 表示中断等情况使源端结果无法确认。任务取消时若已收到回包但未提交结果，尝试记为 `cancelled`。返回最多最近 20 次，更多时 `attempts_truncated=true`。升级前的历史任务没有尝试记录。

进程重启或再次续跑时，网关先确认没有活跃持锁者。若上次仅预留预算就中断，尝试记为 `not_dispatched`，保留已扣额度。若结果已经提交，从已提交游标继续或直接完成。若中断发生在派发后且结果未知，或者旧任务没有可核对的尝试记录，任务标记失败，调用方确认后通过 `fetch_national_measurements` 显式传入 `retry_failed=true`。已提交的分片不再请求。中断发生在源调用之后、结果提交之前时，源端实际执行情况仍未知，重试可能再次请求同一分片。取消只停止后续步骤，不能证明远端请求已取消。

源响应证据位于 provider 状态目录下的 `measurements/source-pages/<job_id>/`。每次成功接收并归一化的响应生成独立文件，采用任务内的尝试 ID。每个已提交分片在 SQLite 的 `shards` 记录中关联证据文件 ID 和 SHA-256。来源绑定发现只采纳已提交、摘要一致的记录。升级前已提交的旧格式 `<shard>.json` 仍可读取，但旧文件没有摘要绑定，不具备新格式的完整性核对能力。

当前源码将源证据限制为每任务最多 1 GiB、所有任务合计最多 10 GiB，暂不提供运行时配置。写入时以跨进程文件锁串行检查，超出限制会使当前任务失败并返回存储预算错误。每次新证据写入时，自动清理超过 7 天的未提交文件。其他任务仍持有任务锁时，其文件全部保留。已提交分片引用的证据不会被自动清理。这个机制不自动释放已提交数据，配额满时需要运维人员根据业务留存要求备份、核对后处理，不应仅删除文件而留下有效摘要。全局额度不含 SQLite、日志和其他产物，部署时仍须监控状态卷整体使用量。没有新证据写入时不会触发自动清理。

排查时先查询 `get_national_measurement_query`，记录 `job_id`、状态、`recent_attempts`、`committed_evidence_pages` 和 `failure`，再查看部署环境的状态目录及磁盘容量。释放容量、恢复源服务后，对失败任务使用显式 `retry_failed=true`。不要通过重建数据库或删除任务锁来强制恢复运行中的请求。数据库与源证据须一起备份，证据含真实请求和业务数据，只能在授权环境内留存。

以上恢复、持锁清理、容量上限及篡改检查经过合成离线测试。尚未对真实国调源验证进程强杀、共享文件系统锁语义、10 GiB 容量边界或运维清理流程。部署到共享存储前须确认该文件系统支持跨进程 `flock` 和一致的 SQLite 写入语义。
