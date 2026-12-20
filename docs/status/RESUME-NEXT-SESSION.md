# Live Session Checkpoint

> Updated: 2026-12-20 14:35. **Session remains active — not a final handoff.**

## TL;DR

- `r32` 代码已提交至 `main`（`7643e1a`，445 项 + 22 子测试通过），并已完成 `192.168.72.66:18007/18793`（三区试用）增量部署与全量在线验收。
- 本地联调 `127.0.0.1:18001/18787` 与 `66` 三区试用 `192.168.72.66:18007/18793` 现已同步处于 `1.1.0-20261220-atlas-progressive-r32` 纯国调单源版本。
- 立即下一步：推进 Stage 3（在 Capstone 中盲测连接 `192.168.72.66:18007/mcp` 及本地 `18001`，推进 26 道历史真实指令逐题真源复测），并按需执行 Stage 4（从达梦 `192.168.40.222:5236` 增补 SQLite 本地离线辅助库）。

## Where things stand

- **最新实测结果**：
  - 本地定向回归：`445 passed, 22 subtests passed`（commit `7643e1a`）。
  - `66:18007/18793` 线上 `r32` 验收（`2026-12-20`）：
    - 镜像 `data-gateway:1.1.0-20261220-atlas-progressive-r32-incremental-amd64`（`sha256:ee3471bf180c7853cc60ed44a9008a3d7536ebd8935e53c6309232e2f9e6ce4a`），`source_sha256=ea542e88aab136aa25907bd5bc8ecd71a1b90b7b5e0b177e0e1193eac28d30f1`，`source_revision=642288e30f8e`，`release_check` 通过（`23/102`, `national_provider=6/27`）。
    - `18007/health` & `18793/health` 200、未认证 `POST 18007/mcp` 401、`18793/api/config` 显示 `1.1.0-20261220-atlas-progressive-r32`。
    - `validate_national_atlas --live-feedback` 通过（17/17 命中、1,241 声明、55 类对象、0 失败、实时反馈 6 点）。
    - `gateway://instance-profile/v1`（4,173 字节、`active_source="epri-national-dispatch-bus"`、`data_environment="live_production"`、`source_instance="national-sg-via-28.160.2.32-20261109"`、`catalog_revision="rev_d72a9bc0e2ef5df8"`）与 `gateway://directory-facts/v1`（200 指标、0 `unit_unknown`）及 `discover_national_bus` `semantic_notes` 完全一致。
    - 安徽电网 `0101340000` 1h 风电 `16012001` / 光伏 `51112001` 各取回 60 点（`unit="MW"`、`basis="grid_industry_default"`），`analyze_national_measurement_series` 对齐返回 `status="ok"`、`source_requests=0`；`debug-source/v1` manifest（28 分块、3,553,265 字节）与 `/admin/toolsets` `validate_slice_proposal`（`status="valid"`, `auto_published=false`）通过。
- **运行服务状态**：
  - `192.168.72.66:18007/18793`：`gateway-1` 与 `workbench-1` 运行 `r32`，双容器 `healthy`；回退点留存于 `compose.before-20261220-atlas-progressive-r32.yaml` 与 `/data/bak/data-gateway/sanqu-trial-18007/state-backup-20261220-r32.tar.gz`（166M, 0600）。
  - 既有 `18001/18787`、`18005`、`national-bus-sdk-bridge`、`dts_offline-*` 全程未动、持续健康；`/data` 余 `28G`，`/data/bak` 余 `439G`。
  - 本机联调 `127.0.0.1:18001/18787`（PID 52852 / 52857）运行 `20261220-atlas-progressive-r32`。
- **Git 与管理状态**：
  - 分支 `main`，`r32` 代码提交 `7643e1a`（领先 `origin/main`，未推送）。
  - 项目路线：`managed`，活动工作包 `P07`、`P10`（均保持 `active`，见 `docs/WORKLIST.md`）。

## Next steps (immediate, action-level)

1. Stage 3：在 Capstone 中连接 `192.168.72.66:18007/mcp`（及本地 `18001`）执行普通用户盲测（冷启动 `instance-profile/v1` 预热、样本 24 安徽原题端到端、会话 2 先验命中加速），并按优先级推进 26 道历史真实指令真源复测与缺口闭环。
2. Stage 4：核查 `runtime/sqlite/offline-baseline-20261026` 与离线联调需求差距，从达梦 `192.168.40.222:5236` 按需有界增补独立 SQLite 快照（严禁污染国调总线行为）。

## Don't go down these paths again (ruled out)

- **不要在同一网关实例或客户端会话中混发 SQLite（`grid-default` / `epri-catalog` / `epri-query`）与国调总线**。
- **不要再在国调总线返回 `unit_unknown` / `unit=None`，也不要尝试从 SQLite 向国调总线补单位或恢复多源自动路由**。
- **不要在根 `.venv` 直接运行 `python -m data_gateway.release_check`，也不要向 `66` `/data` 写备份**（备份统一放 `/data/bak/data-gateway/sanqu-trial-18007/`）。

## Ready-to-paste commands / configs

```bash
# 1. 66 三区试用 18007 国调 Atlas 17/17 + 实时反馈检查
.venv/bin/python -m scripts.validate_national_atlas --connection runtime/connections/sanqu-trial-18007.json --live-feedback

# 2. 本地联调 18001 (r32) 国调 Atlas 全量检查
.venv/bin/python -m scripts.check_private_national_atlas --local-integration
```
