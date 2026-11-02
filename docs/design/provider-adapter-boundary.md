# 提供者适配边界：记录与映射时序

当前实现位于src/data_gateway/providers.py。目的：分开数据提供者身份、访问渠道与业务操作绑定。它不替代现有数据库引擎或MCP契约。

## 已有实现

ProviderDescriptor包含provider_id、label、kind、channel、source_id、driver、origin。合成来源kind=synthetic、channel=database、driver=sqlite；来源身份不由存储驱动决定。标识在网关实例内使用，跨网关引用仍需结合instance_id；source_id不改写既有对象/指标引用。

ProviderRegistry显式登记提供者和同步操作处理函数。调用必须给定provider_id和operation，不根据名称猜测、不合并多个来源、不自动回退。重复注册拒绝，未注册来源返回provider_not_registered，未绑定操作返回source_capability_not_configured；两者均为unavailable并标记not_attempted。

当前绑定records.query供Gateway.query_source_records使用；配置database_series时另绑定series.query供Gateway.query_database_series使用，query_object_series经原引用校验后也进入该路径。数据库适配复用DatabaseSourceAccess及原query_records，保留原分页、查询限制和错误分类。Result.provenance.provider增加来源身份；诊断provider.execute子span关联现有调用，仅记录状态和耗时，不记录参数、SQL或业务响应。

discover_gateway和discover_data_capabilities均提供providers。configured_operations仅是已迁入新边界的操作，不是该来源完整业务能力清单；operation_inventory_complete=false和operation_scope明确这一点。完整对外工具能力仍使用tool_availability，业务数据覆盖以实际证据为准。

## 独立团队的接缝

适配实现只注册明确、经过验证的操作，返回既有Result封套；无需创建另一个对外MCP工具集。不要在处理函数中引入未经核准的语义换算或静默替代来源。具体新业务工具仍可按业务价值新增/改进，不受当前操作名列表强制约束。

接口已支持同步与异步处理函数；既有MCP线程入口可桥接异步适配器，独立异步调用方使用 execute_async(timeout=..., limiter=...)。共享deadline、取消与追踪已在已迁移入口实现。RemoteMCP真实会话、服务总线真实协议、权限主体及动态扩展工具注册尚未实现；不能把fake handler验收称为真实MCP或总线接入。

## 验收

4项提供者测试覆盖显式路由、不回退、重复登记、查询值保留、源连接错误保持、无凭据达梦配置发现、父子追踪与日志不保存载荷；相关契约10、工具发布8、语义探索6、合成suite5合计33项通过。

临时合成quick实例18007/18793验证65工具Schema与现有合成服务一致，原生记录调用成功、来源身份准确。证据runtime/synthetic-grid-library/provider-boundary-acceptance.json。该临时实例验收后停止。本机联调、本机研发和常用合成服务均未升级本切片。

## 映射时序切片

series.query复用database.access.query_series，既有映射、宽表读取和统计缓存路径不变。source_id仍表示原测量来源，不与provider_id互相替换。缺测no_records、来源歧义和单位未知保持原语义；provider身份附加于返回封套，不重写业务值。统计内部单项保留原有source_instance/source_id证据。

采用显式series_provider_id绑定，无自动故障转源；测试中的fake MCP handler仅验证替代实现边界，并未建立真实MCP会话。预登记数据直接入口和其它业务模块尚未全部迁移。

最新65项相关测试及临时合成HTTP链路通过；查询60分钟、重复统计一致、缺数据正确分类。证据provider-series-acceptance.json。临时实例停止，现用服务均未升级。


## 请求预算与协作取消（研发代码）

`execution_budget.py` 使用上下文传递同一单调时钟截止时间和取消信号。嵌套预算只能缩短，不能重置或延长；并发队列等待计入预算。当前 MCP 入口仅覆盖 `query_source_records`、`query_database_series`、`query_object_series`，不影响后台模型构建任务。Provider 分发前后及数据库读取前后检查预算，避免超时后继续调用下一来源或返回过期成功结果。

SQLite 使用 progress handler 中断执行中的查询，连接锁等待受剩余时间约束。取消保留协议取消语义；预算耗尽返回 `query_timeout`。线程不被遗弃，原并发名额保留至线程退出和资源清理完成。

这是协作机制，不是任意驱动的强制终止器：不合作的阻塞操作仍须依靠原生连接/读取超时。Dameng、未来 MCP 和服务总线适配器仍需逐一接入剩余预算及取消检查；当前不能宣称全工具链均支持立即取消。该切片未部署到现用服务。


### 达梦预算准备及合成 HTTP 验收
JDBC 每次语句使用当时的剩余预算设置秒级 `setQueryTimeout`，遍历结果时检查取消；dmPython `connection_timeout` 使用剩余预算，连接返回后再次检查并在到期时回滚、关闭。驱动秒级参数最小为1秒，存在精度边界。JDBC 建连仍未接入可验证的原生超时；dmPython执行中阻塞仍不能主动中断。达梦验证仅模拟驱动，未连接内网数据库。

临时 quick 合成实例18007/18793完成实际HTTP握手、65工具Schema比较、对象指标发现、60分钟时序、重复统计与缺数返回，随后停止且端口释放。证据 `runtime/synthetic-grid-library/provider-budget-acceptance.json`；HTTP验证正常业务路径，预算/取消由隔离测试验证，不冒称HTTP取消链已经验收。现用18001/18003/18005未修改或重启。


### 预算诊断链
三个已接入预算的查询入口在原工具span下增加 `execution.budget`，provider及database读取保留父子关系和task_id/run_id/trace_id。结束事件记录budget_ms、queue_wait_ms、worker_started、remaining_budget_ms、cancellation_requested；provider结束事件记录provider_id、operation、channel。失败和取消也保留字段，取消分类为cancelled/request_cancelled。排队期间超时的worker_started=false，不能解释为源数据库慢。

这些都是网关诊断元数据，不写请求参数、SQL或业务结果。queue_wait_ms包含线程调度时间，不是数据库耗时。预算耗尽与用户取消仍有不同错误语义；外层任务没有提供task_id/run_id时只声明gateway_only，不推断完整前端任务链。本切片仅本地代码验证，尚未部署。


### 按任务汇总诊断
研发代码新增 `diagnostic_summary.py`。命令行保留原 calls，并附summary；加 `--summary-only` 仅返回任务汇总，例如：

```sh
.venv/bin/python -m data_gateway.diagnostics --path /path/to/calls.jsonl --task-id summer-task --run-id run-1 --summary-only
```

汇总按request_id归并，超时/取消每请求计一次；列出最慢10次调用及排队、数据库读取、provider、未结束span信息。父子span时长不累加成总任务时长，并发请求亦不相加推断墙钟时间。缺父调用、未结束span、读取达到上限会标记observation_incomplete。只表示保留日志中的网关观测，不证明完整前端任务或远端调用已覆盖。摘要使用固定字段，不复制业务载荷；原详细calls输出兼容保留。此功能未部署现用实例。


## 异步适配接缝与工作台验收

`ProviderRegistry.execute_async` 和既有 MCP 工作线程入口共享显式路由、Result封套、请求预算与并发名额。async处理函数在事件循环执行，保留 task/run/parent span 上下文，剩余deadline约束异步等待。取消或超时会等待适配器finally清理，不自动重试或改用其它来源。同步调用方若直接调用含async处理函数的execute，须处于AnyIO工作线程；普通异步调用方使用execute_async。适配函数必须保持协作取消，禁止自行屏蔽取消或创建脱离请求的后台任务。此能力不等于已完成外部MCP会话生命周期、认证、连接池或总线协议。

工作台 `/diagnostics` 通过 `/api/diagnostics` 读取显式配置的本实例诊断文件，不接受客户端文件路径。扫描当前日志及5份轮转，每份最多4MB、最多保留10000事件；最近任务50项，调用200项，单调用阶段50项。截断/缺父调用/未结束均有说明。摘要不复制请求参数、SQL、业务响应；后台文件读取在线程中完成。未配置日志与尚未观测到日志分别返回，不借用其它实例的日志。此页面不发起业务查询。

隔离验证使用手工生成的summer-demo/normal-demo日志：桌面显示2调用/1超时/1未结束，390px视口无横向页面溢出；临时18793已停止。发现并修复MCP根日志将业务error记为协议ok的问题，partial/unavailable/error和首个结构化gap原因现在保留。所有改动尚未部署现用实例。


## 操作版本与替代登记
`OperationDefinition`声明操作revision及可选replaces，`OperationBinding`精确指定提供方/操作/版本；`execute_binding`版本不符时在访问来源前返回provider_operation_revision_mismatch，不自动回退。可通过register_operation逐项添加能力，但不覆盖已注册操作。登记发生于实例装配阶段，不提供运行中的热替换。替代声明不等于兼容性验证，不改变现有MCP工具Schema，也不自动发布外部原生工具。原callable注册继续兼容，但不冒称有版本；现有数据库records.query/series.query登记为revision 1。操作版本独立于MCP业务工具版本、实例构建版本与数据版本。
