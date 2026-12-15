# Live Session Checkpoint

> Updated: 2026-12-15 14:25（上海时间）。**Session remains active — not a final handoff.**

## TL;DR

- AKG 已完成本轮 **P10 联合复验**，独立业务程序（增强 GOAS“线路窗口返回记录数”调用链，移除原应用及厂商 JAR 后）经 Data Gateway MCP 自动委托调用的工程链路已打通：11 项交付物摘要一致、Python/Java 独立客户端各 3 回放 + 8 模拟通过、正常调用返回 5 条合成记录、越权与运行中撤权零新增源调用、66 留存两组 8 参数样本回放一致返回 0 条且 `completeness="unknown"`。
- 已按 AKG 反馈在 `192.168.72.66` 同级新增 `/opt/data-gateway/validation/p10.3-20261215-manifest-supplement/`（`0700`/`0600`）补充归档新版 `manifest.json`（SHA-256 `9ec7c9b0feee4b8e1347c7a808e41eb1e4c890ace6604ab0ae8079948c1e9323`），核验原目录 `/opt/data-gateway/validation/p10.3-20261215/` 内全部 11 份交付物 `11/11 MATCHED`，原始取证目录与首次预构建 `manifest.json`（`71508590...`）原样保留。
- 当前头号缺口为**非空真实业务样本**：操作描述继续保持 `synthetic`，待取得真实业务应用与非空窗口后，再推进原应用同窗对拍、盲测、授权审计等价验证、`maturity="production"` 冻结与 S07 签认；同时 **P07** Capstone 自主拆解与独立复算保持原有优先级独立推进。

## 当前状态

- `main` 最新业务提交 `a4eb69d`；托管工作包清单 `docs/WORKLIST.md` 中 `P07` 保持 `active`（原有优先级不变），`P10` 保持 `active`（工程链路联合复验打通，生产等值性及 S07 签认待非空真实业务样本）。
- 本机联调实例 `20261213-tab-title`（`127.0.0.1:18001` / `18787`）与 `192.168.72.66` 既有容器（`18001`/`18005`/`18007`/`national-bus-sdk-bridge`/AKG/Capstone）全程保持原状态未动。
- 最新发行产物摘要（`runtime/releases/bus-access-p10-v0.2.0/`，`manifest.json` SHA-256 `9ec7c9b0feee4b8e1347c7a808e41eb1e4c890ace6604ab0ae8079948c1e9323`）：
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
  1. **非空真实业务样本与生产操作描述冻结**：取得真实生效业务应用及非空对象/窗口后，核实量测点结构、`dataType`/`interval`/`timeSpace` 合法组合、窗口端点语义与异常映射，再将操作描述升级冻结至 `maturity="production"`（同时注意 AKG 本轮增强 GOAS 使用合成源码与实验适配器，任意业务 JAR 自动转写能力尚未验证）。
  2. **生产等值性与 S07 签认**：基于真实非空窗口与原应用完成同窗对拍、盲测、授权审计等价验证与 **S07 签认**。
  3. **P07 外部验收**：继续按 `docs/integration/Capstone数据网关接入与执行约定.md` 推进获准 Capstone 实例的自主拆解与独立复算。
