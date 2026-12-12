# 业务数据网关 · 独立 MCP 区域查证

本机 Capstone HTTP 适配器以固定脚本经主网关分别调用电科院目录和结构化查询 MCP。两者使用同一份只读 SQLite 业务副本。独立 SQL 递归遍历用于核对算法，不能作为第二个业务来源，也没有验证跨服务共享事务、历史归属、运行状态或量测覆盖。未调用模型或内网。

## 华北电网目录与分组

[脱敏回执](agent-benchmark-20261213/capstone-service-regions.json)记录 24 次调用和 144 条成对事件。目录 5 页共 482 个成员，含 1 个根节点。每页核对来源、根节点、范围引用、成员总数、续页位置和对象标识。过期引用单独验证，返回 `region_scope_changed`，未沿用该次请求的成员。

| 相对根节点的层级 | 下级成员数 | 有下级的父节点数 | 结构化查询自连接次数 |
| --- | ---: | ---: | ---: |
| 第一层 | 7 | 1 | 0 |
| 第二层 | 75 | 7 | 1 |
| 第三层 | 399 | 38 | 2 |

目录和 SQLite 递归结果逐项核对全部成员。查询服务按层核对 481 个下级成员的标识、名称和父级。每层另按父级聚合，46 个分组的记录数与去重标识数均与预期一致。故意只取第二层的两组时，结果报告截断。脚本丢弃该批结果，使用新上限重新预检并查证全部七组。没有按名称去重，也没有用部分结果外推总数。

## 目录扫描

修复前，一次区域请求在目录服务耗时 32.1 秒，超过网关 30 秒限制。本机目录服务的 SQLite 层级读取已改为每次请求一次只读扫描，按主键排序并分批取行。保持源版本复核和目录总量限制，额外读取一行用于识别超限。达梦路径未改。续页时重新读取当前层级，并用首页引用检查变更。

修复后五页的目录服务端单次耗时为 0.36 至 6.48 秒。仅描述本次运行，主机负载和冷启动状态不同，未做吞吐或长期性能验收。

单对象流程复验的脱敏结果与[前一日回执](agent-benchmark-20261212/capstone-services.json)一致，10 次调用对应 60 条事件，包含两次预期业务拒绝。

## 北京电网机组归属

[设备查证回执](agent-benchmark-20261213/capstone-service-equipment.json)保留计数，不导出设备标识。Capstone 固定脚本先调用网关区域与清单工具 14 次，核对续页引用和独立 SQL 结果，再调用两个原生 MCP 共 13 次，对应 78 条诊断事件。两段分别计数。

北京电网及其下级共 17 个电网节点。158 台机组分别按 100、58 个标识查询，两次 SQLite 预检均显示使用索引且无全表扫描。每台机组分别左连接电厂和变电站，逐项核对标识、厂站类型、厂站标识和电网标识。全部指向电厂，共 51 座。直属机组 91 台，下级机组 67 台。另各抽一台用目录服务沿机组、厂站、电网逐段核实。

这里查证的是当前清单内的设备。清单以外的数据缺失、历史归属、在运状态和量测覆盖仍未验证。厂站缺失、跨类型重号、重复行、区域外归属和执行计划证据缺失用合成反例验证。未在达梦复验。

## 机组指标身份与映射

[定义查证回执](agent-benchmark-20261213/capstone-generator-metrics.json)对应本机版本 `20261213-generator-identity`。副本中标注机组表的 433 条定义里，422 条的对象编码对应电网。此前网关和独立目录 MCP 只按表名查找，两端合成回归均复现了首条返回其他对象指标。修复后先核对有效对象字典，再将对象编码和表名同时用于分页前过滤。冲突行保持原样，不自动改归到其他对象。

Capstone 固定脚本先用 14 次调用重新核对 158 台机组清单。从直属和下级各抽一台，对照只读 SQL、网关数据库提供方和独立目录。两台各得到同样的 11 条定义，名称、单位、作废标记和编码相符。两端按冲突编码精确查询都返回空集合。另有 4 次数据库提供方指标调用，独立 MCP 的 6 次调用对应 36 条诊断事件，含两次服务说明查询。

11 条定义均未作废，其中 5 条缺少确认单位。当前实例未配置机组时序映射，未执行机组时窗查询，不能报告零样本、零出力或覆盖率。没有借用电厂时序，也没有访问内网。未逐台核验全部 158 台机组的指标响应。

## 北京电网主变、绕组归属与年度可用性

[脱敏回执](agent-benchmark-20261213/capstone-windings.json)使用本机只读 SQLite 副本。沿目录复验北京电网本级及下级共 17 个电网。直接 SQL 核对厂站跨类型重号，同时保留绕组和主变任一侧进入区域的记录。共 2,743 台主变、6,111 条绕组，10 台主变未匹配到绕组。按绕组直接登记的厂站类型，455 条指向电厂，5,656 条指向变电站。

其中 4 条绕组的厂站与主变厂站不同。沿绕组直接厂站指向北京电网本级，沿主变厂站则指向下级电网。通过结构化查询 MCP 预检并按索引读取这 4 条和两条厂站一致的样本。独立目录 MCP 核对全部 6 条路径中的设备、厂站和电网引用。两个服务与本地 SQL 一致，不能据此判定哪条路径代表实际运行归属。未核验电气拓扑、历史归属和设备状态。

主变样本的 17 项定义均无可查询选项。绕组样本的 3 项定义均有单位、60 秒映射及 2024、2025 两个可读分区。对每个年表按 6,111 个绕组编号逐一做本地索引存在性检查，不限定指标或来源，两年均未找到匹配行。空值行也算有记录。此结论只适用于已核对的副本与清单。

为区分无匹配行与查询路径失效，每年另取一条已核实两条路径一致且归属在范围外的绕组指标作对照。结构化查询按来源分组，主网关查询年度可用性，分别与 SQL 核对。区域内样本两年均为 `no_matching_records`，范围外对照分别有 8,782 和 3,624 条小时记录。两年核对的是同一绕组、指标和来源。以下统计只描述该范围外对照。

| 年份 | 全年小时 | 首条记录前缺小时 | 首末之间缺小时 | 末条记录后缺小时 | 已存非空分钟 | 已存空值分钟 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 2024 | 8,784 | 0 | 2 | 0 | 526,920 | 0 |
| 2025 | 8,760 | 0 | 0 | 5,136 | 217,440 | 0 |

结构化查询分两批逐列核对 60 个分钟字段的非空计数。本地 SQL 另查每条记录的位置。2024 年有两个独立的一小时缺口，2025 年末条记录之后有 308,160 个分钟位置无记录。副本未说明缺失原因，不能据此认定设备停运。

对两个内部缺口和一个年内尾部边界分别做来源发现、原始分钟读取和按小时统计。三个时窗共核对 300 个已存分钟、180 个无记录分钟位置及 8 个小时桶，未补点。两项独立服务共 40 次调用对应 240 条诊断事件，另计 14 次清单调用、17 次主网关量测调用和 6 次主网关对象详情调用。复验未调用模型。

### 主网关绕组详情的厂站核对

[隔离测试](../../tests/test_winding_station_check.py)以同名、不同类型和编号的厂站验证冲突。核对前，两个直接关系都唯一可解就可能返回成功。核对后，两个完整厂站引用不一致时保留原始关系并返回 `partial`。缺列、未提供编号、目标缺失、跨类型重号或目标表不可用时标记 `unverified`。在两次读取之间用另一个连接写入临时 SQLite WAL 时拒绝整份详情。该变化检测受驱动可观察标识限制，未验证达梦行级变动。

本机发行版 `20261213-station-check` 经 Capstone 适配器逐条复验 6 条路径。4 条差异均返回 `partial` 和 `winding_station_conflict`，两条一致样本均返回 `ok` 和 `consistent`。核对绕组与主变两侧的完整引用及来源字段，均未自动选择归属。独立目录服务继续返回原始直接关系。[契约复核](agent-benchmark-20261213/metric-quality-contracts.json)涵盖对象详情和 8 个量测工具。

## 电厂分钟量测与分区

[电厂查证回执](agent-benchmark-20261213/capstone-plant-coverage.json)基于本机 SQLite 副本。先复验机组清单，再沿厂站关系确定 51 座电厂。独立查询 MCP 在 2024 和 2025 两个年表上分别按电厂和指标分组，逐组核对 SQL 的记录数和来源数。两年均只有同一座电厂有记录，指标为电厂发电有功功率，单位 MW。其余 50 座在这两个副本年表中无记录，不推断现场情况或在运状态。

按北京时间分别从 2025 年 4 月 16 日 09 时、5 月 2 日 02 时和 6 月 1 日零时起取五分钟。两个来源在前两个时窗轮流出现 5 个空值，另一来源各有 5 个有效点。第三个时窗各有 5 个有效点。按来源逐点核对共 20 个有效值和时间戳，未跨来源填充。另抽一座无行电厂核对完整扫描的空窗。

缺少 2026 年表的反例触发 `missing_annual_partition`，来源发现与日报均为 `partial`。此前分区缺失时 `scan_complete` 和 `all_windows_queried` 均可误报为真。新版本隔离旧日报缓存，历史索引在读取时标注修正，保留原始记录。独立 MCP 的 18 次调用核对 108 条事件，另计 14 次清单相关调用及 147 次电厂网关调用。

本机版本 `20261213-series-gaps` 在两个全空来源窗口、一个无行电厂窗口和一个缺分区窗口分别调用原始序列与统计。四组均返回 `unavailable`，原因依次为两次 `no_valid_samples`、一次 `no_records` 和一次 `missing_annual_partition`。全空窗各收到 5 个点，无行及缺表窗收到 0 个点，均未产生统计数值。合成回归另验证缓存命中、刷新以及跨年缺表时保留上一年有效零值。

## 多来源对齐与日报缓存

本机版本 `20261213-alignment-null-bins` 保留全空来源的观测位置。修复前，原始序列在没有有效值时不返回数据，对齐过程把这些时间位置都计为缺点。合成反例中，前 3 分钟无记录、后 3 分钟有行但全为空值。修复后分别报告 3 个缺点和 3 个无效点，外部原始查询仍保持 `unavailable` 和空数据。

电厂两个来源对齐到 60 秒桶。三个五分钟时窗共同完整的桶数依次为 0、0 和 5。另将有效电厂与无行电厂对齐，以及检查缺年表时窗，共同完整桶数均为 0。五个日报时窗分别刷新和复用，5 次缓存命中的子结果、缺口和来源证据均与刷新结果一致。另复验[电网双指标对齐](agent-benchmark-20261212/capstone-alignment.json)，脱敏回执与上一版逐字节相同。

## 日报持久索引

本机版本 `20261213-coverage-index` 经 Capstone 按指标读取电厂索引。第一座电厂的四个时窗分两页返回，另一座核对一个无行时窗。五条历史观察和对应日报子结果逐项一致，包括原查询时间、来源、缺表和空值信息。索引未声称实时复验或全库覆盖。

刷新第一座电厂已有时窗后，旧引用续页返回 `coverage_index_changed`。从首页重读后，刷新记录的请求标识已更新，其余观察保持一致。另一座电厂的引用仍可用。切换指标后复用原引用被拒绝，直接使用过期指标返回 `metric_revision_changed`。

合成测试另在 SQLite WAL 模式下于读取索引引用与读取页面之间插入记录。该次查询仍返回同一读事务的内容，下次续页拒绝旧引用。未传 `expected_index_ref` 的旧客户端仍可能受偏移量移动影响。

## 年度可用性与实际空档

本机版本 `20261213-annual-availability` 对同一座电厂的两个来源分别核对首末记录、小时桶数和时间戳。下表为每个来源的结果。两个来源的缺口位置相同，不能把它们相加当作不同的空档。

| 年表 | 实际记录 | 首末记录间的小时位置 | 缺失小时位置 | 连续空档段数 |
| --- | ---: | ---: | ---: | ---: |
| 2024 | 8,623 | 8,761 | 138 | 5 |
| 2025 | 4,252 | 4,321 | 69 | 3 |

年度查询给出缺失位置的下限。独立 SQL 读取全部相关记录的时间戳，检查整点对齐和唯一性，再按相邻时间戳计算空档。两个来源在此副本上均达到该下限。Capstone 对全部 8 段空档调用来源发现，均完整扫描且没有样本。另按单一来源复查年度结果，核对缺失 2026 分区返回部分完成，另一座无行电厂在两个可读年份均无匹配记录。

本次只统计首末记录之间的小时位置，未把首条之前或末条之后计入缺口。存在小时记录不证明桶内分钟值有效。合成测试覆盖重复行、缺少时间戳、端点未对齐、分区未连接和全空记录。

### 已有小时记录中的分钟空值

[电厂查证回执](agent-benchmark-20261213/capstone-plant-coverage.json)对上述同一座电厂按年和来源分别统计。A、B 为两个来源按固定顺序脱敏后的标记。下表只统计已存在的小时记录，缺记录的小时另见上表。

| 年表 | 来源 | 非空分钟 | 空值分钟 | 全空小时 | 部分空值小时 | 60 个值均非空的小时 |
|---|---|---:|---:|---:|---:|---:|
| 2024 | A | 517,309 | 71 | 0 | 5 | 8,618 |
| 2024 | B | 517,315 | 65 | 1 | 1 | 8,621 |
| 2025 | A | 255,043 | 77 | 0 | 5 | 4,247 |
| 2025 | B | 255,115 | 5 | 0 | 1 | 4,251 |

独立 SQL 逐行核对整点、唯一性和 60 个分钟字段。结构化查询 MCP 按来源分组，每年两批，每批核对总记录数和 30 列非空数。四批查询均使用索引，逐列计数与直接复算一致。全空和部分空值小时按逐行结果统计。2024 年来源 B 存在一条整小时全空的记录，不能将其计为整小时无记录。零值计入非空，未验证数值质量或机组出力，未跨来源补值。2026 年表在副本目录中缺失。

### 含空值整点时窗的逐分钟核验

本地发行版 `20261213-minute-coverage` 在同一电厂的两个年表中用直接 SQL 找出任一来源含空值的所有小时。经 Capstone 逐一查询受影响来源的原始序列和绕过缓存的统计结果，再对齐两个来源的全部分钟桶。共新增 39 次网关调用。

| 年表 | 含空值的小时 | 对齐分钟数 | 双来源共同有效分钟 | 至少一方无效的分钟 |
|---|---:|---:|---:|---:|
| 2024 | 7 | 420 | 284 | 136 |
| 2025 | 6 | 360 | 278 | 82 |

12 个部分空值小时均返回 `partial`。逐点核对来源、时间、原始值、空值位置和有效标记，并独立复算计数、均值、最小值、最大值及极值首次出现时间。另一个小时的受影响来源收到 60 个无效点，未观测位置为零，原始查询和统计均返回 `no_valid_samples` 且无数值结果。双来源对齐逐分钟核对有效位置的交集，未插值或跨来源补值。上述 780 分钟只覆盖含空值的小时，不代表年度覆盖率。

数据库原始序列与统计子结果新增 `invalid_points` 和 `unobserved_points`，保留原有 `missing_points` 的有效点缺额口径。合成回归覆盖空值与缺记录共存、缓存复用、偏离网格以及两来源在不同分钟缺值。

## 隔离环境中的原生授权切换

[脱敏回执](agent-benchmark-20261213/capstone-native-grants.json)使用两个临时回环 HTTP 服务、单行合成 SQLite 表和同一份临时客户端凭据。复用实际 Capstone 适配器和独立查询 MCP 实现。测试没有修改联调实例的授权、提供方或工具集状态。

1. 只授权查询提供方，启用结构化查询工具集。主网关预检和执行成功，原生代理 GET 与 POST 均被拒绝。
2. 同一凭据改为只允许原生服务。Capstone 识别旧目录失效。重新发现后主网关不再发布该提供方工具。另用标准 MCP 客户端带旧版本绑定和不带绑定分别提交原查询，前者返回授权视图变化，后者拒绝调用。两个请求都没有到达上游。
3. 原生代理在单独获准期间执行一次合成查询。保持会话打开，移除原生服务授权后，新 GET 和 POST 均返回 403，上游请求计数不变。恢复主网关提供方授权，重新发现和预检后执行成功。
4. 主网关执行工具共收到四次请求，核对 16 条诊断事件。两次拒绝各有开始和终态，没有工具执行或上游调用事件。两次成功各有完整的三层事件。诊断文件未包含测试凭据、查询引用或合成表名。原生代理成功执行的一次单独计数。

本次只验证授权切换后的新请求，未测试撤销已经派发的查询。未使用模型或远端服务。

## 工作台下线与恢复

[隔离回执](agent-benchmark-20261213/capstone-provider-publication.json)固定提供方和原生服务两项授权，通过工作台使用的管理接口切换查询提供方。下线期间，所有工具集的开通选择保持不变，管理接口与 Capstone 重新发现结果均不再列出该提供方的已发布工具。Capstone 拒绝旧目录。标准 MCP 客户端重放旧绑定收到 `publication_changed` 和 `executed=false`，不带绑定时诊断为 `tool_not_available`。两次均无上游 HTTP 请求。

独立授权的原生代理在这期间成功查询一次。重新上线后，开通选择和已发布工具集合与下线前相同，重新发现、预检和查询成功。只检查切换完成后的新请求。首页和接入服务管理页的取消、确认、恢复及失败反馈通过独立的浏览器模拟测试。

### 下线或撤权时已有查询正在执行

使用相同的临时环境分别执行[工作台下线](agent-benchmark-20261213/capstone-publication-inflight.json)和[移除提供方授权](agent-benchmark-20261213/capstone-grants-inflight.json)。首笔查询已进入独立查询 MCP 的工作线程，在调用 SQLite 读取前等待。切换完成后，通过主网关分别提交带旧版本绑定和不带绑定的两个请求。两次拒绝均未到达上游。随后放行首笔查询，客户端收到预期行，读取只执行一次。独立授权的原生代理和恢复后的主网关各再执行一次。

每组核对 4 次主网关执行请求的 16 条诊断事件。两次拒绝的开始与结束均落在首笔上游调用的开始与结束之间。反例包括切换前已执行完成、仅一次拒绝与首笔重叠、首笔尚未派发。浏览器另测首页工具集面板、已接入数据服务列表和接入服务管理页，三处下线都提示已派发请求可能完成，取消均未发送变更。排队请求另见下节，未向真实联调实例提交下线操作。

本机发行版 `20261213-publication-inflight` 部署后，在浏览器为管理接口设置仅允许读取目录的拦截规则。两个提供方各在三个入口打开确认框并取消，六次提示均包含正确提供方、已派发请求及独立代理的说明，变更请求数为零。目录和查询 MCP 仍分别发布 11、5 个工具。

### 上游会话中有排队请求时下线或撤权

首笔查询进入上游后暂停，标准 MCP 客户端在同一网关上发起另一笔查询。确认同一会话内有一笔已派发、一笔仍在缓冲区后，触发[工作台下线](agent-benchmark-20261213/capstone-publication-queued.json)或[移除调用者授权](agent-benchmark-20261213/capstone-grants-queued.json)。修复前两组排队请求都继续执行。修复后，每组核对 5 笔主网关执行请求及 20 条诊断事件。

| 请求 | 观察结果 |
|---|---|
| 首笔已派发 | 成功完成一次 |
| 切换前已排队 | 出队时拒绝，下线返回 `publication_changed`，撤权返回 `authorization_view_changed`。均为 `executed=false`，有工具执行诊断，没有上游调用或额外 HTTP 流量 |
| 切换后两笔新请求 | 带旧版本及无版本两条路径均在进入工具前被拒绝 |
| 恢复后重新发现、预检并执行 | 成功一次 |

独立授权的原生代理另执行一次。上游目录缓存关闭与设置为 120 秒时，两组脱敏回执分别相同。[会话测试](../../tests/test_mcp_dispatch_access.py)还覆盖在目录读取过程中变更、重新连接前失效及同一会话不同请求间的校验隔离。校验以派发前观察到的状态为准，无法追溯在两次检查之间撤销后又原样恢复的授权。

### 不同调查主体共用同一上游会话

[合成回执](agent-benchmark-20261213/capstone-shared-session.json)使用两个独立凭据和不同的 `investigation_subject`。两者使用同一工作空间名、调查名、绑定幂等键及客户端调用编号。Capstone 适配器完成工具发现与查询预检，测试驱动通过 MCP HTTP 请求附加调查元数据，再通过调查接口查回。脱敏证据导出仅在临时服务进程中获准。未使用模型、实际业务数据或线上授权。

首笔查询占用上游会话后，让两方各排队一笔不同的查询。确认同一会话缓冲区已有两笔请求后，仅移除甲的查询提供方权限。分别让甲排在第一和第二位，均只有乙的排队请求成功。恢复甲的授权后，两方各自查回对应的结果与阶段。甲的回执记录授权变更，日志只有主请求和工具执行阶段，脱敏证据标记为 `access_denied`。乙的日志另含上游阶段，无已确认异常。

每轮共核验 19 次不可见请求。甲在撤权期间查自身回执、日志和证据共 3 次。恢复后两方互换绑定、互换请求编号各 6 次，另互换回执和日志分页游标共 4 次。全部返回 404。各自正常翻页的结果与原请求一致。重复原编号均未再次读取，两方沿用原编号改查另一笔请求时均收到 `call_conflict`，没有附带回执。甲重新预检并使用新编号后成功。每轮合成库共读取 3 次。关闭上游目录缓存和配置 120 秒缓存的脱敏回执相同。

### 原生查询排队、丢响应与终态查回

[合成回执](agent-benchmark-20261213/capstone-receipt-loss.json)使用独立查询 MCP、主网关和临时 SQLite。Capstone 适配器发现并预检，测试驱动携带调查绑定发起 HTTP 请求。测试在收到完整结果后注入读取异常，模拟两处丢响应。未断开真实联调连接。

1. 首笔请求占用会话时，第二笔已登记且仍在排队。此时按编号查回为 `unknown`，没有错误码。重复提交只返回原登记记录。放行后客户端丢弃成功响应，再查原编号得到同一请求的 `observed/ok`，无业务正文。
2. 上游 SDK 收到成功结果后，在交给网关前丢弃结果。修复前回执没有原因码，与排队状态无法区分。修复后回执保留 `unknown` 和 `mcp_execution_unknown`，脱敏证据仍为未知。上游实际只读取一次。
3. 下一笔请求在发现阶段连续失败两次，含一次重连。回执为 `observed/failed` 和 `mcp_connect_failed`，未取数。服务恢复后新编号执行成功。逐笔查回与列表相符，关闭绑定仍可查旧回执，新调用被拒绝。

目录缓存关闭与配置 120 秒的结果一致。每轮实际读取四次，重复提交未增加读取。[台账测试](../../tests/test_investigation_transport.py)另覆盖派发前会话退出、终态写入失败和重新打开台账，确认写入失败时保留未知且原登记仍阻止重放。

## 查询引用失效和复算

[隔离回执](agent-benchmark-20261213/capstone-query-evidence.json)通过真实 Capstone HTTP 适配器和独立结构化查询 MCP，核对包含零、非零和空值的三行合成数据。更新前后分别用相同请求和本轮查询引用读取两遍明细，逐项比对已知样本。用 Python 对明细复算行数、非空数与合计，与原生聚合逐项核对。

保持 SQLite 写连接开启，只提交 WAL 更新，确认主文件大小与修改时间未变。旧明细和聚合引用均在执行数据查询前失效，重新预检获得两个新引用。服务单测另覆盖预检中变化、读取期间变化及元数据与数据分文件存储。这里验证的是可观察到的来源变化与同源复算，未验证跨请求事务快照、历史结果存储或外部业务真实性。

### 中断后的显式补查

同一隔离回执还包含两次汇总中断。通过模拟服务锁获取失败触发真实错误处理，核验 `service_busy` 与 `executed=false`，并确认每次只尝试一次。明细保存在本轮驱动内存中。第一次来源不变，重新预检并仅补取汇总。第二次交换两行的数值，保持行数、非空数与合计不变。新预检的 `source_revision` 与旧明细不同，驱动在补查执行前停止，重新取得整组明细和汇总。共完成三轮明细重放和四次独立复算。未验证跨进程恢复或模型自主重试。

### 独立目录与查询服务之间的版本变化

[隔离回执](agent-benchmark-20261213/capstone-cross-service-revision.json)使用同一网关中的两个独立 HTTP MCP 实例和真实 Capstone 适配器。目录查到目标对象后，查询端预检并执行成功。随后只更新另一个对象的 WAL，主文件修改时间与目标对象全部字段保持不变。驱动在查询预检时识别到版本变化，未发起跨版本执行。重新发现对象后再次预检并执行成功。

本地验证驱动按任务核对两个服务所有依赖 SQLite 文件的成功响应。服务说明和静态区域定义不参与，其他网关工具仍使用各自的引用。未验证跨主机副本、达梦或共享事务。

### 独立复算和最后一次读取后的变化

本地驱动在直接读取元数据和业务数据前，对两个文件分别打开只读连接，并独立计算与原生服务兼容的 `sqlite-v1` 摘要。首次原生响应即须与该摘要一致。区域分页、设备分批和指标核对沿用同一组连接，在网关调用前后和返回回执前复查。连接不保持长读事务。每条连接上的 `PRAGMA data_version` 只和自身初值比较，发现其他连接提交后停止核验。文件被替换或非空 WAL 变化时，也会因摘要不符停止。

[隔离回执](agent-benchmark-20261213/capstone-cross-service-revision.json)还核对了直接 SQL 查询、目录查回和原生查询的一致性。最后一轮在查询返回后、回执生成前提交更新，驱动未生成成功回执。单测分别对两个临时库覆盖修改时间恢复原值、末页后 WAL 提交、文件替换与文件缺失。文件未变不能证明不同服务共享事务，独立复算仍取自同一业务副本。

## 原生服务重启与连接恢复

本地首次超时请求始于 00:59:12，查询服务于 00:59:17 恢复监听。该请求在 30 秒后超时，只有主请求和工具执行事件。历史日志没有记录当时的会话任务状态。

隔离测试在本机临时端口运行真实 HTTP MCP，先预热会话再停止监听。修复前，后台任务已取消，调用方仍等到外层截止时间。修复后，关闭目录缓存时发现阶段中断，诊断为 `mcp_session_lost_before_dispatch`。开启缓存跳过发现时，进入原生调用后中断，诊断为 `mcp_execution_unknown`。两种情况下都能在同一端口恢复后执行下一请求，服务只收到预热和恢复两次调用。

另测首次连接被拒绝、模拟一个已派发请求加十二个等待请求时后台任务退出。确认等待者全部收到分类结果，没有自动重放。本组没有重启本地联调提供方。

## 复验

保持两个本机独立 MCP 上线，在仓库根目录执行以下命令。单对象、区域和设备场景可分别复验。

```sh
export PYTHONPATH="$PWD/../capstone/packages/capstone-agent/src"
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants --publication
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants --inflight
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants --publication --inflight
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants --queued
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_native_grants --publication --queued
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_shared_session
DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS=120 PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_shared_session
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_receipt_loss
DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS=120 PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_receipt_loss
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src" .venv/bin/python -m scripts.check_capstone_query_evidence
PYTHONPATH="$PYTHONPATH:$PWD/services/epri-query-mcp/src:$PWD/services/epri-catalog-mcp/src" .venv/bin/python -m scripts.check_capstone_cross_service_revision
node tests/browser/data_service_overview.cjs
.venv/bin/python -m pytest -q tests/test_mcp_session_restart.py tests/test_mcp_session_cleanup.py tests/test_execution_reliability.py tests/test_publication_and_upstream_session.py
.venv/bin/python -m pytest -q tests/test_provider_access.py tests/test_progressive_discovery.py tests/test_mcp_service_integration.py tests/test_mcp_provider_registration.py tests/test_capstone_native_grants.py
.venv/bin/python -m scripts.check_capstone_alignment
.venv/bin/python -m scripts.check_capstone_services --plants
.venv/bin/python -m scripts.check_capstone_services --generator-metrics
.venv/bin/python -m scripts.check_capstone_services --equipment
.venv/bin/python -m scripts.check_capstone_services --windings
.venv/bin/python -m scripts.check_capstone_services --regions
.venv/bin/python -m scripts.check_capstone_services
.venv/bin/python -m pytest -q tests/test_capstone_plant_coverage.py tests/test_capstone_generator_metrics.py tests/test_capstone_equipment_evidence.py tests/test_capstone_region_evidence.py tests/test_capstone_service_audit.py tests/test_capstone_sqlite_evidence.py tests/test_agent_execution_audit.py
.venv/bin/python -m pytest -q tests/test_metric_availability.py tests/test_metric_alignment.py tests/test_database_series.py tests/test_coverage_report.py tests/test_coverage_index.py tests/test_object_metrics.py tests/test_series_tools.py tests/test_synthetic_suite.py
(cd services/epri-query-mcp && .venv/bin/python -m unittest discover -s tests)
(cd services/epri-catalog-mcp && .venv/bin/python -m unittest discover -s tests)
```

## 缓存命中后的样本质量

本机版本 `20261213-interval-coverage` 在 2024、2025 年各选取一个含部分空值的电厂小时和一个缺记录的小时。先读取含有效值的较大时窗，再裁剪到单个空值分钟、缺口前后各五分钟以及整个缺记录小时。每年三个子窗均命中缓存，无补取。空值分钟收到一个无效点，整小时缺记录时收到零点、未观测 60 点。跨缺口十分钟收到五点，另五点未观测。逐段核对原取样请求、获取时间、起止边界和六项计数，有有效点的窗口另用 SQLite 复算数量与均值。只验证上述窗口，不外推其他缺口。

[电网跨月回执](agent-benchmark-20261213/capstone-grid-intervals.json)记录 19 次调用。两个来源分别核对 5 月末三分钟、6 月初五分钟及 6 月内裁剪出的三分钟。每段均按实际窗口计数，未观测、无效和偏离采样网格的点数均为零。本轮跨月扩窗已全部命中。部分命中、偏网格点和零值另以合成样本在内存与 SQLite 缓存中验证。

## 单指标自然时段统计

电网两个来源分别在北京时间 2025 年 5 月 31 日 23:58 至 6 月 1 日 00:04 查询小时、日和月统计。六次查询全部命中，各返回两个桶，共 12 桶。每对桶分别覆盖前两分钟和后四分钟，均为 `partial_bucket=true`、`coverage=complete`。按 SQLite 分钟位置分别复算整窗、各桶和缓存区间的质量计数，统计值另核对有效数、均值、极值及首次出现时间。

电厂 12 个部分空值小时和 1 个全空值小时逐一绕过缓存核验。全空值小时与相邻同源小时一起查询，保留可核对的桶。另在两年各选一处整小时缺记录的窗口，分别对完整两小时及跨边界十分钟做缓存命中复核。全空值桶和无记录桶的有效数均为零，均值与极值均为空。前者收到 60 个无效点，后者未观测 60 点。以上结果只针对所查来源和时窗。

跨年合成样本同时包含零值、空值与缺记录。小时、日和月各注入六种错误，覆盖无效与未观测计数互换、窗口边界、极值时间、区间计数、整窗均值和裁剪标记，18 个反例均被拒绝。

## 工具发现中的质量说明

[量测契约回执](agent-benchmark-20261213/metric-quality-contracts.json)由 `.venv/bin/python -m scripts.check_metric_contracts` 经本地 HTTP MCP 读取。最初核验对象时序、库表时序、来源发现与对齐四项工具。升级前，四项工具的用法分段均没有提供 `usage`，摘要只来自工具描述。本机 `20261213-quality-contracts` 上，标准契约查询与渐进式读取的用法一致，分段和完整契约的 `usage.sample_quality` 一致。逐工具比对升级前后指纹，摘要和工具修订均已变化，分段中只有 `usage` 与 `complete` 变化，输入输出 Schema 保持一致。

电厂复核用同一指标映射分别调用对象时序与库表时序，原始和统计两种方式均核对五分钟全空值、无记录及缺年表。五个空值对应时序的有效点缺口 5、无效点 5、未观测 0，来源发现和对齐中未观测位置为 0。无记录和缺年表时，两条时序路径均报告未观测 5，须依照缺口原因区分。这两条路径读取同一副本，不构成独立业务源佐证。

## 日报、缓存和历史观测的逐窗判断

本机 `20261213-window-assessment` 把覆盖日报和历史索引加入契约核验，六项工具的标准与渐进式用法一致。两项覆盖工具对 `assessment` 的样本状态、来源数与缺测位置使用相同说明。历史索引在读取时按保存的子结果生成判断，不改写原始观测，也不触发重新取样。

合成测试验证了无法确认采样网格、来源覆盖字段缺失、错误指标引用与旧版缺表记录。另用两天不同的来源分别返回完整采样，确认逐窗保留来源身份，未将两个来源拼接成一条连续曲线。

[电厂复核](agent-benchmark-20261213/capstone-plant-coverage.json)在本机业务副本查询北京时间 2025 年 12 月 31 日 23:55 至 2026 年 1 月 1 日 00:05。直接查表确认前五分钟所在小时没有该电厂的目标量测记录，目录查证下一年分区缺失。日报按午夜拆分，前窗为 `no_records`，后窗为 `unverified` 且包含 `missing_annual_partition`，整份日报为 `partial`。刷新与复用结果一致。

本次共核验七个不同的指标时窗，含两个来源均完整的窗口及其中一个来源全空的窗口。七次缓存命中的判断和原始子结果均通过复核。主电厂六个时窗按每页两条读取三页，另核对一座无行电厂的一个时窗。持久索引的逐窗判断与日报一致，刷新已有窗口后旧分页引用被拒绝。

## 多指标日报的失败项重查

本机 `20261213-report-recovery` 通过 Capstone HTTP 适配器对三座电厂查询同一个五分钟时窗。第一项有两个完整来源，第二项人为置入过期修订，第三项已查明无记录。连续两次调用均只在 `incomplete_windows` 中列出序号 1，原因为 `metric_revision_changed`，建议 `rediscover_metric`。第一项和第三项复用了原来的回执，第二项未命中缓存，三项都未写入索引。两轮之后原来的全局索引引用仍然有效。

按原对象重新核对目录和指标映射后，单独刷新第二项的原时窗，得到 `no_records`，历史回执与刷新结果一致。原先两项的筛选索引引用仍有效。这里使用同一份本机 SQLite 副本，验证了引用过期时的处理流程，未模拟真实数据快照切换后的跨版本合并。

跨年混合日报的重查清单只有缺表的后五分钟，建议 `check_partition`。合成测试另覆盖预算耗尽、来源超时、样本上限、无效引用、未知读取错误及多日边界，确认扫描成功但样本不齐的窗口不会进入清单。

## 多窗日报执行期间的来源变更

[隔离测试](../../tests/test_coverage_revision_guard.py)创建两天的临时 SQLite 量测表，保留第二个写连接并关闭自动检查点。先确认提交后主文件修改时间保持不变且 WAL 非空。修复前，来源版本未变，扫描第二窗时提交、读缓存时提交和读索引页时提交均能误报成功。修复后主网关将非空 WAL 纳入来源标识，业务文件和元数据文件分别测试。空 WAL 或只读打开产生的共享内存变化不触发失效。

日报在各窗读取后核对来源版本，全部扫描结束后才写入新缓存及索引，再次核对版本后返回。扫描期间发生变更时，整批返回 `source_changed`，旧缓存或索引不增加本批观测。若提交发生在索引写入时，已验证的旧观测可能留在原版本下，当前版本不能复用。重查时旧引用失效，新引用读到第二窗的空值，第一窗仍完整。测试同时覆盖同批重复窗口复用和底层读取已报告来源变化的情况。

上述验证只针对隔离 SQLite 文件和可检测的来源标识变化。未改写联调业务副本，未验证达梦数据库的行级变更检测，不保证跨库事务一致性。

本机 `20261213-coverage-revision` 的 [电厂复核](agent-benchmark-20261213/capstone-plant-coverage.json) 在 147 次主网关调用中核对了 32 份日报及索引回执，均指向同一来源版本。成功项均匹配该版本，故意提交的过期引用仍逐项拒绝，未复用缓存或写入索引。[电网跨月复核](agent-benchmark-20261213/capstone-grid-intervals.json) 的 19 次调用也通过。业务副本在本轮联调期间保持稳定，变更反例仅在临时数据库执行。

## 跨月时序与对齐的版本核对

[隔离反例](../../tests/test_coverage_revision_guard.py)在北京时间 1 月末和 2 月初各放一个采样点。另一个 SQLite 连接在取样完成、缓存命中或对齐读取过程中提交修改，将第二个点置空。修复前 11 个反例中有 10 个仍返回部分结果，另一个将来源变动暴露为未处理的引用异常。修复后，对象时序与库表时序在原始读取、缓存补取、刷新和绕过缓存时均拒绝版本变化，缓存全部命中时也要复查。首月已经核验的缓存可以保留在旧版本下，受变更影响的第二个月不得写入旧键。按新版本重查，仅首月一个有效点参与统计。

两项对齐分别在第一项和第二项读取后触发变更，均返回 `source_changed`，不输出分桶或共同覆盖。稳定环境下另对统计子结果及两个对齐来源逐一注入错误版本，校验脚本均拒绝。该测试只对临时副本写入数据，未对本地业务副本执行变更。

本机发行版 `20261213-series-revision-2` 使用只读业务副本。[电厂验证](agent-benchmark-20261213/capstone-plant-coverage.json)的 147 次网关调用中，91 次时序与对齐检查、32 次日报与索引检查的来源版本一致。[契约检查](agent-benchmark-20261213/metric-quality-contracts.json)通过。电网两个来源在[首次读取](agent-benchmark-20261213/capstone-grid-intervals-cold.json)时均未命中，子窗直接复用，扩窗各补取一个区间。[再次读取](agent-benchmark-20261213/capstone-grid-intervals.json)时首窗、子窗、扩窗均命中，无需补取。两轮各核对 19 次调用。运行中修改来源的场景仅在隔离测试中验证。

## 从指标定义到来源与年度可用性的版本核对

[分页反例](../../tests/test_object_metrics.py)在读完指标定义后将临时单位字典从 MW 改为 kW。网关必须以 `source_changed` 拒绝这次读取，旧首页版本续页时返回 `metric_revision_changed`。重新读取首页后，所有定义采用更新后的单位。[扫描反例](../../tests/test_coverage_revision_guard.py)在来源或年度扫描完成后、结果返回前通过另一个连接提交变更。修复前两种调用都返回成功。修复后均拒绝整次结果，旧引用失效，使用新版本重查成功。写入仅发生在隔离测试库。

本机发行版 `20261213-discovery-revision` 的[电厂联调](agent-benchmark-20261213/capstone-plant-coverage.json)通过 Capstone 适配器执行 151 次网关调用。24 次发现、91 次时序与对齐、32 次日报与索引核对使用同一来源版本。两次单行读取拼接后与一次双行读取逐项相等，下一偏移量一致，伪造的过期版本续页被拒绝。[八项契约](agent-benchmark-20261213/metric-quality-contracts.json)在常规发现与渐进发现中提供相同使用说明。只读业务副本验证了稳定版本和过期参数，未在读取期间修改业务副本。
