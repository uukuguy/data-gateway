# 国调真实线路拓扑与历史观测

## 2026-12-22 省网首批验证

本机联调 18001 和三区试用 18007 使用 r36 程序和 r37 观测包。用 `list_national_grid_cases()` 返回的 `mounted_provinces` 选择省网，再传电网全名和可选的 `expected_case_id`。按 220 kV 及以上内部交流线路筛选，33 个省级目录中有 28 个符合条件。广东、广西、海南、贵州和云南在本次 Atlas 和筛选口径下没有入选线路。省网覆盖不代表省内全部设备，跨省边界未建模。

固定 2026-12-20 23:59 北京时间。以下是 28 个省网逐包相加的覆盖情况，按范围统计，禁止用于全国去重。有效表示同来源同一分钟所需字段唯一且数值有限，仍需核验量测质量、基准、方向和设备状态。

| 内容 | 查询与覆盖 | 可用范围 |
| --- | --- | --- |
| 线路 | 29,321 条入选，29,173 条通过初步端点检查，进一步核对台账及拓扑后实际导入 29,143 条 | 58,642 个端点已全部查询。56,435 个有同源 P/Q。28,075 条线路有同源双端 P/Q，其中 27,980 条同时通过拓扑导入 |
| 主变 | 34,596 台，6,840 台能核实绕组角色与各自不同的唯一节点 | 仍需核验试验参数、接线与运行方式 |
| 绕组 | 已查 85,740 条，42,005 条有唯一节点，41,010 条端口数量不符合单端要求 | 保留两个原始节点字段，禁止自动选择端口 |
| 抽头 | 已查 85,740 条绕组，65,823 条有同刻观测 | `observed_winding_taps` 按来源保留原值 |
| 机组 | 已查 89,270 台，60,070 台有同源 P/Q | `observed_generator_pq` 保留站号、来源、时刻和任务 |
| 等值负荷 | 76,695 项中 42,866 项有同源 P/Q 候选 | 未核实节点归属与符号，不作注入 |

本机私有逐省明细在 `runtime/national-grid-cases/r37/province-coverage.csv`。源包 `device_points.json` 保留重复值和空值。公开工具只通过选定范围的归档交付历史模型，机组与抽头按 `observations.counts` 检查。重新打开同一静态范围时核对观测包 SHA-256 和模型版本，静态 case_id 不足以识别时间变化。

### 线路端历史取数和复验

按目标小时在国调线路量测年表上对 P/Q 分来源计数。本次返回 89 个来源、387,920 条小时记录，覆盖范围大于首批省网。将全部来源原码写入查询条件，每批最多 100 个线路端。合并先前未限制来源的读数时使用采集时间，保留原始任务和空结果。发布前重查来源分组，若分组、计数改变或末次核对早于分批查询则停止。分组一致无法排除同一条记录事后更正。

- 逐省汇总中，2,171 个端点没有带来源的 P/Q 记录，36 个缺少同源完整有限值。没有用零替代。甘肃、青海、新疆分别抽取 20 个空端点和 2 个有值端点，去掉来源筛选后 14 条记录逐条一致。等值负荷独立采集与本次重合的 1,671 个端点、5,997 条 P/Q 记录全部一致，含 150 个无记录端点。
- 观测包内 `terminal_coverage.json` 保留端点缺口、节点类型和分来源配对数。21,401 条线路在多个来源均可配对，各来源不得累加。27,478 条配对线路两端均为唯一且互异的连接点或母线。接地点、中性点及未核定类型仍保留原始资料，不能直接按带电母线解释。
- 检查 `net.observed_pq` 时按线路、线路端、来源和时刻关联，28 个省网扩展表合计 122,626 条分来源端点记录。导出测试逐条核对 P、Q 及其平方和开方结果。该值保留原始量纲，未核实方向及单位前不能据此报告损耗或负载率。
- 已查潮流设置中只有华中、东北、西北三个区域网有可关联机组的 BAL_MACHINE。未确认省网平衡参考，禁止套用区域网记录。

### 第二批的准入与复验

1. 先用总线复核目标小时和全年表覆盖。12 月 22 日在升级前后复核负荷、断路器、隔离开关和主变本体分钟历史均为 0 行。抽头在绕组历史表，变位事件仅能说明部分设备有变化。需要确认可用的开关初态或有时标的完整状态估计断面。无依据时禁止使用通常状态。
2. 从冻结 Atlas 的原码和显示字段分别读取身份和层级。核实站内接线、母线、跨层绕组端口语义、阻抗单位基准，再校核边界交换、机荷节点归属和每个电气岛的平衡参考。严禁按站内同电压自动合并。
3. 对已有观测库续采运行 `python -m scripts.national_case_evidence transformers`、`python -m scripts.national_device_point` 和 `python -m scripts.national_case_terminal_samples --all`。最后一项分批查询已核对的双端线路，较慢，需检查终态。再运行 `python -m scripts.refresh_national_observations`。新历史时刻需隔离采集目录并重新核对源指纹、小时和分钟槽位，不混入旧时刻文件。
4. 用下方导出检查及 Capstone 集成测试复验。真实潮流验收还须核对接线、分岛、机荷和边界平衡、求解收敛及实测残差。未满足这些条件时仅提供拓扑和观测。

## 直接打开

在项目根目录执行 `.venv/bin/python -m data_gateway.national_grid 安徽电网`。在 Python 里可以直接打开当前私有观测库中的网络。

```python
from data_gateway.national_grid import open_grid
net = open_grid("安徽电网")
print(net.gateway_quality)
print(net.line[["name", "source_id", "source_R", "source_X"]].head())
print(net.observed_pq.head())
print(net.source_transformers[["ID", "ST_ID", "parameter_gaps"]].head())
print(net.source_windings[["TRANSFM_ID", "ID", "node_id", "topology_gap"]].head())
print(net.source_transformer_tests.head())
print(net.equivalent_pq_candidates.head())
```

公开工具 get_national_grid_case 只传 grid 即可。挂载 observation_library_path 后，按 topology.artifact 调用 read_national_grid_case，依 next_offset 拼接解码字节，校验 SHA-256 后用 pandapower.from_json 加载。purpose=inspect 只核对范围，purpose=operating 查询历史证据。没有同源资料时直接报告缺口。旧研究包不再通过公开入口提供。

网关在国调 Atlas 中按电网及下级的接入归属筛选 220 kV 及以上内部交流线路。按原码核对线路端站、运行状态、电压等级、端子和唯一节点，不把同站同电压的节点自动短接。仅在台账范围内表达线路连接。线路端点没有经过站内开关合并，不代表实际运行母线。没有加入假设的变压器、外部电源、发电机或负荷。source_ 列保留国调原字段，单位基准不明的求解参数留空。observed_pq 中每行保留来源、端点和采样时间。此模型不能用于完整潮流。

主变本体按 ID 与绕组 TRANSFM_ID、试验表 ID 关联。试验记录保留 source_table，原始取数任务用 _job 回查观测包内的 collection_jobs.json。绕组按 ID 单独查询主拓扑，再按唯一有效端口核对节点台账。topology_not_queried 表示尚未查过，不能理解成设备没有接线。in_station_layer 只表示同站电压层在筛选范围内。没有逐端证据时禁止按层连接或创建虚拟第三端。原始资料表与 pandapower 的 trafo、trafo3w、load 求解表分开。

2026-12-20 23:59 北京时间的全国电网观测包中，29,454 条线路通过导出核对。主变 34,772 台，绕组 86,125 条，绕组拓扑均已查询，其中 42,300 条有唯一核实节点。42,939 个等值负荷有 70,132 组分来源候选值，禁止跨来源累加或直接写入节点。各级电网覆盖有重叠，统计全国数量请直接读取全国电网。

## 从 Capstone 导入

在本机联调和三区试用网关 r36 上，调用 `get_national_grid_case(grid="安徽电网")`。顶层 `artifact_ref` 是 Capstone 模型包引用。由 `GatewayModelArtifactBroker.stage` 在绑定的工作区中以 `allow_demo=False` 读取 `get_network_model_artifact` 和 `read_network_model_artifact`，再把临时授权的 `input_ref` 交给 `model.artifact.import`。过期后重新打开。拓扑资料不完整时可返回 partial，禁止据此启动潮流。

导入后的 pandapower 标准表只表达线路及端节点。原始扩展表保存在包内的 `source-model.json`，也可由 `topology.artifact` 下载。历史证据另见 `observations.artifact`。这两个下载标识均不能代替 Capstone 的模型包引用。协议要求的 `demo-assumptions.json` 为空对象。未确认的求解参数保持缺失。

2026-12-21 实测 Atlas 目录有 2,610 个候选范围，首批观测库中有 36 个范围通过 Capstone HTTP 客户端下载、导入和重载。当前没有已验收的历史潮流算例，代码中的 verified_only=true 固定返回空列表，未逐一计算所有候选范围。验收脚本显式调用客户端组件，未验证聊天会话自动触发。

在网关仓库根目录设置 C 为 Capstone 的 packages 目录后，可复验指定范围或全部已挂载范围。

```sh
export PYTHONDONTWRITEBYTECODE=1
export PYTHONPATH="$C/grid-simulator/src:$C/capstone-agent/src:$C/capability-agent-kernel/src:$C/capstone-control/src:$C/model-capability-spi/src"
.venv/bin/python -m scripts.check_national_capstone 安徽电网 全国电网
DATA_GATEWAY_CHECK_LOCAL_CAPSTONE=1 DATA_GATEWAY_CHECK_TRIAL_CAPSTONE=1 .venv/bin/python -m pytest -q -s tests/test_national_capstone_live.py
```

本机发行使用 `prepare_integration_release --offline-only`。仅在私有回放实例使用 `replay_registrations(model_transport=True)`，在 `toolset_sources` 中排除已停用的通用 `network_model.json`，避免同名传输工具冲突。升级时核对工具源路径及原有启用策略。回滚时先恢复旧国调模型工具登记，再用原配置重新加载 r33。

## 按业务时间回放国调历史资料

历史分析固定北京时间、数据源、原始取数任务和静态目录版本。使用 get_national_grid_case 的 purpose=operating，选择第一批同一 grid_id 和范围。已有历史资料从 observations.artifact 分块下载。历史模型按 Atlas 指纹绑定 observation_library_path。三区还核对原始总线指纹，使用独立的只读 historical_case_atlas。读取失败或没有覆盖时不回退到演示算例。两个实例的历史模型均已挂载同一批观测包。

| 问题 | 参数 | 返回规则 |
| --- | --- | --- |
| 某天的发受电峰谷和风电变化 | history_at=2026-12-20 | 北京时间自然日，按指标独立统计数值分钟数、缺测分钟数、观测均值、最大最小值与发生时间。原始曲线在 ZIP 的 history 目录。 |
| 某时刻记录了什么 | history_at=2026-12-20T12:00:00+08:00 | 默认精确匹配该分钟。空值保留缺失。 |
| 各指标上送节奏不同 | 同一时刻加 max_age_minutes=5 | 各指标取目标分钟及此前五分钟内最后一个数值，报告 observed_at 和 age_minutes。五分钟仅为调用示例，不代表业务阈值。 |
| 复核一组共同测点 | 不传 history_at，读取已挂载资料的 grid_observation | 在指定历史日内从末尾向前找三项指标和 36 个电网都有数值的最后一分钟。该时间只对应汇总指标，不证明设备断面齐全。 |

在线连接按指定历史日期查国调小时表，离线连接只读取已冻结的原始记录。缺少跨日窗口时列入 uncaptured_days，不跨缺失的日期选值。日平均是等间隔数值点的算术平均。不得将有功功率分钟值直接求和当作电量。history 只包含调度口径发受电、含低压分布式口径发受电、接入电网口径风电三项。没有质量码时保留质量未知。当前实现没有从历史台账还原任意日期的接线，也不会将当前设备在运状态倒推到历史。

### 私有构建与核查

从只读 Atlas 直接构建电网范围并按指纹缓存，独立于旧算例包。所有量测、元件电气参数来自国调总线。使用同一来源的一组取数缓存，跨静态版本应隔离缓存。生产侧分页结果不提供跨任务事务快照保证。

```sh
.venv/bin/python -m scripts.national_case_evidence settings
.venv/bin/python -m scripts.national_case_evidence lines
.venv/bin/python -m scripts.national_case_evidence transformers
.venv/bin/python -m scripts.national_grid_day 2026-12-20
.venv/bin/python -m scripts.national_case_snapshot 2026-12-20
.venv/bin/python -m scripts.national_case_terminal_samples --lines-per-grid 1
.venv/bin/python -m scripts.build_national_observations
.venv/bin/python -m scripts.validate_national_grid_case --observations runtime/national-grid-cases/observations
# 逐个导出并重载，校验原码、图边和禁止填补的求解表，通过整批校验后再替换文件
.venv/bin/python -m scripts.validate_national_grid_case --export-all runtime/national-grid-cases/pandapower-topology
```

本机 runtime/national-grid-cases/observations 中，catalog.json 按哈希引用各网资料，coverage.csv 列出逐网覆盖，daily.csv 提供逐日汇总。构建允许在采集过程中生成阶段资料，依据实际已查询数区分未查与未命中。ZIP 中原始表的空字符串及零值分开保留。端量测按 ACLINEEND_ID 关联，每个来源保留独立记录。抽样不代表全网。历史分析和潮流求解分别验收。

2026-12-20 三类汇总指标合计 155,520 个数值，36 网共同点为 23:59。2026 年 SG_CON_LOAD_H1_MEA_2026、SG_DEV_BREAKER_H1_MEA_2026、SG_DEV_DIS_H1_MEA_2026 在本次国调查询可见范围内全年计数均为 0。变位事件不能单独提供开关初态。绕组历史表存在分接头指标，不能因主变本体历史表为空而推断分接头缺失。仅凭电网总量、台账和部分支路量测无法唯一确定节点注入、边界交换和开关状态。真实历史潮流还需要有效期覆盖目标时刻的接线和参数、可回放的开关初态和变位序列、分接头、节点有功无功、外网边界以及平衡参考，或可追溯的状态估计断面。

### 历史设备核对和续采

新增以下步骤，均只读取国调来源。已有同一静态版本缓存时按已完成的批次续采。大范围运行时各阶段串行，源忙、超时或连接暂不可用时有限退避。缓存内每份资料保留原始查询任务、读取时间及源指纹。重新选择日期、时刻或台账版本时请使用独立的运行目录，避免覆盖旧快照。针对 12 月 20 日的当前批次使用已取回的 23:59 共同测点。

```sh
# 例如改选北京时间中午，严格匹配。可加 --max-age-minutes 5 查找向前五分钟以内的共同测点
.venv/bin/python -m scripts.national_case_snapshot 2026-12-20 --at 12:00
# 目标日和前一日变位
.venv/bin/python -m scripts.national_operating_inputs --events
# 续采线路、分表核对备用拓扑、主变、厂站等值负荷和双端量测，按阶段重建并复验
.venv/bin/python -m scripts.refresh_national_observations --resume
# 仅复验已存资料，不访问生产总线
.venv/bin/python -m scripts.refresh_national_observations
```

归档完成后才切换 catalog.json。验收检查每个 ZIP 的摘要、文件完整性、Atlas 指纹、算例范围、逐网日记录和共同分钟一致性，并通过临时网关回读资料。成功验收的是观测资料，不代表实际潮流通过。各项计数可在 coverage.csv 或 observations.counts 中查看。

- lines.json 保存主拓扑的端子和节点。alternate_lines.json 独立保存 SG 和多端口两套备用拓扑，禁止把不同拓扑表拼成一条线路。主拓扑 59,280 个端子查询返回 59,139 行，58,974 个不同的节点原码均命中。29,484 条线路两端各自关联唯一且互异的节点。另有 9 条在 SG 备用表上成对命中。该检查不证明开关状态、台账时效或参数完整。
- paired_lines.json 保留每个来源的线路两端同刻有功、无功原值，按起止站排序。两端数据源不一致、缺值、重复或站端冲突时不配对。没有约定方向前不解释为线路损耗。
- switches 目录保留按厂站归属筛选的断路器和刀闸变位原码。按天查询到日末，按时刻查询只统计截止该时刻的事件。前一天按设备和数据源保留末次事件依据，重复末次事件按歧义处理。变位不能证明从未变位设备的初态，状态原码语义也需验证。
- equivalents.json 保留 SG_CON_EQLOAD_B 和 SG_CON_EQLOAD_R。依据 Atlas 对象码关联发电机、汇集线、交流线端、T 接线端、单端线端、绕组和换流器。按明确的 SYMBOL 正负号、同一数据源和同一分钟计算 P/Q 候选和值。保留所有来源，不将多来源相加。缺关系、缺符号、重复构成、缺失或重复量测时不构造完整值。分接头记录保留在绕组量测中。EQ_POINT、等值负荷状态、方向、量纲和场景有效期未核定前，不向任何计算节点分配候选和值。
