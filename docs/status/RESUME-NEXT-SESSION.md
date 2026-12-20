# Live Session Checkpoint

> Updated: 2026-12-20 15:25. **Session remains active — not a final handoff.**

## TL;DR

- `r32` 代码已提交至 `main`（`7643e1a`），`192.168.72.66:18007/18793`（三区试用）运行正常，并已从 `66:18007` 真实国调总线数据完整扩充导出本地 `runtime/atlas-replay` 纯国调离线快照。
- 本地联调 `127.0.0.1:18001/18787` 已切换读取扩充后的本地离线 SQLite（`1,356` 窗/`8` 类量测方法/`124` 对象/`1,353,751` 样本；`1,380` 结构化请求/`250,214` 事实），离线全量校验与新增窗口抽检均通过。
- Stage 3（Capstone 26 道历史真实指令盲测）因 Capstone 正在更新暂延后；待 Capstone 就绪后继续执行，期间可直接基于扩充后的本地离线快照开展离线研究与测试。

## Where things stand

- **本地纯国调离线快照扩充结果（`2026-12-20`）**：
  - 原快照已安全备份至 `runtime/atlas-replay/backup-20261219/`，`2026-12-01.json` 与 `.sha256` 保持未动。
  - `runtime/atlas-replay/atlas.sqlite3`（`960M`）：由 `528` 窗 / `5` 量测类 / `70` 对象 / `40` 指标 / `1,196,701` 样本扩充为 `1,356` 窗（`1,186` 独立任务，去重 `1,071` 窗） / `8` 量测类（新增 `ConverterConMeasure`、`AclineDevMeasure`、`SubstationConMeasure`；大幅补齐 `PwrgridConMeasure` `596`、`GeneratorDevMeasure` `189`、`PlantConMeasure` `138`、`HvdcsysConMeasure` `129`、`SectionConMeasure` `116`） / `124` 对象 / `42` 指标 / `1,353,751` 样本，覆盖 `2021-01-05`–`2026-12-20`（含 12 省/网 `2026-12-19` `1` 分钟全天与迎峰度夏 `2026-07-15` `15` 分钟窗）。
  - `runtime/atlas-replay/records.sqlite3`（`84M`）：由 `1,377` 请求 / `250,007` 事实行增补为 `1,380` 请求 / `118` 表 / `250,214` 事实行（补充 `SG_CON_HVDCSYS_B`、`SG_CON_CONNECTIONLINE_B`、`SG_CON_CONVERSUBSTATION_B`）。
- **最新实测结果**：
  - 离线构建与 stdio 校验：`scripts/private_national_atlas.py --build` 通过；`scripts/check_private_national_atlas` 遍历去重 `1,071` 窗（`1,176,221` 点）、`17/17` 业务发现、`1,241` 指标声明、`5` 类量测工具链及 `1,003` 条件/`118` 表结构化查询通过。
  - 本地 `127.0.0.1:18001/18787`（重启后 `supervisor_pid=87252`）：
    - `scripts/check_private_national_atlas --local-integration` 通过（`43` 工具、`17/17`、`1,241`、河北 `2,880` / 安徽 `4,320` 逐点对齐通过）。
    - `scripts/ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt` 通过（`aligned=1440`、`unit=MW`）。
    - `gateway://instance-profile/v1`（`3,505` 字节、`private_offline_replay`）、`gateway://directory-facts/v1`（`76,030` 字节、`200` 指标、`0 unit_unknown`）与 `7` 类新增窗口 `prepare -> fetch -> read_national_measurements` 抽检均返回 `status="ok"`、`source_requests=0`。
  - `192.168.72.66:18007/18793`：运行 `data-gateway:1.1.0-20261220-atlas-progressive-r32-incremental-amd64`，`health` 均为 `ok`（详细在线验收见 `docs/validation/2026-12-19-grid-replay.md`）。
- **Git 与管理状态**：
  - 分支 `main`，处于最近提交之上推进离线快照与验证文档留痕（严禁提交任何 `runtime/` 文件）。
  - 项目路线：`managed`，活动工作包 `P07`、`P10`（见 `docs/WORKLIST.md`）。

## Next steps (immediate, action-level)

1. 无网离线期间：可直接利用本地 `127.0.0.1:18001/mcp` 与扩充后的 `runtime/atlas-replay/`（`8` 类量测、`124` 对象、`118` 台账表）开展规则研究、形式化契约设计与离线回归测试。
2. 待 Capstone 更新完成后恢复 Stage 3：在 Capstone 中盲测连接 `192.168.72.66:18007/mcp`（及本地 `18001`），按优先级推进 26 道历史真实指令真源复测与缺口闭环。

## Don't go down these paths again (ruled out)

- **不要在同一网关实例或客户端会话中混发 SQLite（`grid-default` / `epri-catalog` / `epri-query`）与国调总线**。
- **不要再在国调总线返回 `unit_unknown` / `unit=None`，也不要尝试从 SQLite 向国调总线补单位或恢复多源自动路由**。
- **替换 `runtime/atlas-replay/*.sqlite3` 后若 `instance_config.reload_config` 返回 `unchanged`，必须重启本机 `18001` 网关进程**，否则旧进程会继续持有已替换的旧 SQLite inode 导致新增窗口查不到且旧查询Transport报错。

## Ready-to-paste commands / configs

```bash
# 1. 本地联调 18001 (r32) 国调 Atlas 全量离线检查
.venv/bin/python -m scripts.check_private_national_atlas --local-integration

# 2. 本地离线端到端新能源渗透率问答
.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt

# 3. 66 三区试用 18007 在线 17/17 检查（内网可用时）
.venv/bin/python -m scripts.validate_national_atlas --connection runtime/connections/sanqu-trial-18007.json --live-feedback
```
