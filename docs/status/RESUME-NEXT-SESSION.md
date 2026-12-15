# Live Session Checkpoint

> Updated: 2026-12-15 14:00（上海时间）。**Session remains active — not a final handoff.**

## TL;DR

- 已在 `5dac501`、`10f676a` 基础上完成 **P10.3（内网 66 现场取数对照）** 并提交 [a4eb69d]：完成 `192.168.72.66` 现场 SDK 签名核查、Fastjson 非严格对象键与 `getErr_info()` 冒号前缀错误码（如 `4004`）及内层非 `200` `code` 适配，并使用 `BusAccessServer --mode sdk`（Java 客户端与 Python 客户端 wheel）与原生 Java 直调完成 Case A / Case B 三方 `PARITY=MATCHED` 对拍（`source_status=ok_empty`、`completeness=unknown`、`audit.jsonl` 4 条零泄露），`make test-bus-access` 13 项与既有回归 272 项（含 19 子测试）全部通过。
- 本机联调实例（`127.0.0.1:18001` / `18787`）与 `192.168.72.66` 既有容器（`18001`/`18005`/`18007`/`national-bus-sdk-bridge`/AKG/Capstone）全程保持未动，临时 `BusAccessServer` 已停止，原始 P10.3 现场证据仅留存于 `66` 主机的 `/opt/data-gateway/validation/p10.3-20261215/`（权限 `0700`/`0600`）。
- 后续外部门槛：待取得 AKG 目标业务应用真实调用样本（非空窗口/对象）以冻结 `maturity="production"` 操作描述、由 AKG 完成空目录客户端独立验证与联合对拍（S07 签认），以及推进 **P07** Capstone 获准实例自主拆解与独立复算验收。

## 当前状态

- `main` 最新业务提交 `a4eb69d`；托管工作包清单 `docs/WORKLIST.md` 中 `P07` 保持 `active`（原有优先级不变），`P10` 保持 `active`（P10.1/P10.2 离线交付与 P10.3 内网合成描述对照已收口，待非空生产样本冻结生产描述与 AKG 联合验收）。
- 本机联调实例 `20261213-tab-title`（`127.0.0.1:18001` / `18787`）与三区试用 `192.168.72.66:18007/18793`（`1.1.0-20261213-sanqu-trial-r2`）均保持原状态未动。
- 最新发行产物摘要（`runtime/releases/bus-access-p10-v0.2.0/`）：
  - `artifacts/bus-access-client-0.2.0.jar`：36,562 B，SHA-256 `75b0db59b95a5893d802347b0a65e3ba79eef885333f6de668ffaa0086e4cc89`
  - `artifacts/bus-access-service-0.2.0.jar`：76,474 B，SHA-256 `b3ff007d1b8d6bd0403134984b988538fcbd4f68032b2cfbcbffce95a3490366`
  - `artifacts/sgai_bus_access_client-0.2.0-py3-none-any.whl`：14,980 B，SHA-256 `4ee13601512556488be335f835d0103ea85a05f69e5d9652f7ab204c98669426`

## 验证与交接命令

```sh
make test-bus-access
make release-bus-access
.venv/bin/python -m pytest -q tests/test_national*.py tests/test_controlled_read.py tests/test_platform_execution.py tests/test_publication_transaction.py
```

- 验收证据报告：
  - [2026-12-15-bus-access-p10-3-intranet.md](../validation/2026-12-15-bus-access-p10-3-intranet.md)
  - [2026-12-14-bus-access-p10.md](../validation/2026-12-14-bus-access-p10.md)
- 后续外部门槛：
  1. **非空生产样本与生产操作描述冻结**：当前采样窗口 `SG_DEV_ACLINE_B` 实测返回 `ok_empty` / `completeness=unknown`，需结合 AKG 目标业务应用真实调用样本核实非空返回点结构与 `dataType`/`interval`/`timeSpace` 合法组合后，再将操作描述升级冻结至 `maturity="production"`。
  2. **AKG 联合验收**：向 AKG 交付最新 `runtime/releases/bus-access-p10-v0.2.0/`（附最新 `manifest.json` SHA-256 与 `INSTALL-AND-VERIFY.md`），由 AKG 完成无原应用 JAR / 无 JDK 独立调用方验证、联合业务对拍与 S07 签认。
  3. **P07 外部验收**：继续按 `docs/integration/Capstone数据网关接入与执行约定.md` 推进获准 Capstone 实例的自主拆解与独立复算。
