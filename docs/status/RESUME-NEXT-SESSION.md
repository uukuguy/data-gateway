# Live Session Checkpoint

> Updated: 2026-12-14 19:16（上海时间）。**Session remains active — not a final handoff.**

## TL;DR

- 已确认 [P10 总线访问服务需求 v0.2](../integration/2026-12-14-bus-access-service-v0.2.md) 并完成 **P10.1（离线契约）** 与 **P10.2（隔离运行）** 的全部实现、验证与打包收口（提交 `5dac501`），旧 `providers/epri-national-dispatch-bus/`（含 `/call`）与全部运行实例保持未改动。
- 发行包 `runtime/releases/bus-access-p10-v0.2.0/` 已就绪并完成空目录隔离验证（`make release-bus-access`：`source_call_count == 4`；`make test-bus-access`：9 项通过；既有 `test_national*.py` + `test_controlled_read.py` + `test_platform_execution.py`：268 项与 19 子测试通过）。
- 下一步：可将 `bus-access-p10-v0.2.0` 交付包与校验清单转交 AKG 独立验收；Data Gateway 侧剩余外部工作为 **P10.3**（内网获准 SDK 原生直调对照）、**AKG 联合验收**，以及 **P07**（Capstone 获准实例自主拆解与独立复算）。

## 当前状态

- `main` 最新业务提交 `5dac501`；托管工作包清单 `docs/WORKLIST.md` 中 `P07` 保持 `active`（原有优先级不变），`P10` 保持 `active`（P10.1/P10.2 离线验证已收口，待 P10.3 内网实测与 AKG 联合验收）。
- 本机联调实例 `20261213-tab-title`（`127.0.0.1:18001` / `18787`）与三区试用 `192.168.72.66:18007/18793`（`1.1.0-20261213-sanqu-trial-r2`）均保持原状态未动。
- 交付产物目录：`runtime/releases/bus-access-p10-v0.2.0/`（含 `bus-access-client-0.2.0.jar`、`bus-access-service-0.2.0.jar`、`sgai_bus_access_client-0.2.0-py3-none-any.whl`、`descriptors/`、`fixtures/`、`compatibility-matrix.json`、`INSTALL-AND-VERIFY.md`、`manifest.json`）。

## 验证与交接命令

```sh
make test-bus-access
make release-bus-access
.venv/bin/python -m pytest -q tests/test_national*.py tests/test_controlled_read.py tests/test_platform_execution.py
```

- 验收证据报告：[2026-12-14-bus-access-p10.md](../validation/2026-12-14-bus-access-p10.md)
- 后续外部门槛：
  1. 向 AKG 交付 `runtime/releases/bus-access-p10-v0.2.0/`（附 `manifest.json` SHA-256 与 `INSTALL-AND-VERIFY.md`），由 AKG 在空目录完成无原应用 JAR / 无 JDK 独立调用方验证。
  2. 具备内网授权与现场 SDK 后，使用 `BusAccessServer --mode sdk`（`ReflectionSdkInvoker`）执行 **P10.3** 同身份/同窗口原生直调对照并核准生产操作描述。
  3. **P07** 继续按 `docs/integration/Capstone数据网关接入与执行约定.md` 推进获准 Capstone 实例的自主拆解与独立复算。
