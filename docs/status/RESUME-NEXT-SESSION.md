# Live Session Checkpoint

> Updated: 2026-12-20 17:02. **Session remains active — not a final handoff.**

## TL;DR

- **Stage 1–4 内网与离线闭环工作已全部完成**：
  - 本地 `127.0.0.1:18001/18787` 运行 `20261220-atlas-offline-r33`（由 `66:18007` 真实国调总线扩充重建的 `1,356` 窗/`8` 量测类/`124` 对象/`1,353,751` 样本离线快照），`387 passed` 单测与 `14/14` 离线国调 Atlas 指令全链路检验全通过。
  - 远端 `192.168.72.66:18007/18793` 稳定运行 `r32`；通过 `66:5176`（`capstone-dky3-dev-5176` `7f2ed3b09` / `333316b6c`）完成 Stage 3 重点原题隔离真源盲测 12 题（`24, 25, 26, 20, 19, 22, 01, 07, 09, 12, 16, 18`），全批 `unit_unknown=0`，10 题中文完成收口，`18`（`276→27` 轮/`1770→34` 调用）与 `16`（`91→14` 轮）显著降耗，`19`/`22` 准确定位缺测/歧义止损循环问题。

## Where things stand

- **在线服务状态（`192.168.72.66`）**：
  - `data-gateway-sanqu-trial-18007`（`r32`）与 `capstone-dky3-dev-5176`（`333316b6c`，四容器均 `healthy`，`selected_id='dky3-trial'`）均健康；`/data` 余 `28G`（97%）、`/data/bak` 余 `439G`（59%）。
- **本机离线联调状态（`127.0.0.1:18001/18787`）**：
  - 运行 `runtime/integration/releases/20261220-atlas-offline-r33`（`43` 工具）；原 2026-12-19 快照备份在 `runtime/atlas-replay/backup-20261219/`。
- **验证留痕与提交**：
  - 本地离线：[2026-12-19-grid-replay.md](file:///Users/sujiangwen/sandbox/SGAI/data-gateway/docs/validation/2026-12-19-grid-replay.md)（`84916c5`）。
  - Stage 3 内网真源原题盲测：[2026-12-18-atlas-instruction-review.md](file:///Users/sujiangwen/sandbox/SGAI/data-gateway/docs/validation/2026-12-18-atlas-instruction-review.md)。
  - 项目路线：`managed`，活动工作包 `P07`、`P10`（见 `docs/WORKLIST.md`）。

## Next steps (immediate, action-level)

1. 针对 Stage 3 暴露的 Capstone 缺口在 `capstone` 侧推进收敛：为 `19`/`22` 增加首次缺测/歧义确认后立即停止采样循环的预算护栏；优化 `09` 断面清单分页策略与模型表字段/schema 约束先验。
2. 在离线环境继续基于 `127.0.0.1:18001`（`r33`）开展形式化契约设计与测试，回归命令固定使用 `.venv/bin/python -m scripts.check_local_offline_atlas_instructions`。
3. 如需重跑依赖附件/多轮故障上下文的样本 `11`、`15`，在准备脱敏测试附件与前置上下文夹具后于 `personal-admin` 隔离会话执行。

## Don't go down these paths again (ruled out)

- **不要在同一网关实例或客户端会话中混发 SQLite（`grid-default` / `epri-catalog` / `epri-query`）与国调总线**。
- **不要再在国调总线返回 `unit_unknown` / `unit=None`，也不要尝试从 SQLite 向国调总线补单位或恢复多源自动路由**。
- **调用 `capstone-dky3-dev-5176`（v2）API 时必须使用 `Capstone-Thread-Version: 2` + `capstone-command/2`（`send_message` / `cancel_work`）**，v1 线程创建默认会触发 `worker_unavailable`。

## Ready-to-paste commands / configs

```bash
# 1. 本地联调 18001 (r33) 14 类国调 Atlas 离线指令全链路回归
.venv/bin/python -m scripts.check_local_offline_atlas_instructions

# 2. 66 三区试用 18007 在线 17/17 检查
.venv/bin/python -m scripts.validate_national_atlas --connection runtime/connections/sanqu-trial-18007.json --live-feedback
```
