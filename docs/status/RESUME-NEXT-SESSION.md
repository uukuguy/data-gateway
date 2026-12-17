# Live Session Checkpoint

> Updated: 2026-12-17 15:10. **Session remains active — not a final handoff.**

## TL;DR

- 围绕三区试用 `18007` 最新会话（`work_e86b1c8dca45f66291ab`，27 轮 / 32 MCP / 44 总线 / 76.18s）完成全部 6 项执行链优化与契约同步：`evidence_dir_stats` / `shard_bindings` 持久化索引与分片批量聚合、`_lookup_metric_definition` / `source_record_candidates` 复用 `DirectoryCatalog` 与 TTL 缓存、`OBJ_ID`/`TABLE_NAME_ENG` 冲突提前标注与发现阶段拦截、多数据源 `ambiguous` 历史观测标注与试查引导、短窗（`<= 10` 分片）一步直达默认引导、`metric_defaults` v6（新增 `51112001`）以及 `tool.execute` 诊断执行模式字段。
- 全量离线与快速回归门禁全部通过，已更新部署 **三区试用**（`1.1.0-20261217-sanqu-trial`，39 工具，且完成 `directory-catalog` 五目标首次全量建库）与 **本机联调**（`20261217-national-chain-opt`，91 工具）。
- 下一阶段工作（原托管包路线不变）：继续等待并获取 AKG 目标生效应用的非空真实业务样本以冻结 `maturity="production"` 描述并推进 S07 签认（P10），并在获准实例推进 P07 Capstone 自主拆解与独立复算外部验收。

## Where things stand

- **托管工作包（`docs/WORKLIST.md`）**：
  - `P07`：`active`（待 Capstone 在获准实例自主拆解与独立复算外部验收）。
  - `P10`：`active`（P10.1/P10.2/P10.3 与 AKG 合成工程链路联合复验已收口，待非空真实业务样本与 S07 签认）。
- **最新回归门禁**：
  - `make test-fast`：`epri-service-bus` 137 passed（18 subtests）、`grid-database` 11 passed、`epri-catalog-mcp` 47 tests OK、`epri-query-mcp` 95 tests OK、核心及国调/切片等 664 passed（64 subtests）。
  - `make test-bus-access`：13 passed；`make test-wheel`：3 份 locked wheel 隔离验真通过；`make offline-check`：224 tests OK（`remote_network_attempts=0`）。
- **运行实例状态**：
  - **三区试用**（`192.168.72.66:18007` / `18793`，UUID `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`）：运行 `1.1.0-20261217-sanqu-trial`（镜像 ID `sha256:016b6b9b80a8718ddd0849dcff21915d7b301669bc77ede1f4029a6a3774f186`、`source_sha256=ad71d1791d874a1cfe4f253fa3046718a6d3e7d8011b55a8dd018c0e819003cd`、`source_revision=3a5dac70ea86`），双容器 healthy、39 工具、`directory-catalog` 五项目标全部 `fresh`（`fields=153,041` / `metrics=1,241` / `tables=4,361` / `types=577` / `SG_CON_PWRGRID_B=2,610`）、`metric_defaults` v6（34 条）、`debug-source/v1/.../manifest`（25 分块）通过；线上实测目录批查 `112.0ms`（`source_requests=0`）、`51032001` 冲突提前拦截（`206.6ms`）、1 日 1,440 点一步直达 `1,424.5ms`（分片本地间隔 `128–148ms`）。回退点 `compose.before-20261217-sanqu-trial.yaml`、`config/gateway.dameng.json.before-20261217.bak` 与 `state-backup-20261217.tar.gz`。
  - **本机联调**（`127.0.0.1:18001` / `18787`，UUID `3db5bb96-2c27-4d97-8584-346bc4a18656`）：运行 `20261217-national-chain-opt`（`source_sha256=7308cb6e4a6ab46224f8adf401ac26a9d7b692bdf6e0a63d9b3071714253044a`、`source_revision=3a5dac70ea86`），91 工具、`18021`/`18023` 正常。

## Next steps (immediate, action-level)

1. 使用新版 **三区试用**（`192.168.72.66:18007`）复跑典型 Capstone 任务，观察实际端到端轮次、墙钟耗时与 `calls.jsonl` 执行模式字段分布。
2. 继续推进 P10 非空生产样本与操作描述冻结，以及 P07 Capstone 获准实例外部验收。

## Don't go down these paths again (ruled out)

- **不要在 `66` 执行 `docker-compose` 时省略 `-p data-gateway-sanqu-trial-18007`**，否则默认以目录名创建新 Compose 项目并触发 `18007` 端口冲突。
- **不要在 `_reserve_evidence()` 中将 `directory.name == job_id` 标记为 `has_uncommitted=0`**，因为本分片磁盘 JSON 写盘发生在 `_reserve_evidence()` 返回之后，保留待下次核对可避免粗粒度时间戳下的字节数陈旧。
- **不要将 `wait_seconds` / `inline_limit` / `background_if_incomplete` 带入 `prepare_dynamic_slice(national_measurement=...)` 的 `validate_slice_view` 绑定参数中**，`slice_national.py` 已显式白名单过滤为持久绑定参数。
