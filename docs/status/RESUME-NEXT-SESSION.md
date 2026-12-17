# Next-Session Handoff

> Updated: 2026-12-17 21:20 end of session.

## TL;DR

- 已完成国调执行链多轮性能优化、Capstone Round-2 2.3/2.4（冲突去噪、零源调用同表替代、本地只读多序列对齐 `analyze_national_measurement_series`）以及两处补充修复 `[ef28b50]`，离线门禁全绿，代码与文档已同步至 `origin/main`（`968b1a2`）。
- 66 生产目录排查与直调实证：`OBJ_ID='0101'` 的 596 项电网指标中有 **84.6%**（414 项登记于 `SG_DEV_GENERATOR_B` + 90 项表名为空）被 `TABLE_NAME_ENG` 硬门禁误拦截；经架构对齐已定版 [`docs/design/2026-12-17-national-data-atlas-plan.md`](../design/2026-12-17-national-data-atlas-plan.md)。
- **下一会话首要动作**：在**当前内网未连通**约束下，纯离线依次实施 [`docs/design/2026-12-17-national-data-atlas-plan.md`](../design/2026-12-17-national-data-atlas-plan.md) 的 **Phase 1 → Phase 2 → Phase 3**，验证全量离线门禁并更新本机联调实例 `18001`；待内网恢复后再执行 **Phase 4**（空间 `f5643e66` 真实语料评估与 `66:18007` 升级部署）。

## Where things stand

- **Git 状态**：分支 `main` 位于 `968b1a2`，与 `origin/main` 同步，工作区干净（无未提交改动）。
- **网络约束**：**当前内网未连通**，严禁尝试连接 `192.168.72.66`；Phase 1–3 全程基于仓库内元数据快照与离线夹具（如 `docs/validation/live-operating-inputs-2026-10-26/measure-switch-generator.json`）开发与验证。
- **已部署实例**：
  - **66 三区试用**（`192.168.72.66:18007` MCP / `18793` 工作台，当前不可达）：`1.1.0-20261217-sanqu-trial-r4`（代码 `84a50f8` / `source_revision=475e6ce909b1`，40 工具，`analyze`/`prepare`/`sample` 均标 `readOnlyHint=True`）。**暂不含 `[ef28b50]`**，留待 Data Atlas Phase 1–3 完成后一并发布。
  - **本机联调**（`127.0.0.1:18001` MCP / `18787` 工作台）：`20261217-national-align-opt`（代码 `84a50f8`，91 工具，独立目录/查询 MCP `18021` & `18023` 在线）。
- **最新实测与离线门禁数据**：
  - 同指令端到端对比：基线 `work_e86b...`（`76.18s` / 27 轮 / 4 并发 / 44 总线调用）→ `r2` `work_0384...`（`133.61s` / 20 轮 / 3 并发 / 3 宽表 / 3 翻页）→ `r4` `work_7f29ae4d7d750105f54c`（`110.85s` / 17 轮 / 11 并发批 / 0 宽表 / 0 翻页 / `analyze` 71.3ms 成功）。
  - 66 实测目录画像：`SG_SYS_MEAS_B` 共 1,241 指标，其中 `OBJ_ID='0101'` 596 项有 84.6% 被表名硬门禁误杀；`PwrgridConMeasure` 直调 `51032001`（`42215.383`）、`51012001`（`44445.61`）、`13052001`（`2132.3687`）均返回 `code=200` 真数。27 次历史任务统计：`search_national_directory` 584 次 vs `prepare_national_measurement_query` 55 次。
  - `[ef28b50]` 离线门禁全通：`make test-fast`（`137/11/47/95/671 passed, 64 subtests`）、`make test-bus-access`（`13 passed`）、`make test-wheel`（`3 distributions passed`）、`make offline-check`（`224 tests OK`, `remote_network_attempts: 0`）。

## What this session delivered

- **`4377fa8` → `7a59639` / `711527a`（国调执行链优化 r1/r2）**：持久化 `evidence_dir_stats` / `shard_bindings`、短窗单步快路径、`business_goals` / `metric_ids` / `data_source_ids` 批量发现与并列试查、`metric_defaults` v7（34 条）、66 工作台 `18793` 开启远程管理，并输出 `docs/integration/2026-12-17-capstone-national-execution-tuning.md`。
- **`6ceeaa7` / `059a421`（r3 瘦身与并发放行）**：`include_hourly_summary` 默认关闭、`sample_national_measurement_windows` 默认 `points_limit=0`、`prepare`/`sample` 移出 `MUTATIONS` 标记 `readOnlyHint=True`、`observed_bindings` 扫描上限（`max_pages=16, max_evidence_per_source=3`），双端部署验收。
- **`84a50f8` / `b478983`（Capstone Round-2 2.3/2.4 与 r4 部署）**：清除 `operations.py` 残余宽表诱导、新增零源调用 `same_table_alternatives`、新增 `series_alignment.py` 与纯本地只读多序列对齐工具 `analyze_national_measurement_series`（40 工具），重生成 6 份 `contracts/*.json`，完成 `66` 停服备份（87M）及双端部署实测（负荷+风电 `27.1ms` / `0` 总线调用）。
- **`ef28b50`（r4 复测两项定点修复）**：`analyze` 支持 `add`/`plus`/`sub`/`mul`/`div` 别名与 `aliases`/`inputs` 容错并在 `ValueError` 返回 `ALIGN_EXAMPLE`；`_same_table_alternatives` 改为多页本地索引扫描（上限 `10×200`）+ 剥离修饰词核心词打分；`_assert_object_ids_match_method` 零总线调用前置拦截 `0101*` 电网码误传非电网方法。
- **`968b1a2`（国调内生数据导图方案定版）**：落盘 `docs/design/2026-12-17-national-data-atlas-plan.md`（明确 Data Gateway vs AKG 职责边界、Option A 不扩工具数、统一 `choice_points` 多选项决策暴露契约、Phase 1–4 实施与验收标准）并更新 `docs/status/` 索引与快照。

## Next steps (immediate, action-level)

1. **通读实施方案**：阅读 `docs/design/2026-12-17-national-data-atlas-plan.md`，确认 Data Gateway vs AKG 边界、Option A 及 `choice_points` 契约细节。
2. **实施 Phase 1（解除教条式 `TABLE_NAME_ENG` 硬门禁，纯离线）**：
   - 修改 `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/measurements.py`：引入 `METHOD_OBJECT_CODE`，将 `_lookup_metric_definition` 升级为 4 级解析，放行 `OBJ_ID` 匹配并仅附非阻断标注 `catalog_table_mismatch=True`；
   - 修改 `operations.py`（`search_directory` 指标表筛选支持 `TABLE_NAME_ENG=? OR OBJ_ID=?`）与 `dictionary_preflight.py`。
3. **实施 Phase 2（构建内生 Data Atlas 索引，纯离线）**：
   - 新建 `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/data_atlas.py`（`extract_metric_facets`、`resolve_object_locally`、`summarize_table_families`、`search_atlas_metrics`）；
   - 在 `directory_catalog.py` 原子切代同步时自动重建导图并暴露 `catalog.atlas()`。
4. **实施 Phase 3（实证绑定画像、`choice_points` 契约与统一入口，纯离线）**：
   - 新建 `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/binding_atlas.py`（在 `queries.sqlite3` 建 `observed_metric_atlas` 表，实现 `record_observation`、`lookup_object_metric_bindings`、`backfill_from_existing_jobs`、`build_data_source_choice_point`）并在 `measurements.py` 写入链路挂钩；
   - 升级 `business_navigation.py`（`discover_national_bus`）与 `operations.py`：按 Option A 不新增 MCP 工具，多候选时统一暴露 `choice_points`（`explicit_preference` > `province_prefix_preference` > `historical_habit` > `user_confirmation_recommended`）+ 就绪并发 `next_actions`；
   - 同步 `implementation.py`、`parameter_guidance.py`、`self_description.json`、`release_check.py`，运行 `scripts/generate_national_contracts.py` 重生成全部 6 份 `contracts/*.json`；
   - 新增 `tests/test_national_data_atlas.py`，同步更新受 Phase 1 影响的既有单测（`test_national_bus_provider.py`、`test_national_agent_guidance.py`、`test_dictionary_ooxml.py`），跑通全量离线门禁并更新本机联调 `18001`（若 schema 变化需同步迁移 `active.json` 单工具修订）。
5. **Phase 4（待内网恢复后执行）**：
   - 抽样 `dky3-dev / dky3-stable`（重点空间 `f5643e66`）15–30 条真实查询校验导图命中率（目标 > 90%）；
   - 构建 `linux/amd64` 镜像部署至 `192.168.72.66:18007`（先停服备份 `/state`，上线后执行 `backfill_from_existing_jobs()` 回填历史作业画像），验收 Capstone 端到端轮次收敛至 `<= 5` 轮。

## Don't go down these paths again (ruled out)

- **以 `TABLE_NAME_ENG` 作为量测执行硬门禁**：已实证误杀 `OBJ_ID='0101'` 84.6% 的真实可用电网指标（`51032001`/`51012001`/`13052001`），必须以 `OBJ_ID` 为主判断、表名差异仅作非阻断提示。
- **把宽表（`SG_CON_PWRGRID_H1_MEA_*` / `STA_PLAN_*`）写进冲突提示或默认回退**：会诱导智能体绕开量测 API 查慢宽表；现已全部清除，不得再加回。
- **将 `0101\d{6}` 电网码送入 `GeneratorDevMeasure` 等设备方法**：源端无效且浪费总线预算，已由 `_assert_object_ids_match_method` 在零调用前置拦截。
- **为数据导图单独堆砌多套新 MCP 工具**：已确定采纳 **Option A**，复用并增强现有 `discover_national_bus` / `search_national_directory`，避免工具目录膨胀。
- **将通用元数据检索/实证画像外包给 AKG**：已确认数据导图属于 Data Gateway 内生能力，AKG 专注离线 Java JAR 逆向与应用级业务知识卡片。
- **工程踩坑备忘**：
  - `directory_catalog.py` 纯本地查询参数为 `allow_source=False`（不是 `access_mode='cache'`），合成测试写入 `targets.updated` 须用 `time.time()`；
  - `scripts/generate_national_contracts.py` 只更新既有工具条目，新增工具需先加骨架条目并同步更新 `scripts/verify_gateway_wheel.py`、`tests/test_release_resources.py`、`tests/test_national_bus_provider.py` 中的工具计数断言；
  - `66` `/state` 备份必须先 `docker-compose stop` 再 `tar`，热备会因 `monitor.sqlite` 写入报 exit 1。

## Ready-to-paste commands / configs

```bash
# 1. 新会话快速检查仓库状态与实施方案
git status --short && git log --oneline -5
cat docs/design/2026-12-17-national-data-atlas-plan.md | head -n 80

# 2. 离线元数据快照位置（Phase 1-3 开发与单测夹具）
ls -la docs/validation/live-operating-inputs-2026-10-26/

# 3. 契约重生成与全量离线门禁（Phase 1-3 收口必跑）
python3 scripts/generate_national_contracts.py
make test-fast && make test-bus-access && make test-wheel && make offline-check

# 4. 本机联调实例状态检查（不触碰内网 66）
curl -sf http://127.0.0.1:18787/health && echo ""
```
