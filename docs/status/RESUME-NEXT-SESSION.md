# Next-Session Handoff

> Updated: 2026-12-06 14:05 CST end of session.

## TL;DR

- 国调总线全量业务、54 项指标核对台账（S01–S10 / Q01–Q44）与 `192.168.72.66:18007/18793` 三区试用真源实测已全部闭环，当前升级至 `1.1.0-20261206-sanqu-trial` 并启用 `metric_defaults` v5（33 条）。
- 按用户 2026-12-06 指示：Capstone 已全面升级，取消三区研发（`66:18001/18787`）升级/回退演练；因 `192.168.40.32:20880` 复测业务 RPC 仍超时，继续暂缓 `epri-service-bus` 大体量补齐与 `192.168.72.63` 新实例部署。
- 下一会话优先动作：如对接 Capstone 业务验证，直接连 `http://192.168.72.66:18007/mcp` 复跑台账窗口；如推进后端遗留，先探测 `192.168.40.32:20880` 是否恢复，或推进代码评审中长期重构项。

## Where things stand

- **分支与工作区**：`main` 包含本轮收口提交（`c2c0eb6` 及本交接与决策同步提交），工作区干净，领先 `origin/main`（未推送），无后台运行任务。
- **管理状态**：`Project route: managed`，[WORKLIST.md](../WORKLIST.md) 活动工作包 `P07` 保持 `active`（国调总线范围已闭环，`epri-service-bus` 与 `63` 部署暂缓，不强制关闭包）。
- **已验证测试数据**：
  - 本地核心回归：`make test-fast` **246 OK**、`unittest test_national_*.py` **198 OK**、国调/切片/调试 6 模块 `pytest` **48 passed**、`tests/test_execution_reliability.py` **4 OK**。
  - 容器构建门禁：非可编辑 wheel `.venv/bin/python -I -m data_gateway.release_check` 通过（`registrations=23, tools=102, national_provider=6/26`）。
  - 66 三区试用真源实测：`192.168.72.66:18007/18793`（实例 UUID `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，发行 `1.1.0-20261206-sanqu-trial`，`source_sha256=d3b7a8eb1ca1babe814d834c92b94b9df9599e8bc048dd1d4c778de03a53268f`，对外 33 工具仅发布国调总线）通过 `/health`、`/api/config`、`33aadec`、`metric_defaults` v5、切片视图 V2（`92c99aff6fd157de8bcaa30c12ccd4c1`）、`DynamicSlice`、`debug-source/v1` 分块读取与旧摘要拒绝；隔离真源容器通过有界 1 日 CSV 交付（`1,440` 点/`832,200` 字节/SHA256 校验）、调查绑定与脱敏日志跨工作空间 `404` 隔离，以及达梦真库 `192.168.40.222:5236` `dmPython` 只读事务（`CODE:-6506`）与 V2 查询。

## What this session delivered

- **`33aadec`**：新增 `SG_CON_SECTION_B` → `grid` 投影关系，并取消采样行投影上限。
- **`e29aef2`**：同步基线状态、决策与 `2026-12-06` 日志。
- **`fa0ba5d`**：修复 `tests/test_execution_reliability.py` mock 缺少 `lane=None` 导致的阻塞死锁；将 `config/providers/epri-national-dispatch-bus.example.json` 升级至 `national-metric-defaults-example-v5`（33 条缺省映射，含抽蓄 `30022001`/`00002001` 双向有符号说明、直流输送能力 `00002005`、频率 `00001001`、断面限额与需求响应），同步更新 `tests/test_national_metric_defaults.py`。
- **`c2c0eb6`**：在 [2026-12-02-capstone-metric-audit-checklist.md](../integration/2026-12-02-capstone-metric-audit-checklist.md) 逐项回填 S01–S10 / Q01–Q44 全部 54 项实测结果及可直接复跑窗口；更新 [2026-12-05-sanqu-trial-18007.md](../releases/2026-12-05-sanqu-trial-18007.md)、[CURRENT-STATE.md](CURRENT-STATE.md)、[JOURNAL.md](JOURNAL.md)、[RESUME-NEXT-SESSION.md](RESUME-NEXT-SESSION.md) 与 [WORKLIST.md](../WORKLIST.md)。
- **现场交付**：构建 `dist/container-deployment/data-gateway-1.1.0-20261206-sanqu-trial-linux-amd64.tar.gz` 并升级 `192.168.72.66:18007/18793`（备份文件 `compose.yaml.v5.bak`、`gateway.dameng.json.v5.bak`、`active.json.v5.bak` 保留在 `66`）；`18001/18787`、`18005`、`national-bus-sdk-bridge` 与 `192.168.72.63` 均未触碰。

## Next steps (immediate, action-level)

1. **Capstone 业务联调复跑**：使用 `http://192.168.72.66:18007/mcp`（凭据见 `66:/opt/data-gateway/releases/sanqu-trial-18007-20261205/capstone-mcp-connection.json`）复跑 [指标核对台账](../integration/2026-12-02-capstone-metric-audit-checklist.md) 中的省网负荷、抽蓄双向功率与迎峰度夏窗口。
2. **等待电科院内网服务总线恢复后重启 `epri-service-bus` 与 `63` 部署**：先用下方 Dubbo 探针确认 `192.168.40.32:20880` 的 `ConModel`/`OrgModel` RPC 不再超时，再补齐真实量测/模型取数、切片视图 V2 适配并在 `192.168.72.63` 新端口部署仅内网总线实例。
3. **推进中长期工程清理（可选）**：Linux `dmPython` 语句级超时与只读连接池、三份数据库驱动抽取共享包、`slice_tools.py` 内部细分、44 个历史重导出 shim 下线、工作台前端 DOM 安全改造，以及主仓 `tests/` 中 P07 前历史旧测试漂移清理。
4. **文档维护（可选）**：[INDEX.md](INDEX.md) 当前 428 行（已超 100 行归档阈值），后续可运行 `/project-state harvest` 收割整理。

## Don't go down these paths again (ruled out)

- **勿触碰既有稳定实例**：不要修改或重启 `192.168.72.66:18001/18787`、`18005`、`national-bus-sdk-bridge`，当前也不要改动 `192.168.72.63`。
- **不再做 66 升级/回退演练**：用户于 2026-12-06 明确取消（Capstone 已全面升级，三区研发不再需要保护演练）。
- **勿将抽蓄 `30022001`/`00002001` 当纯正值读取**：实测为双向有符号功率（正值发电、负值抽水）；独立抽水码 `42192001`/`13302001` 当前实时量测接口均返回 `empty_measurement_result`。
- **勿用 `PwrgridConMeasure` 直接查 `13052001`/`11032024`/`11032101`**：`SG_SYS_MEAS_B` 将它们登记在 `SG_DEV_GENERATOR_B` 下，接口会拒绝（`metric_not_declared_for_object_type`）；应改走结构化查询（`prepare_national_query`）读 `SG_CON_PWRGRID_H1_MEA_2026` / `SG_CON_PWRGRID_H_STA_PLAN_2026`。
- **勿因 `40.32:20880` 的 TCP / `ls` / `status -l` 正常而误判服务可用**：2026-12-06 复测 `active: 26` 但 `ConModel`/`OrgModel` RPC 仍 10–25 秒超时，`40.232:2030` 报 `spring/datasource ERROR`。
- **66 宿主机运维注意**：宿主机使用 `docker-compose`（v1，无 `docker compose`）且 PATH 无 `python3`，容器内脚本需用 `docker run --rm -i --entrypoint python ...`。

## Ready-to-paste commands / configs

```bash
# 1. 检查 66 三区试用实例健康与当前版本
curl -s http://192.168.72.66:18793/health && echo ""
curl -s http://192.168.72.66:18793/api/config | head -c 500 && echo ""

# 2. 复测电科院内网服务总线 192.168.40.32:20880 状态与 RPC
printf 'status -l\ninvoke com.sgcc.sgsb.service.ConModel.getDataSize("SG_CON_PWRGRID_B", "")\nexit\n' \
  | nc -w 15 192.168.40.32 20880

# 3. 本地核心回归与资源自检
make test-fast
PYTHONPATH=src .venv/bin/python -m data_gateway.release_check
```
