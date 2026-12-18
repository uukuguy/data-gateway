# 国调数据网关内生数据导图（National Data Atlas）与元数据检索理解层实施方案

2026-12-17 · 状态：Phase 1–3 已做内网核查，Phase 4 部分完成，66 试用已部署，[真实指令与总轮次验收仍开放](../validation/2026-12-18-atlas-instruction-review.md)。见[在线实测与现行归属规则](../validation/2026-12-18-national-atlas.md)。r9 支持候选分页、逐页构建与原子发布。性能指标按发布切换单独计时，总构建时间和模型调用次数另列。以下为原设计，表名优先和 OR 召回规则已由对象类型优先取代。

---

## 一、背景与现场实锤问题

基于 `66` 三区试用网关（`192.168.72.66:18007`）13,705 条运行日志、1,241 条 `SG_SYS_MEAS_B` 全量目录、`r4` 复测轨迹 `work_7f29ae4d7d750105f54c`（`110.85s` / 17 轮 / 11 并发批 / 0 宽表 / 0 翻页）以及对国调生产总线的只读直调实测，当前“智能体显得不理解国调总线数据、只能多轮探索试错”存在 4 项根因：

1. **教条硬门禁误杀 84.6% 的电网指标**：
   - `SG_SYS_MEAS_B` 中 `OBJ_ID='0101'`（电网）共 596 条指标，仅 **92 条（15.4%）** 登记 `TABLE_NAME_ENG='SG_CON_PWRGRID_B'`，**414 条（69.5%）** 挂在 `SG_DEV_GENERATOR_B`，**90 条（15.1%）** 表名为空。
   - 现场对安徽电网 `0101340000`（2026-12-01 12:00–12:05）用 `PwrgridConMeasure` 只读直调实测证实：`51032001`（`42215.383`）、`51012001`（`44445.61`）、`13052001`（`2132.3687`）均直接返回 `code=200` 与 6 点真数（双源均有效），是网关自身 `WHERE TABLE_NAME_ENG='SG_CON_PWRGRID_B'` 门禁阻断了业务取数。
2. **纯探索模式占比过高**：
   - 全量日志统计 `search_national_directory` 累计 **584 次**，是取数 `prepare_national_measurement_query`（**55 次**）的 **10.6 倍**，单个真实任务常需 21–82 次工具调用（`work_44b5...` 82 次、`work_1da1...` 43 次）。
3. **语义检索过弱**：
   - 34 条手工 `metric_defaults` 仅覆盖 1,241 条指标的 2.7%，其余全部退化为 `LIKE '%keyword%'` 猜词试错。
4. **数据源绑定与覆盖画像每次失忆**：
   - 同一省网常见数据源（如 `0021340000` vs `0021990100`）高度稳定却未持久化画像，每次会话仍重扫历史表与多源试查。

---

## 二、与 AKG（Application Knowledge Gateway）的分工边界

> 结论：**数据导图与业务对象/指标/数据源的检索理解能力 100% 内生在 Data Gateway**，与 AKG 的边界清晰正交：

```mermaid
flowchart TB
    U["调控用户 / Capstone 等智能体"] --> M["Data Gateway 统一 MCP 入口"]

    subgraph DG["Data Gateway（内生能力 · 零应用依赖）"]
        direction TB
        A["National Data Atlas（数据导图与检索层）\n• 1,241 指标自动分面剖析与同义词混合检索\n• 2,610 电网/对象简称别名精准定位\n• 4,361 表族语义归类\n• 对象×指标×数据源 实证覆盖画像\n• 统一 choice_points 多选项决策暴露"]
        E["受控执行与通用计算层\n• OBJ_ID 优先放行 + 实测验真\n• 短窗并发一步取数（readOnlyHint=True）\n• 本地多序列对齐统计（analyze_national_measurement_series）\n• 预算、审计与证据交付"]
        A --> E
    end

    subgraph AKG["AKG（独立仓库 · 面向具体应用版本）"]
        K["应用级知识卡 & L1 确定性业务单元\n• 离线授权 JAR 字节码/源码分析 → Logic IR\n• 应用专属过滤、修补、正负号方向与口径差异\n• 同输入差分对拍与业务签认（如 S07 省间通道）"]
    end

    M --> DG
    M --> AKG
    AKG -.->|离线目录核对 & 在线受控取数| DG
    E --> BUS["国调总线 / 内网总线 / 数据库"]
```

| 维度 | **Data Gateway（数据导图 · 内生）** | **AKG（应用知识网关 · 独立项目）** |
|---|---|---|
| **回答的问题** | 数据资产里**有什么对象、什么指标、在哪儿、哪个数据源有真数、如何快速取数与通用统计**？ | **某个具体应用（某版本 JAR）**如何构造对象、执行专属过滤/修补/正负号规则并复现原报表？ |
| **知识来源** | 源端元数据目录（`SG_SYS_MEAS_B`/`SG_META_*`/对象名录）+ **运行实证自动沉淀** | 离线授权业务应用 JAR + Logic IR + 差分对拍 + 业务专家签认 |
| **覆盖面** | **100% 通用数据底座**，零应用依赖，服务 Capstone 及所有智能体客户端 | 高价值、强应用口径绑定的 L1 场景直调单元与跨应用口径知识卡 |

---

## 三、已确认的关键设计决策

1. **MCP 工具形态（选项 A）**：不额外增加过多工具，直接增强现有主入口 **`discover_national_bus`** 与 **`search_national_directory`**（保持当前 27 个国调工具数，Capstone 零新增适配门槛即可使用）。
2. **统一多选项决策暴露契约（`choice_points`）**：
   - 在对象定位（`object_identity`）、多口径指标（`metric_scope`）、多数据源绑定（`data_source`）出现 `>= 2` 个合规/有效候选时，不仅依据配置偏好与历史习惯给出推荐首选，而且将**完整候选列表、偏好策略、历史使用频次、近期实证点数与时间戳**通过结构化 `choice_points` 显式返回给客户端，让智能体有机会把专业口径或来源取舍交由用户选择判断；
   - 推荐策略优先级：`explicit_preference`（调用方/配置显式偏好）> `province_prefix_preference`（如同省码 `0021<省码>` 优先）> `historical_habit`（本地 `observed_metric_atlas` 使用频次/近期非空实证）> `user_confirmation_recommended`（无明显胜出项时 `recommended_option_id=null`）。
   - 当存在清晰 `recommended_option_id` 时同步附带就绪 `next_actions`（可直接并发执行 `prepare_national_measurement_query`），兼顾交互式确认与批跑全自动两种模式。
3. **当前离线工作原则**：内网当前未连通，Phase 1–3 全程在本地纯离线基于仓内真实国调元数据快照完成研发与回归验证；Phase 4 在内网恢复连通后实施。

---

## 四、分阶段实施清单

### Phase 1：废除 `TABLE_NAME_ENG` 教条硬门禁（离线）

1. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/measurements.py`**：
   - 新增 `METHOD_OBJECT_CODE` 映射（`PwrgridConMeasure -> '0101'`、`PlantConMeasure -> '0111'` 等 10 个路由）。
   - 改造 `_lookup_metric_definition(self, method, metric_id)`：按 `MEAS_ID` 查定义，四级放行判定：
     1. `table_exact`：`TABLE_NAME_ENG == expected_table` → 放行；
     2. `object_type_match`：`OBJ_ID == expected_obj_code`（即便 `TABLE_NAME_ENG` 为 `SG_DEV_GENERATOR_B` 或为空）→ **直接放行**，附加 `catalog_table_mismatch=True` 非阻塞备注；
     3. `unscoped_generic`：`OBJ_ID` 与 `TABLE_NAME_ENG` 均为空 → 放行由实际 RPC 验真；
     4. `not_declared_for_object_type`：仅当源目录无此 `MEAS_ID`，或所有定义明确归属另一对象类型时才拒绝，并附带全分页同对象类型替代候选（`_same_table_alternatives`）。
   - 保留 `_assert_object_ids_match_method`（防止把 `0101*` 电网码倒错传给 `GeneratorDevMeasure`）。
2. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/operations.py`**：
   - `search_directory(kind='metrics')` 传 `table='SG_CON_PWRGRID_B'` 时本地索引按 `(TABLE_NAME_ENG='SG_CON_PWRGRID_B' OR OBJ_ID='0101')` 召回，标注 `match_basis`；
   - `table_object_conflict` 转为非阻塞提示（`catalog_table_mismatch=True`、`recommended_measurement_method`）。
3. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/dictionary_preflight.py`**：
   - `preflight_route` 按 `OBJ_ID` 匹配对象方法直接放行导航（`source_scope_window_not_verified_with_table_mismatch`）。

### Phase 2：构建内生国调数据导图索引（离线）

1. **`[NEW] providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/data_atlas.py`**：
   - `extract_metric_facets(row, codes)`：为全量 `SG_SYS_MEAS_B` 自动抽取：
     - `object_code`、`measurement_method`
     - `scope_tag`（`distributed_low_voltage` / `full_scope` / `dispatch_scope` / `grid_connected` / `direct_dispatch` / `unspecified`）
     - `domain_tags`（`load` / `generation` / `wind` / `solar` / `distributed` / `renewable` / `thermal` / `hydro` / `nuclear` / `storage` / `pumped_storage` / `tie_line` / `section` / `reserve` / `curtailment` / `market` / `balance` + 同义词扩展）
     - `quantity_tag`、`temporal_tag`（`actual` / `forecast_ultra_short` / `forecast_short` / `forecast_day_ahead` / `plan` / `limit`）
   - `resolve_object_locally(catalog, table, object_name)`：基于已同步对象名录做别名规范化解析（如 `"安徽"` / `"安徽电网"` / `"安徽省网"`），重名如实输出消歧 `choice_point`。
   - `summarize_table_families(catalog, query, object_code)`：对 4,361 张表按对象与表族模式（`_B`、`_H1_MEA_`、`_H_WEATHERLIVE_`、`_F_`、`_H_PATH_`）聚合导航。
   - `search_atlas_metrics(catalog, query, *, method=None, business_scope=None, object_id=None, binding_atlas=None, limit=8)`：混合分面排序，默认优先实绩（屏蔽预测/负荷管理干扰），并对“新能源 / 净负荷 / 渗透率”等复合问法给出分项组合与 `analyze_national_measurement_series` 引导。
2. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/directory_catalog.py`**：
   - 在 `advance()` 完成 `dictionary:metrics`、`dictionary:tables`、`model:*` 新代切换时同事务原子刷新本地 `atlas_metrics` / `atlas_table_families`（`< 50ms`），暴露 `catalog.atlas()`。

### Phase 3：实证覆盖画像沉淀、`choice_points` 与一站式导图入口（离线）

1. **`[NEW] providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/binding_atlas.py`**：
   - 在 `queries.sqlite3` 新增持久化表 `observed_metric_atlas`：
     `PRIMARY KEY(source_fingerprint, method, object_id, metric_id, data_source_id)`，记录 `status`（`verified_non_empty` / `verified_empty` / `history_key_candidate`）、`usage_count`、`last_used_at`、`last_point_count`、`last_expected_count`、`last_window_start`、`last_window_end`、`last_verified_at`、`evidence_origin`。
   - 提供 `record_observation(...)`（高置信实证不被 `history_key_candidate` 降级）、`lookup_object_metric_bindings(...)`、`backfill_from_existing_jobs(...)`（0 源调用从历史 `queries.sqlite3` 成功任务回填）及 `build_data_source_choice_point(...)`。
2. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/measurements.py`**：
   - 在 `fetch`（SUCCEEDED/EMPTY）、`sample_windows`、`discover(lookup_source=True)` 自动沉淀实证画像。
3. **`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/business_navigation.py`**：
   - 升级 `resolve_business_query` 与 `resolve_business_queries`（`discover_national_bus` 底层）：
     - 对象本地别名直达 → `metric_defaults` + `data_atlas` 全量分面检索 → `binding_atlas` 实证数据源查询 → 输出结构化 `choice_points`（多口径指标、多历史非空源、同名对象）；
     - 有明确推荐数据源 + 时间窗时直出可并发 `prepare_national_measurement_query(..., wait_seconds=15, inline_limit=20)`（标注 `data_source_origin="verified_atlas_history"`）；否则合并 1 条 `discover_national_measurements(metric_ids=[...], lookup_source=True)`。
4. **契约与模块清单同步**：
   - 更新 `implementation.py`、`parameter_guidance.py`、`self_description.json`、`release_check.py`（注册 `data_atlas` 与 `binding_atlas`），重生成全部 6 份 `contracts/*.json`。
5. **离线回归与本机联调更新**：
   - 新建 `tests/test_national_data_atlas.py`（基于仓内 [`measure-switch-generator.json`](../validation/live-operating-inputs-2026-10-26/measure-switch-generator.json) 等真实快照覆盖 504 电网指标放行、跨对象拦截、分面排序、多口径/多数据源 `choice_points`、习惯演化、冷启动回填、1 轮导图出并发参数）；
   - 更新受 Phase 1 影响的旧单测（`test_national_bus_provider.py`、`test_national_agent_guidance.py`、`test_dictionary_ooxml.py`）；
   - 跑通全量离线门禁：`make test-fast && make test-bus-access && make test-wheel && make offline-check`，并升级验证本机联调实例（`18001` / `18787` / `18021` / `18023`）。

### Phase 4：内网恢复连通后的真实语料基准与 66 上线验收

1. 抽样 `dky3-dev / dky3-stable`（重点“空间-f5643e66”）15–30 条真实用户查询指令，固化为脱敏导图命中率基准（目标首轮命中率 > 90%）；
2. 打包 `linux/amd64` 升级部署至 `192.168.72.66:18007`，自动执行 `backfill_from_existing_jobs()` 从历史 `queries.sqlite3` 完成实证画像冷启动回填；
3. 线上实测 `51032001` 一步直取及 `discover_national_bus(business_goals=["含低压分布式负荷", "含低压分布式光伏", "风电"])` 返回 `choice_points` + 并发就绪动作；
4. 联合 Capstone 复跑同题，对比总轮次（目标由 17 轮压降至 `<= 5` 轮）与总耗时。

## 五、离线使用与验证边界

- 使用 `discover_national_bus` 时，传入对象名称、原始时间窗和一个业务目标或一组目标。客户端核对 `choice_points` 的 `kind`、`candidates`、`ranking_basis` 和 `recommended_option_id`。可传 `preferred_data_source_id` 指定已知来源。没有明确推荐时，由客户端提示选择。多个来源不混算。
- `verified_atlas_history` 表示该来源过去返回过有效数值。准备动作保留原窗口，当前窗口的可用性和完整性仍须单独判断。任务历史在首次查询时从本机回填，重复读取同一任务不会增加使用次数。
- `search_national_directory` 的指标行保留源登记表名。若 `catalog_table_mismatch=true`，按 `recommended_measurement_method` 导航。目录声明、历史记录键与实际取数分开判断。
- 仓内快照包含 422 条电网指标。另用 414 条错表与 90 条空表合成数据覆盖现场异常分布。两组逐项检查声明解析，均不代表生产数值验收。回归入口为 `tests/test_national_data_atlas.py`、`tests/test_national_binding_atlas.py` 和 `tests/test_national_atlas_navigation.py`。
- 在本机离线候选包上模拟目录切代中断，事务回滚后旧代仍可检索，后续切代成功。单事务内各重复五次，1,241 条合成指标与 4,361 条合成表目录的索引物化中位耗时分别为 16.4 ms、32.1 ms。计时不含取源、分页或事务提交。
