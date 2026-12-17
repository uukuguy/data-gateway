# Live Session Checkpoint

> Updated: 2026-12-17 16:54. **Session remains active — not a final handoff.**

## TL;DR

- **第二轮国调批量优化已全面收口、推送并完成双端更新部署与实测**：在 `7a59639` 完成 MCP 契约与全量离线门禁收口后，已将 **三区试用**（`192.168.72.66:18007`/`18793`）升级至 `1.1.0-20261217-sanqu-trial-r2`（`metric_defaults` v7，39 工具，远程管理继续开启）并完成线上实测，同时恢复并升级 **本机联调**（`127.0.0.1:18001`/`18787`）至 `20261217-national-batch-opt`（91 工具，独立 MCP `18021`/`18023` 在线）。
- **Capstone 协同调优说明已就绪**：[docs/integration/2026-12-17-capstone-national-execution-tuning.md](../integration/2026-12-17-capstone-national-execution-tuning.md) 已随 `7a59639` 入仓，拆解端到端 `76.18s` vs 网关服务端 `9.83s` 口径并提供 6 项协同调优规范。
- **下一阶段工作（原托管包路线不变）**：配合 Capstone 侧按调优说明在新版 `18007` 复跑典型任务核验端到端轮次与耗时，并继续推进 P10 非空生产样本与 S07 签认、P07 Capstone 获准实例外部验收。

## Where things stand

- **托管工作包（`docs/WORKLIST.md`）**：
  - `P07`：`active`（双端执行链一/二轮优化已上线，待 Capstone 侧按调优说明在获准实例复跑验证与外部验收）。
  - `P10`：`active`（P10.1/P10.2/P10.3 与 AKG 合成工程链路联合复验已收口，待非空真实业务样本与 S07 签认）。
- **最新回归门禁（`7a59639`）**：
  - `make test-fast`：`epri-service-bus` 137 passed（18 subtests）、`grid-database` 11 passed、`epri-catalog-mcp` 47 tests OK、`epri-query-mcp` 95 tests OK、核心及国调/切片等 667 passed（64 subtests）。
  - `make test-bus-access`：13 passed；`make test-wheel`：3 份 locked wheel 隔离验真通过；`make offline-check`：224 tests OK（`remote_network_attempts=0`）。
- **运行实例状态**：
  - **三区试用**（`192.168.72.66:18007` / `18793`，UUID `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`）：运行 `1.1.0-20261217-sanqu-trial-r2`（离线包 SHA-256 `932541a923d677d98a2b869917864a3456ee965b31221889cee5bfdd42898257`、镜像 ID `sha256:eb2d53734a84e2312b90e11808cdd9849f504ac0f92862a01a3fce18ed83fe71`、`source_sha256=1a692e7e348a09a3fb287a66e5b69f78b127d9d32ad52ad6e19f7c25a8f7798a`、`source_revision=fc43f0b998c2`），双容器 healthy（`18793` 开启远程管理）、39 工具、`directory-catalog` 五项目标 `fresh`、`metric_defaults` v7（34 条）、`gateway://debug-source/v1/.../manifest`（25 分块、3,246,786 字节）通过；实测 `discover_national_bus(business_goals=...)` `56.8ms`（`source_requests=0`）、`discover_national_measurements(metric_ids=...)` `1,246.0ms`（`source_requests=1`）、1 日一步直达 `1,823.9ms`（1,440 点 + 24 小时桶 `hourly_summary`）。回退点 `compose.before-20261217-sanqu-trial-r2.yaml`、`config/gateway.dameng.json.before-20261217-r2.bak` 与 `state-backup-20261217-r2.tar.gz`。
  - **本机联调**（`127.0.0.1:18001` / `18787`，UUID `3db5bb96-2c27-4d97-8584-346bc4a18656`）：运行 `20261217-national-batch-opt`（`source_sha256=354d097bc391209b6242ad7194d8e8f2d27d26ffdeae5c95d41f6abe2bc1e661`、`source_revision=fc43f0b998c2`），91 工具、`18021`/`18023` 正常（已迁移 `national.national_measurement_data` 修订至 `78b5c0c5bcd4b738fa860e56a2b39fbab9a4e7cde39ff9ae3ffbe9b452dfdad9`，备份 `active.before-20261217-national-batch-opt.json`）。

## Next steps (immediate, action-level)

1. 同步 [docs/integration/2026-12-17-capstone-national-execution-tuning.md](../integration/2026-12-17-capstone-national-execution-tuning.md) 给 Capstone 侧调优后，使用新版 **三区试用**（`192.168.72.66:18007`）复跑典型任务核对端到端轮次、墙钟耗时与 `calls.jsonl` 执行模式分布。
2. 继续推进 P10 非空生产样本与操作描述冻结，以及 P07 Capstone 获准实例外部验收。

## Don't go down these paths again (ruled out)

- **不要在 `66` 执行 `docker-compose` 时省略 `-p data-gateway-sanqu-trial-18007`**，否则默认以目录名创建新 Compose 项目并触发 `18007` 端口冲突。
- **不要在 `_reserve_evidence()` 中将 `directory.name == job_id` 标记为 `has_uncommitted=0`**，因为本分片磁盘 JSON 写盘发生在 `_reserve_evidence()` 返回之后，保留待下次核对可避免粗粒度时间戳下的字节数陈旧。
- **不要将 `wait_seconds` / `inline_limit` / `background_if_incomplete` 带入 `prepare_dynamic_slice(national_measurement=...)` 的 `validate_slice_view` 绑定参数中**，`slice_national.py` 已显式白名单过滤为持久绑定参数。
- **不要在开发机可编辑安装（editable `.venv`）中直接运行 `python -I -m data_gateway.release_check` 并把 `check_distribution()` 报错当作打包失败**；wheel 归属检查须在 `make test-wheel` 构建出的隔离 wheel 环境中执行。
