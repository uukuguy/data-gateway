# Live Session Checkpoint

> Updated: 2026-12-20 16:08. **Session remains active — not a final handoff.**

## TL;DR

- 已基于 `66:18007` 真实国调总线数据完整扩充本地 `runtime/atlas-replay` 纯国调离线快照，并修复了离线模式下全厂机组展开与零命中目录/模型误触发实时回源的缺陷。
- 本地联调 `127.0.0.1:18001/18787` 已切换至 `20261220-atlas-offline-r33`（`43` 工具、`1,356` 窗/`8` 类量测/`124` 对象/`1,353,751` 样本；`1,380` 结构化请求/`250,214` 事实），14 类国调 Atlas 离线指令全链路及常规离线关口均全部通过。
- Stage 3（Capstone 26 道历史真实指令盲测）因 Capstone 正在更新暂延后；`192.168.72.66:18007/18793` 继续运行 `r32`。

## Where things stand

- **最新实测结果（`2026-12-20` `r33`）**：
  - 定向回归：`PYTHONPATH=examples/table-data-provider/src:tests:. uv run --locked --extra models python -m pytest -q tests/test_private_national_atlas.py tests/test_national*.py tests/test_progressive_discovery.py` -> `387 passed, 19 subtests passed`。
  - 本地 `127.0.0.1:18001/18787`（`20261220-atlas-offline-r33`）：
    - `python -m scripts.check_local_offline_atlas_instructions` -> `14/14` 全通过（`source_requests=0`，覆盖资源画像/目录、安徽与浙江 2026-12-19 1440点对齐、江苏 2026-07-15 15m 夏季窗、安全拒绝、6类对象/4类目录/模型零命中降级、省间断面与省间通道拓扑、张河湾全厂4台机组、庆东/锦苏/宾金多直流批量、三江断面多指标对齐、抽蓄有功+无功、换流器有功+无功、短窗采样、8张模型表+结构化台账查询、近一周相对窗）。
    - `python -m scripts.check_private_national_atlas --local-integration` -> 通过（`43` 工具、`17/17`、`1,241`、河北 `2,880` / 安徽 `4,320`）。
    - `python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt` -> 通过（`aligned=1440`、`unit=MW`）。
    - `python -m scripts.replay_national_grid_day --check` -> 通过。
- **离线快照备份与状态**：
  - 原快照保留于 `runtime/atlas-replay/backup-20261219/`；`runtime/atlas-replay/2026-12-01.json` 与 `.sha256` 保持未动。
- **Git 与管理状态**：
  - 分支 `main`，离线修复、测试、`scripts/check_local_offline_atlas_instructions.py` 与文档即将提交；`runtime/` 不纳入版本控制。
  - 项目路线：`managed`，活动工作包 `P07`、`P10`（见 `docs/WORKLIST.md`）。

## Next steps (immediate, action-level)

1. 离线期间可直接使用 `127.0.0.1:18001/mcp`（`20261220-atlas-offline-r33`）开展全类国调 Atlas 指令验证、Capstone 离线联调与形式化契约研究测试；每次代码改动或补充快照后执行 `.venv/bin/python -m scripts.check_local_offline_atlas_instructions`。
2. 待 Capstone 更新完成后恢复 Stage 3：连接 `192.168.72.66:18007/mcp`（或先在 `18001` 离线预跑）推进 26 道历史真实指令真源复测与缺口闭环；按需再考虑将 `allow_empty_index` / `ReplayBus` 同步至远端或后续通用发布。

## Don't go down these paths again (ruled out)

- **不要在同一网关实例或客户端会话中混发 SQLite（`grid-default` / `epri-catalog` / `epri-query`）与国调总线**。
- **不要再在国调总线返回 `unit_unknown` / `unit=None`，也不要尝试从 SQLite 向国调总线补单位或恢复多源自动路由**。
- **替换 `runtime/atlas-replay/*.sqlite3` 后若 `instance_config.reload_config` 返回 `unchanged`，必须重启本机 `18001` 网关进程**，否则旧进程会继续持有已替换的旧 SQLite inode。

## Ready-to-paste commands / configs

```bash
# 1. 本地联调 18001 (r33) 14 类国调 Atlas 离线指令全链路回归
.venv/bin/python -m scripts.check_local_offline_atlas_instructions

# 2. 本地联调 18001 国调 Atlas 常规核对与问答
.venv/bin/python -m scripts.check_private_national_atlas --local-integration
.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt
```
