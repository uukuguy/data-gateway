# Next-Session Handoff

> Updated: 2026-12-20 05:20 end of session.

## TL;DR

- 落地 Capstone 渐进式实例认知 P0–P2 全套契约，并按四项核心原则将本地联调 `18001` 切换为 `20261220-atlas-progressive-r32` 纯国调单源发布（43 工具、5 资源）。
- 国调总线内建独立于 SQLite 的 D5000 业内缺省单位表（`basis="grid_industry_default"` vs `"source_declared"`），不再输出 `unit_unknown`；`gateway://instance-profile/v1`、`gateway://directory-facts/v1` 与工具 `provenance` 输出一致的 `active_source` / `source_instance` / `catalog_revision`。
- 立即下一步：按需提交当前 `r32` 工作区改动，并在 Capstone 真实普通用户会话中盲测 `127.0.0.1:18001/mcp`（验证冷启动读画像、安徽原题端到端与会话 2 先验命中加速）。

## Where things stand

- **最新实测结果**：
  - 定向与回归测试：`445 passed, 22 subtests passed`（含新建 `test_national_unit_conventions.py`、`test_progressive_knowledge_contracts.py`）。
  - 在线回放验收：`check_private_national_atlas --local-integration` 通过（43 工具、17 发现样例、1,241 指标、河北 2,880 点 / 对齐 0、安徽 4,320 点 / 对齐 1,440）。
  - 端到端问数验收：`ask_private_national_grid --local-integration` 通过（`unit="MW"`、`peak_percent="64.790920630057515232349768802512467323953658975957"`、`peak_time="2026-12-01T12:53:00+08:00"`、`renewable="28845.16407"`、`received="44520.38"`）。
  - 实时 MCP 资源校验：`gateway://instance-profile/v1` 为 `4,255` 字节（≤8 KB），`active_source="epri-national-dispatch-bus"`，`source_instance="28c615a6cc4a1dce7abe2ce9aec5f8c2b9acdf7ba2f462223add63fecbc06489"`，`catalog_revision="rev_e0ce4e167de57cf7"`，`time_coverage` 为 `2021-01-05` 至 `2026-12-19`；与 `gateway://directory-facts/v1`（47 对象类、200 指标均为 `MW`/`grid_industry_default`）完全一致。
- **运行服务状态**：
  - 本地联调 `127.0.0.1:18001`（MCP，PID 52852）与 `127.0.0.1:18787`（工作台，PID 52857）运行 `20261220-atlas-progressive-r32`，纯国调单源（停用 `grid-default`、`epri-catalog`、`epri-query`）。
  - 66 三区试用 `18007` / `18793` 保持 `r28`（内网离线，待联网后同步 `r32`）。
- **Git 与管理状态**：
  - 分支 `main`，`HEAD` 为 `8ffe4e2`（领先 `origin/main` 64 个提交，未推送）。
  - 工作区未提交：25 个已跟踪文件修改 + 7 个新增未跟踪文件（全部为本次 `r32` 改动与文档）。
  - 项目路线：`managed`，活动工作包 `P07`、`P10`（均保持 `active`，未关闭；见 `docs/WORKLIST.md`）。

## What this session delivered

- **原则固化与双边协同文档**：
  - `docs/status/DECISIONS.md`：写入 2026-12-20 单源会话、国调业内缺省单位、SQLite 离线定位与 Capstone 单网关认知边界决策（替代 2026-11-09 国调 `unit_unknown` 规则）。
  - `docs/integration/2026-12-20-capstone-progressive-knowledge-response.md`：面向 Capstone 侧的联调回复与契约落地说明。
  - `docs/status/INDEX.md`、`docs/status/CURRENT-STATE.md`、`docs/WORKLIST.md`、`docs/status/JOURNAL.md`：同步最新架构、部署与日志状态。
- **P0 — 国调业内缺省单位与 `provenance.semantic_notes`**：
  - `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/unit_conventions.py`：独立 D5000 `MEAS_TYPE` 业内缺省单位表与中文量名兜底，不依赖 SQLite，固定输出 `basis="grid_industry_default"` 或 `"source_declared"`。
  - `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/{measurements,series_alignment,operations,private_replay,history_records,business_navigation,implementation}.py`、`scripts/ask_private_national_grid.py`：接入缺省单位与语义备注。
  - `src/data_gateway/semantic_notes.py`、`src/data_gateway/series_tools.py`、`src/data_gateway/slice_reader.py`：提供 ≤2 KB 的 `provenance.semantic_notes` 及一致的 `source_instance` / `catalog_revision` / `schema_fingerprint`。
- **P1 — 实例画像与目录事实增强**：
  - `src/data_gateway/instance_profile.py`、`src/data_gateway/server.py`：注册 `gateway://instance-profile/v1`（≤8 KB，遵循 `DATA_GATEWAY_ACCESS_FILE` 单主源可见边界）并更新 `gateway://directory-facts/v1`。
  - `providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/directory_projection.py`：输出一致 `source_instance` / `catalog_revision`、具体单位、`metadata_tables: ["SG_SYS_MEAS_B"]`、跨表 `compatible_object_types` / `binding_note`（保留 `source_table` 不变量）及零调用基线指标。
- **P2 — 失效信号与切片视图提案工作流**：
  - `src/data_gateway/{slice_bindings,slice_reader,series_tools}.py`、`providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/implementation.py`：在目录/绑定失效响应返回 `data.code = "revalidation_required"`。
  - `src/data_gateway/slice_proposals.py`、`src/data_gateway/admin_routes.py`：实现 `gateway-slice-view-proposal/1` 校验（≤32 KB、拒绝凭据与明文时序数组）、`0600` 原子存储、CLI 校验入口，以及 `/admin/toolsets` 的 `validate/submit/list/review_slice_proposal` 动作。
- **测试与发布**：
  - 新增 `tests/test_national_unit_conventions.py`、`tests/test_progressive_knowledge_contracts.py`；同步更新 `tests/test_national_{measurements,agent_guidance,annual_delivery,export_gateway}.py` 与 `scripts/check_private_national_atlas.py`。
  - 冻结并部署 `runtime/integration/releases/20261220-atlas-progressive-r32`，在隔离 release 中通过 `release_check` 与 `verify_acceptance`。

## Next steps (immediate, action-level)

1. 核对并提交当前 `r32` 工作区改动到 `main`（确认 `git status --short` 仅含本次 25 改 + 7 新增文件，且不误提交运行态文件）。
2. 在 Capstone 真实普通用户会话中盲测连接 `127.0.0.1:18001/mcp`：
   - 验证冷启动读取 `gateway://instance-profile/v1`（无“单位未显式返回”告警、无同编码重复节点）；
   - 验证安徽新能源渗透率原题全流程自主执行；
   - 验证空白会话 2 先验命中加速。
3. 继续推进 26 道历史真实指令的逐题复测与缺口闭环。
4. 内网恢复连通后：
   - 尽力补充适配 SQLite 离线库以支撑离线联调（不要求严格复制国调总线）；
   - 同步部署 `r32` 至 66 三区试用（`18007` / `18793`）并完成在线复验。

## Don't go down these paths again (ruled out)

- **不要在同一网关实例或客户端会话中混发 SQLite（`grid-default` / `epri-catalog` / `epri-query`）与国调总线**：会直接导致同编码重复节点及跨源认知污染，且违背单源会话原则。
- **不要再在国调总线返回 `unit_unknown` / `unit=None`，也不要尝试从 SQLite 向国调总线补单位或恢复多源自动路由**：国调总线是权威生产源，须独立使用 `unit_conventions.py` 的 `grid_industry_default` 规则。
- **不要在根 `.venv`（editable 安装）直接运行 `python -m data_gateway.release_check`**：该检查按设计会因 editable 包归属报 `RuntimeError`，必须通过 `scripts/prepare_integration_release.py` 在 `--no-editable` 隔离 release 中执行。

## Ready-to-paste commands / configs

```bash
# 1. 本地联调 18001 (r32) 国调 Atlas 全量检查
.venv/bin/python -m scripts.check_private_national_atlas --local-integration

# 2. 本地联调 18001 (r32) 安徽新能源渗透率回放问数
.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt

# 3. 定向与回归测试（445 passed, 22 subtests passed）
.venv/bin/python -m pytest -q \
  tests/test_national_*.py \
  tests/test_progressive_knowledge_contracts.py \
  tests/test_private_national_atlas.py \
  tests/test_measurement_routing.py \
  tests/test_progressive_discovery.py \
  tests/test_semantic_slice_v2.py \
  tests/test_series_tools.py \
  tests/test_bus_source_streaming.py

# 4. 校验 Capstone 导出的 slice view 提案文件
.venv/bin/python -m data_gateway.slice_proposals validate <proposal.json>
```
