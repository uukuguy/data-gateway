# Live Session Checkpoint

> Updated: 2026-11-02 13:45. **Session remains active — not a final handoff.**

## Intranet deployment milestone closure

- 用户授权内网部署里程碑收口并打tag；已创建本地附注tag v0.1.0-intranet-integration-20261102，指向3bb96b0；未推送远端。
- 当前源码指纹3ea82196e468f723a55d7ce2ded4ba9c90c8bded495e810b70bd90a78b14c553与正式部署镜像匹配。部署/浏览器既有验收保留；本次SSH重检超时。
- 全量641项：22失败17出错（284.254秒），未全绿、原因未完全核清。清单见docs/releases/2026-11-02-intranet-integration.md。
- 仅关闭内网部署及工作台修复切片，P07整体仍active，不宣称业务全部完成或新版本全量通过。
- tag纳入源码、契约、配置模板、测试和维护文档；原始业务验收载荷、凭据、runtime镜像/状态不纳入。原始材料保持原位，不删除；本机Git排除规则在.git/info/exclude，已跟踪报告本机改版归档runtime/git-cleanup-20261102。
- 下一步：逐项归因并处理全量回归问题，再推进完整Capstone/真实源联合验收；不要把部署tag解释成业务验收通过。

## Latest execution/data assessment deployment

- 用户要求“数据问题另算，网关保证工具可用”。三工具结果新增provenance.result_assessment；原partial/gaps保留为数据完整性，不偷偷改成ok。
- 已完成读取且仅有已知数据/范围发现时工作台显示执行成功，数据质量与范围中文提示单列。未知/超时/relation_incomplete不升级成功；source_cause_verified=false。
- 内网浏览器真实get_section_definition/get_transfer_route_paths/get_network_connectivity均验证执行成功；27项针对性映射/状态/界面测试通过。完整性/电气模型未因此验证。
- 四实例源码统一8d919d2412e6；内网镜像0.1.0-20261101-3ea82196，55工具19集，双容器健康、MCP/达梦目录/独立管理鉴权复验通过。
- 本机联调监督61545，本机研发61608，合成验证62169；身份与连接文件不变。
- 真实数据告警根因未在本轮确定，不把显示执行成功误写为数据正确/模型完整。未改业务数据。旧版与状态备份保留。
- 下一步：用户刷新工作台；若出现新的partial/错误，先查result_assessment.unclassified_reasons和真实执行链，不能无条件改绿。

## Latest picker and optional-date deployment

- 四实例源码均6291e12b945f；内网镜像0.1.0-20261101-29299a8b，目录仍/opt/data-gateway/releases/data-gateway-0.1.0-20261101-a0d1ff10。
- 本机联调监督84647、本机研发84673、合成验证84897；三实例重启验证健康/config/catalog200，身份/连接文件哈希不变。合成库未重建。
- 对象/厂站/关系选择器用discover_object_catalog；首页和脚本no-store，脚本URL含内容哈希，解决刷新后仍用旧脚本问题。
- 内网真实浏览器：厂站2类型/20候选/回填1项，无错误；日期控件type=date、无必填标记、可双空；闰日边界测试通过。80项相关回归通过。
- 数据库时间可省略：已登记来源最早记录至执行时现在；不静默改近期，仍受原预算/窗口限制。JSON精确时间保留。非数据库扩展的显式契约仍保留。
- 正式实例714e7a93-2670-4e27-b729-32834a5e0dee；contract_updated_at=2026-11-01T16:24:29.956678+08:00。55工具19集（13开通），工作台healthy，MCP/达梦目录/鉴权复验通过。
- 截图runtime/releases/rd-deployment-20261101/station-picker-verified.png；详细部署机器记录同目录deployment-status.json。
- 下一步：用户普通刷新工作台；Capstone重连刷新时间参数契约。大范围被预算拒绝时按实际错误收窄，不提高预算或隐藏截断。

## Remote workbench verification correction

- 用户截图揭示之前只做容器内验收，未覆盖远程浏览器目录请求；此前完成结论不完整。
- b0526c0c已上线。task_ui只读catalog允许远程页面读取；导入/开关等修改仍要求受信管理入口，默认403。
- SSH转发至服务器实际映射端口的浏览器验收：标题内网联调、55工具、13开通工具集、卡片/分页正常，目录错误消失。截图runtime/releases/rd-deployment-20261101/workbench-verified.png。
- 远程目录HTTP200/19集，修改403；13项针对性回归通过。另1项旧最小配置MCP发现测试失败（缺get_operation_statistics），未宣称全量通过。
- 当前版本0.1.0-20261101-b0526c0c；部署目录仍为/opt/data-gateway/releases/data-gateway-0.1.0-20261101-a0d1ff10，.env.before-ui-fix保留。
- 下一步：用户刷新页面；完整注册管理远程操作尚未开通，不能把目录可读称为远程管理已授权。

## Latest intranet deployment

- 内网联调192.168.72.63:18001/18787已切换0.1.0-20261101-a0d1ff10。工作台环境明确返回内网联调，双容器healthy，首页200。
- 正式UUID 714e7a93-2670-4e27-b729-32834a5e0dee；此前旧版无持久instance-id.json，新版首次建立身份。契约时间2026-11-01T15:25:29.231327+08:00。
- 55工具/19集；达梦目录读取、参数拒绝、管理令牌200/MCP令牌管理401均通过。59项本地发布相关测试通过，依赖及两模型引擎导入通过。
- 远端现有.env认证和私有达梦配置保留；新增独立管理令牌，不回传凭据。本机三个服务未改动。
- 旧版/opt/data-gateway/releases/build-id-20261028及状态备份/opt/data-gateway/backups/20261101/state-before-promotion.tar.gz保留。候选实例完成后关闭。
- 本机直接HTTP访问服务器端口连接失败；SSH及服务器侧工作台/MCP验收通过。客户端网络可达性未宣称通过。
- 下一步：用户刷新内网工作台并由Capstone重连核对契约；远程管理仍遵守受信入口限制，不擅自放开。

## Current local services

- 三实例均加载当前工作区代码，环境显式设置；管理令牌独立持久化，不改MCP连接令牌或UUID。
- 本机联调18001/18787，监督36038，目录20工具集；本机研发18003/18789，监督36070，目录21工具集；合成验证18005/18791，监督36142，目录20工具集。目录数量差异保留各实例注册配置，不表示版本不一致。
- 三实例健康/config/catalog均200；身份文件和连接文件哈希未变。合成库未重建。14项身份/启动器/管理测试通过。
- 本地研发/联调改称本机研发/联调；远程联调改称内网联调；英文标识保持兼容。
- 下一步：浏览器刷新三个工作台，检查工具集卡片；内网服务未部署。
- 扩展confidential_offline测试仍有2项目录缺失错误，未宣称全量通过。

## Latest cache optimization checkpoint

- 本机联调18001/18787已更新，监督进程94040，健康200/200。连接和实例身份文件哈希未变。
- 缓存64分片锁改为完整身份锁，弱引用回收；同身份保持串行，避免无关身份分片碰撞。
- 新增cache.lock.wait/decode/encode/merge/write/evict与statistics.normalize/aggregate阶段；lookup记录不透明key，evict标记capacity。
- 56项相关测试通过，包括重叠补取、并发复用及新增计时与锁回收。
- 历史浙江扩大窗口miss未能定因：短窗口曾stored/hit，扩大窗口lookup均无条目；容量默认16MiB，旧日志无淘汰证据。不得声称已修复该历史miss。
- 未重放业务、未清缓存、未调并发或容量。其它实例未重载。契约时间仍为2026-11-01T10:43:16.267212+08:00，本轮没有修改发布说明或Schema。
- 下一步：Capstone缩小必要对象/窗口并复用观察；如有新慢请求，用新增阶段诊断定位，不先提高并发。

## TL;DR

- 结构化查询拒绝未知嵌套属性，返回路径/拒绝值/合法来源及全部未知属性；基表和join复用物理表诊断；聚合投影冲突返回规则。
- 本机联调18001/18787已更新，监督进程53114。健康200/200，连接文件与实例身份文件哈希未变。
- contract_updated_at：2026-11-01T10:43:16.267212+08:00。MCP新会话验证/order_by拒绝路径为/request/order_by，executed=false。
- 56项相关回归通过；追加声明表基表/join恢复测试后，探索测试11项通过。扩展test_gateway_contracts有3项失败，涉及目录/恢复建议；未处理，不宣称全量通过。
- 下一步：Capstone重连并检查上述时间戳；按准确字段诊断修正调用，declared-only无新依据不再试探。
- 未重放业务、未提高并发或预算；18003、18005、电科院未重载。序列性能尚未完成逐请求协查。

## Where things stand

- 路线 managed。活动包 P07，状态 active。清单是 `docs/WORKLIST.md`。P07 未关闭。
- 分支 `main`，最近提交 `95b4478`（2026-10-25）。工作区有 82 个已修改文件、251 个未跟踪文件。本会话没有提交。
- 本机联调 18001：实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`。监督进程 9422，网关 PID 9423，工作台 18787 PID 9433。时间戳 `2026-11-01T10:43:16.267212+08:00`。上一时间戳是 `2026-10-31T16:43:18.790290+08:00`。57 个工具。
- 本机研发 18003：实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。网关 PID 58198，工作台 18789 PID 58208。时间戳仍是 `2026-10-31T13:19:59.760448+08:00`。
- 常用合成 18005：实例 `a81a7876-4cf4-4021-b159-2b1177a73901`。监督进程 17523，网关 PID 17524，工作台 18791 PID 17525。时间戳仍是 `2026-10-31T16:57:28.181734+08:00`。
- 电科院 8000 PID 47720、8787 PID 29956 仍在。远端包 `runtime/releases/rd-deployment-20261029/` 未传输。
- 以上 PID 与六个健康检查在 2026-11-01 10:08 复核通过。18003、18005、电科院仍是重载前的进程。

## What this session delivered

- 未声明的顶层参数在处理函数前返回既有工具错误。`orderBy` 的唯一接近名称是 `order_by`。多个接近名称会列出，并说明没有唯一改法。`additionalProperties: true` 和嵌套 `filters` 仍放行。
- `query_database_series` 与批量统计在子结果为 error 或 unavailable 时，外层 gaps 复制子缺口的 reason、message、scope，并带 `query_index`。partial 仍是 `query_partial`。
- 发布运行规则增加 `unknown_arguments` 和 `ambiguous_source`。`query_source_records` 与 `query_database_series` 的说明和 JSON 副本一致。18001 重载后时间戳已更新。
- 改动位置：已跟踪的 `src/data_gateway/contracts.py`、`src/data_gateway/database/access.py`；未跟踪树中的 `toolset_runtime.py`、`registered_contracts.py`、`default_toolsets/`、`assets/toolsets/defaults/`、`tests/test_argument_rejection.py`、`tests/test_provider_series.py`。这些文件还含更早的未提交改动。
- 2026-10-31，`tests.test_argument_rejection` 与 `tests.test_provider_series` 共 17 项通过。同轮的 `tests.test_database_series`、`tests.test_registered_catalog`、`tests.test_statistics_queries` 通过。2026-11-01 未重跑测试。
- 重载后的新会话对 `query_source_records` 的 `orderBy` 返回工具错误：`path=/orderBy`，本调用未执行，唯一接近的参数名是 `order_by`。探测表名未进入处理函数。
- 只读测量：对象 `0101430000`、测点 `11032001`、窗口 `2025-06-15` 至 `2025-08-16` 同时命中 `0021430000` 和 `0021990100`，各 696 行。二者是 2025 年表中并存的来源编号。字典没有这两个编号的名称。请求 `28e25923…` 的月缓存未命中，失败结果未写入。
- 请求 `244a32a5…` 只按 `MEAS_TYPE` 过滤并做 `COUNT DISTINCT`。`limit=5` 不限制聚合前扫描。计划是覆盖索引全表扫描加临时 B 树。读操作在 sqlite 驱动的 20 秒预算处中断。该聚合未执行。
- 未重放 `28e25923…`、冻结任务 `work_a94339a8ac07f50f7a6f` 或新疆消纳率查询。外层 gap 上提有合成测试，未在这条双来源业务窗口上复验。

## Next steps (immediate, action-level)

1. Capstone 重连 `http://127.0.0.1:18001/mcp`。调用 `check_gateway_contract`。只比较 `2026-11-01T10:43:16.267212+08:00`。下面的短回复由用户自行粘贴。助手不代发。
2. 用户要求之前，不重载 18003、18005 或电科院，不提交、不回滚、不关闭 P07、不传输远端包、不收割 `docs/status/`。

## Don't go down these paths again (ruled out)

- 未知顶层参数在执行前拒绝。网关不丢弃后继续，也不改写后执行。错误名保持既有工具错误前缀 `Arguments do not match registered input contract`。
- 多个数据源且未给 `source_id` 时返回 `ambiguous_data_source`。网关不代选来源，不加别名，不加语义注册。
- sqlite 驱动保持 20 秒预算。调用方收窄条件，或改用已发布的序列/统计工具。
- 契约变化只看 `contract_updated_at`。两处 `contract_revision` 哈希范围不同。
- `order_by` 只接受原字段名升序。前导 `-` 被拒绝。仅声明项仍不可读，下一步是 `describe_data_table`。
- 提供方名称、业务工具名和北京路由留在网关自描述中。视图载荷 `ready` 保持终态。
- 合成验证在 `connection.json` 和 fixture 已存在时走 `supervise_existing`。`scripts/serve_offline.py` 的 `run()` 会重建夹具。
- 最小配置只发布 8 个工具时，目录测试里缺 `execute_data_query` 等名称。该失败早于这次参数改动。
- `docs/status/INDEX.md` 已超过收割行数阈值。本次交接不收割。

## Ready-to-paste commands / configs

- 本机联调：`http://127.0.0.1:18001/mcp`，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`。
- 本机研发：`http://127.0.0.1:18003/mcp`，实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`。
- 常用合成：`http://127.0.0.1:18005/mcp`，实例 `a81a7876-4cf4-4021-b159-2b1177a73901`。

未发送的 Capstone 短回复：

入口 `http://127.0.0.1:18001/mcp`，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`。

当前实例已重载。`contract_updated_at` 为 `2026-11-01T10:43:16.267212+08:00`。请调用 `check_gateway_contract`，只比较这个时间戳。

`28e25923…`：对象 `0101430000`、测点 `11032001`、窗口 `2025-06-15T00:00:00+08:00` 至 `2025-08-16T00:00:00+08:00` 同时命中 `0021430000` 和 `0021990100`，各 696 行。二者是同一张 2025 年表里并存的来源编号。字典没有这两个编号的名称，网关不代选。请先 `list_object_metrics`（`object_ref` 原样复制，`measurement_id` 为 `11032001`），再 `discover_metric_sources`（复制返回的 `metric_ref`，使用同一窗口），然后把选定的 `source_id` 传入 `query_database_series` 或 `query_object_series`。这次缓存查找未命中，失败结果没有写入。月缓存键含请求中的 `source_id`、映射（含时区）、对象、测点、库身份和数据文件身份；不含分辨率和统计量。`cache_hits` 只计复用的原始采样月份。重载后，外层 gap 直接使用 `ambiguous_data_source` 及其已有恢复说明。

`244a32a5…`：语句只按 `MEAS_TYPE` 过滤并做 `COUNT DISTINCT`，`limit=5` 不限制聚合前的扫描。计划是覆盖索引全表扫描加临时 B 树。读操作在 sqlite 驱动的 20 秒预算处中断。请用已发现的对象编号和时间范围收窄，或改用已发布的序列/统计工具。不要原样重试，网关不提高预算。

`orderBy` 与 `order_by` 只有一个编辑距离为 1 的候选。现在会在执行前拒绝，返回既有工具错误：`path=/orderBy`，并说明本调用未执行，唯一接近的参数名是 `order_by`。合法参数名来自 `describe_gateway_contract` 的 `input_schema.properties`。网关不改写后执行。18:48 的结论不变。冻结任务和新疆查询均未重放。
