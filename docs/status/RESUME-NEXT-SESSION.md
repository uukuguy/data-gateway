# Live Session Checkpoint

> Updated: 2026-12-17 16:41. **Session remains active — not a final handoff.**

## TL;DR

- **国调执行链第二轮批量优化已全面收口并通过全量离线门禁（尚未提交与部署）**：在 `4377fa8` 基线之上，已完成 MCP 工具层（`implementation.py`、`parameter_guidance.py`、`guidance.py`、`self_description.json` 与 6 份 `contracts/national_*.json`）对 `business_goals`、`metric_ids`、`business_metrics`、`data_source_ids`、`hourly_summary` 及 `metric_defaults` v7 的同步暴露，并补齐完整 `ToolsetRuntime` / 单元测试。
- **全量离线回归与打包门禁全部通过**：`make test-fast`（`137` / `11` / `47` / `95` / `667 passed`）、`make test-bus-access`（`13 passed`）、`make test-wheel`（3 份 locked wheel 含 `release_check.check_distribution/check_resources/check_runtime` 全通过）、`make offline-check`（`224 tests OK`，`remote_network_attempts=0`）。
- **Capstone 协同调优说明已落盘**：新建 [docs/integration/2026-12-17-capstone-national-execution-tuning.md](../integration/2026-12-17-capstone-national-execution-tuning.md) 并登记 [INDEX.md](INDEX.md)，清晰拆解端到端 `76.18s` vs 网关服务端 `9.83s` 口径，给出并行派发、批量入口、并列试查、`wait_seconds=15` 一步直达、`hourly_summary` 消费与 `calls.jsonl` 联调分账 6 项规范。

## Where things stand

- **托管工作包（`docs/WORKLIST.md`）**：
  - `P07`：`active`（待提交并择机部署本轮优化至三区试用 `18007` 后，推进 Capstone 获准实例外部验收）。
  - `P10`：`active`（P10.1/P10.2/P10.3 与 AKG 合成工程链路联合复验已收口，待非空真实业务样本与 S07 签认）。
- **工作区待提交改动（`main` 领先 `origin/main` 1 个提交 `4377fa8`）**：
  - 第二轮国调批量优化实现、MCP 契约与测试：`bindings.py`、`business_navigation.py`、`operations.py`、`measurements.py`、`implementation.py`、`parameter_guidance.py`、`guidance.py`、`self_description.json`、`contracts/national_*.json`、`config/providers/epri-national-dispatch-bus.example.json`（v7 别名）、`tests/test_national_agent_guidance.py`、`tests/test_national_metric_defaults.py`、`tests/test_national_source_binding_lookup.py`。
  - Capstone 调优文档与运行/状态记录：`docs/integration/2026-12-17-capstone-national-execution-tuning.md`、`docs/releases/2026-12-05-sanqu-trial-18007.md`（18793 远程管理）、`docs/status/{CURRENT-STATE.md,INDEX.md,JOURNAL.md,RESUME-NEXT-SESSION.md}`。
- **最新回归门禁（2026-12-17 16:40）**：
  - `make test-fast`：`epri-service-bus` 137 passed（18 subtests）、`grid-database` 11 passed、`epri-catalog-mcp` 47 tests OK、`epri-query-mcp` 95 tests OK、核心及国调/切片等 667 passed（64 subtests）。
  - `make test-bus-access`：13 passed；`make test-wheel`：3 份 locked wheel 隔离验真通过（含 `release_check` 23 注册 / 102 工具 / 国调 6 组 26 工具）；`make offline-check`：224 tests OK（`remote_network_attempts=0`）。
- **已部署运行实例状态（仍运行 `4377fa8` 基线，尚未部署本轮第二轮批量契约）**：
  - **三区试用**（`192.168.72.66:18007` / `18793`，UUID `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`）：运行 `1.1.0-20261217-sanqu-trial`（镜像 ID `sha256:016b6b9b80a8718ddd0849dcff21915d7b301669bc77ede1f4029a6a3774f186`、`source_sha256=ad71d1791d874a1cfe4f253fa3046718a6d3e7d8011b55a8dd018c0e819003cd`、`source_revision=3a5dac70ea86`），双容器 healthy（`18793` 工作台已开启 `DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1` / `DATA_GATEWAY_ALLOW_REMOTE_CACHE_MANAGEMENT=1` / `DATA_GATEWAY_ALLOW_REMOTE_MCP_REFRESH=1`）、39 工具、`directory-catalog` 五项目标全部 `fresh`（`fields=153,041` / `metrics=1,241` / `tables=4,361` / `types=577` / `SG_CON_PWRGRID_B=2,610`）、`metric_defaults` v6（34 条）、`debug-source/v1/.../manifest`（25 分块）通过；回退点 `compose.before-remote-mgmt-20261217.yaml`、`compose.before-20261217-sanqu-trial.yaml`、`config/gateway.dameng.json.before-20261217.bak` 与 `state-backup-20261217.tar.gz`。
  - **本机联调**（`127.0.0.1:18001` / `18787`，UUID `3db5bb96-2c27-4d97-8584-346bc4a18656`）：运行 `20261217-national-chain-opt`（`source_sha256=7308cb6e4a6ab46224f8adf401ac26a9d7b692bdf6e0a63d9b3071714253044a`、`source_revision=3a5dac70ea86`），91 工具、`18021`/`18023` 正常。

## Next steps (immediate, action-level)

1. 待用户确认后提交本轮改动，打包并更新部署 **本机联调**（`18001`）与 **三区试用**（`192.168.72.66:18007`，同时将线上 `metric_defaults` 升级至 v7）。
2. 将 [docs/integration/2026-12-17-capstone-national-execution-tuning.md](../integration/2026-12-17-capstone-national-execution-tuning.md) 同步给 Capstone 侧协同调优，并在新版 `18007` 复跑典型 Capstone 任务核对轮次、端到端耗时、`calls.jsonl` 与独立复算结果。
3. 继续推进 P10 非空生产样本与操作描述冻结，以及 P07 Capstone 获准实例外部验收。

## Don't go down these paths again (ruled out)

- **不要在 `66` 执行 `docker-compose` 时省略 `-p data-gateway-sanqu-trial-18007`**，否则默认以目录名创建新 Compose 项目并触发 `18007` 端口冲突。
- **不要在 `_reserve_evidence()` 中将 `directory.name == job_id` 标记为 `has_uncommitted=0`**，因为本分片磁盘 JSON 写盘发生在 `_reserve_evidence()` 返回之后，保留待下次核对可避免粗粒度时间戳下的字节数陈旧。
- **不要将 `wait_seconds` / `inline_limit` / `background_if_incomplete` 带入 `prepare_dynamic_slice(national_measurement=...)` 的 `validate_slice_view` 绑定参数中**，`slice_national.py` 已显式白名单过滤为持久绑定参数。
- **不要在开发机可编辑安装（editable `.venv`）中直接运行 `python -I -m data_gateway.release_check` 并把 `check_distribution()` 报错当作打包失败**；wheel 归属检查须在 `make test-wheel` 构建出的隔离 wheel 环境中执行（`.venv` 中验证资源与运行时应调用 `check_resources()` / `check_runtime()`）。
