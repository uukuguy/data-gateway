# 历史电网算例库与客户端接入

## 范围与责任

网关负责从国调总线和 Atlas 取得台账、拓扑、参数与历史观测，保留原码、采集批次和时间，按用途装配算例、发布版本和交付模型文件。客户端从当前会话绑定的网关发现能力，选择分析目标和引擎。计算工具负责求解和留存结果。拓扑图通过原始节点、端点与计算元件的对应关系定位结果。分析报告必须说明实际范围、时间、数据来源和不能推断的结论。

r38 使用现有的目录、打开、分块读取工具及标准模型包传输协议。对已有客户端保留默认拓扑语义。历史算例是经过构建和校验的只读快照，打开时不查询当前量测。增加日期要重新取数和发布，不能用另一天的值顶替。

| 目录类别 | 当前数据 | 可以做 | 不应做 |
| --- | --- | --- | --- |
| topology | 36 个可打开范围，含 28 个省网。默认 grids 是更大的 Atlas 候选目录 | 站线关联、线路端拓扑、一次设备资料、历史覆盖核对 | 用仅含部分接线的模型跑省网潮流 |
| section | 12 个输电断面，每个 3 分钟，共 36 项 | 成员有功复算、核对上报值和误差 | 当成完整运行断面或叠加不同来源 |
| branch | 6 条线路，每条 3 分钟，共 18 项 | 实测边界交流潮流、跨引擎对照、定位端点 | 推断全网损耗、热稳定限值、N-1 安全性 |

所有时间均为 2026-12-20 北京时间。首批 branch 和 section 固定在 23:57、23:58、23:59。每条记录对应一个历史分钟。不同分钟不共享算例 ID。两套引擎表示同一算例时使用相同 case_id 和各自的 model_revision。省网历史拓扑的 case_id 标识静态范围，必须再核对 observations.sha256。verified_only=true 仍返回 0 个完整运行算例。

## 调用和联动

以下为 MCP 调用参数。列表使用 page_index、page_size 和 next_page。实验时刻须带 +08:00，严格匹配，不应用容差。未传时刻时由所选 ID 确定，禁止根据顺序取第一项作为最新记录。

```json
{"case_kind":"branch","grid":"安徽电网","history_at":"2026-12-20T23:59:00+08:00"}
```

调用 list_national_grid_cases 后，将选中 cases 项的 case_id 传给 get_national_grid_case 的 expected_case_id。

```json
{"grid":"安徽电网","case_kind":"branch","expected_case_id":"<所选 case_id>","engine":"pandapower","history_at":"2026-12-20T23:59:00+08:00"}
```

1. purpose=inspect 只返回原始证据和能力。默认 open 在私有目录生成按摘要寻址的文件。branch 的 power_flow_ready=true 只对所列局部实验有效，real_power_flow_ready=false。demo_only=false 表明未填演示参数。单位解释、端口边界和接线假设见 [单线验证](2026-12-22-national-branch-experiment.md)。
2. pandapower 使用台账长度，把原 π 型总参数转换成原生 line 表。按 50 Hz 换算电容以保持总电纳。与原 impedance 模型比对送端 P/Q。热限值未核定，不能用来评价过载。Capstone 使用 artifact_ref，经 GatewayModelArtifactBroker 和 model.artifact.import 导入，按返回的 context_ref 调用 analysis.powerflow.ac.run。导入授权不允许演示。
3. calculation_view 仅用于这批单线模型的图形绑定。图上两个节点对应原始连接点，线路关联两个端口。ext_grid 和 load 是测量边界等值，origin=source_equivalence。求解结果按 model_revision、selection_ref、source_snapshot_ref、artifact_ref、scenario_revision、引擎和原生元件键复核。未收敛、身份不一致、无有效数值的结果不能着色。
4. engine=pypsa 时返回 native。用 read_national_grid_case 按 native.artifact 分块读取、检查长度和 SHA-256，作为 NetCDF 加载后执行 Network.pf()。快照索引为 UTC，原时间在 meta.observation_time。此文件不通过仅接受 pandapower 的模型包导入器。PyPSA 只验证交流潮流，未配置优化成本或额定容量。
5. section 使用相同列表和打开流程，省略 engine。返回 evidence.members、member_sum、residual。直接求和仅适用于选中的等系数、同向且同源样本。
6. Capstone 的历史算例面板只读会话绑定网关、展示端点量测和生成指令草稿。用户提交后再调计算工具。现有电气图元件映射可绑定求解结果，尚未自动把每次会话的求解结果回填到此面板。

## 构建与发布

先按[省网历史资料](2026-12-21-national-grid-cases.md)和[单线实验](2026-12-22-national-branch-experiment.md)准备私有资料。本批构建另需同源的 section_rows.json 和 section_checks.json，保存在 runtime/national-grid-cases/experiment 下。当前未自动轮询文件服务。

```sh
.venv/bin/python -m scripts.build_national_products
engines/pypsa/.venv/bin/python scripts/export_national_pypsa.py
```

在暂存目录核对 products.json 的 catalog_revision 与同批 catalog.json，核验源指纹和所有 NetCDF 摘要。先复制摘要命名的文件，再原子替换 products.json。替换基础观测库时同时切换配套产品索引，不能沿用旧索引。历史来源、测量时间、线路参数或成员变化时新建版本。不得把私有模型、断面或密钥放入源代码和镜像。

## 下一批的准入条件

先做多线路局部网络，要求同一时刻和同源、连接点及支路方向明确、边界交换可对照。禁止按同站同电压自动合并。权威文件接通后，按文件版本和原始时标对齐模型，保留设备有效期、开关状态、机荷节点、跨层变压器、边界与分岛平衡参考。逐岛记录潮流收敛、原始量测残差以及无法匹配的元件。通过这些校核后，才允许引入新的完整运行算例类别和已验收标记。

## SGAI 算例系列 v1

系列号标识研究对象，历史分钟选择运行观测，case_id 固定具体输入。计算引擎和文件格式不另计算例。L、S 系列的参考分钟固定为北京时间 2026-12-20 23:59，另有 23:57、23:58。缺少指定版本时禁止替换成其他分钟。系列清单以 grid_series.RELEASE 中的内容摘要为准，不按目录顺序重新编号。

| 编号 | 研究对象 | 已支持用途 |
|---|---|---|
| SGAI-L01 至 L06 | 安徽、山东、江苏、河南、浙江、湖北各一条线路，依次编号 | 单线交流潮流复核 |
| SGAI-S01 至 S12 | 12 个输电断面 | 断面成员有功复算 |
| SGAI-AH4 v1 | 敬亭、广德、河沥、官山四站，4 为站数 | 本地四站等值交流潮流复核，60 个历史分钟 |

用 list_national_grid_cases(grid="SGAI-L01") 列出三个分钟。get_national_grid_case(grid="SGAI-L01") 打开参考分钟。需要复现时保留返回的 case_id，传 expected_case_id 校验。指定 history_at="2026-12-20T23:57:00+08:00" 可打开另一分钟。按电网名称的原调用方式保留。客户端展示 series_code、series_version、reference_case 和 observation_time。

后续若引入假设性停运或负荷调整，应以独立场景记录基准 case_id 和修改清单，不覆盖实测历史。只有线路局部实验支持潮流，输电断面有功复算不计作独立电网模型。

### AH4 本地离线验证

用 list_national_grid_cases(grid="SGAI-AH4", page_size=60) 获取全小时。get_national_grid_case(grid="SGAI-AH4") 默认打开 2026-12-18T12:38:00+08:00。可指定 history_at 或 expected_case_id。r39 支持显式传 case_kind=station_equivalent，也支持仅传系列编号。engine 仅支持 pandapower。inspect 返回输入与逐端偏差。open 增加原生模型和启用模型传输时的标准包。不能设置 verified_only=true 获取此实验。

离线运行 `.venv/bin/python -m scripts.build_ah4`，生成 runtime/national-grid-cases/week/SGAI-AH4/ah4.json 和参考模型 SGAI-AH4.json。仅将与 ah4.PIN 摘要一致的 ah4.json 挂在匹配的 observations/catalog.json 同目录。验证命令为 `CHECK_PRIVATE_AH4=1 .venv/bin/python -m pytest -q tests/test_national_ah4.py`。本机 r39 已通过 Capstone 导入器和计算引擎验证，面板和三区待更新。见[客户端接入清单](2026-12-22-capstone-ah4.md)。
