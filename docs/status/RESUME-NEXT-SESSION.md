# Live Session Checkpoint

> Updated: 2026-12-14 20:45（上海时间）。**Session remains active — not a final handoff.**

## TL;DR

- 已补齐 [P10 总线访问服务需求 v0.2](../integration/2026-12-14-bus-access-service-v0.2.md) 中全部离线可完成项（提交 `5dac501`、`10f676a`）：网关主进程准入检查与 MCP 自动短期委托签发、`ReflectionSdkInvoker` 异步限时/字符串无损解析/错误映射、Java 与 Python 全量边界对拍，以及真实进程级部署/不兼容冻结/回退演练。
- 发行包 `runtime/releases/bus-access-p10-v0.2.0/` 已重建并通过空目录隔离验证（`make release-bus-access`：`source_call_count == 4`；`make test-bus-access`：13 项通过；既有 `test_national*.py` + `test_controlled_read.py` + `test_platform_execution.py` + `test_publication_transaction.py`：272 项与 19 子测试通过）。
- 下一步：可向 AKG 交付 `bus-access-p10-v0.2.0` 与更新后的 SHA-256 清单；剩余仅两个外部依赖门槛——**P10.3**（内网现场获准 SDK 原生直调对照）与 **AKG 联合验收**，以及 **P07** Capstone 获准实例验收。

## 当前状态

- `main` 最新业务提交 `10f676a`；托管工作包清单 `docs/WORKLIST.md` 中 `P07` 保持 `active`（原有优先级不变），`P10` 保持 `active`（P10.1/P10.2 离线交付及网关链路全部收口，待 P10.3 内网实测与 AKG 联合验收）。
- 本机联调实例 `20261213-tab-title`（`127.0.0.1:18001` / `18787`）与三区试用 `192.168.72.66:18007/18793`（`1.1.0-20261213-sanqu-trial-r2`）均保持原状态未动。
- 最新发行产物摘要（`runtime/releases/bus-access-p10-v0.2.0/`）：
  - `artifacts/bus-access-client-0.2.0.jar`：36,562 B，SHA-256 `693c7ea23e8b0af7c06226571f8312af9843ac67fb059090c66e7f1a0a8e7284`
  - `artifacts/bus-access-service-0.2.0.jar`：75,456 B，SHA-256 `1edaccc08ac1abf7303b16c09db30ec8101ee25ca96277ef3cd2018c61d490ae`
  - `artifacts/sgai_bus_access_client-0.2.0-py3-none-any.whl`：14,980 B，SHA-256 `4ee13601512556488be335f835d0103ea85a05f69e5d9652f7ab204c98669426`

## 验证与交接命令

```sh
make test-bus-access
make release-bus-access
.venv/bin/python -m pytest -q tests/test_national*.py tests/test_controlled_read.py tests/test_platform_execution.py tests/test_publication_transaction.py
```

- 验收证据报告：[2026-12-14-bus-access-p10.md](../validation/2026-12-14-bus-access-p10.md)
- 后续外部门槛：
  1. 向 AKG 交付 `runtime/releases/bus-access-p10-v0.2.0/`（附最新 `manifest.json` SHA-256 与 `INSTALL-AND-VERIFY.md`），由 AKG 在空目录完成无原应用 JAR / 无 JDK 独立调用方验证与联合对拍。
  2. 具备内网授权与现场 SDK 后，使用 `BusAccessServer --mode sdk`（`ReflectionSdkInvoker`）执行 **P10.3** 同身份/同窗口原生直调对照并核准生产操作描述。
  3. **P07** 继续按 `docs/integration/Capstone数据网关接入与执行约定.md` 推进获准 Capstone 实例的自主拆解与独立复算。
