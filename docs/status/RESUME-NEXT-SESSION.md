# Live Session Checkpoint

> Updated: 2026-12-15 14:55（上海时间）。**Session remains active — not a final handoff.**

## TL;DR

- 已完成全量回归无回退验证并更新部署最新代码至**本地联调**与**三区试用**，即将提交发布记录并推送 `origin/main`：
  - **回归验证**：`make test-fast`（`epri-service-bus` 137 项 / 18 子测试、`grid-database` 11 项、`epri-catalog-mcp` 47 项、`epri-query-mcp` 95 项、核心及国调/切片等 657 项 / 64 子测试）、`make test-bus-access`（13 项）、`make test-wheel`（三份 locked wheel 隔离验真）与 `make offline-check`（224 项，`remote_network_attempts=0`）全部通过。
  - **本地联调**（`127.0.0.1:18001` / `18787`，实例 `3db5bb96-2c27-4d97-8584-346bc4a18656`）：已通过 `config-deploy` 升级至 `20261215-p10-bus-access`（`source_sha256=f9d961ca737f9f10801a2ad20930cf9e81e0f4b4b7eabe3f0322230744ae1053`，`source_revision=86d9c472e8b7`），策略保留、91 工具 MCP 与页签 `<title>业务数据网关 · 本机联调</title>` 验证通过，`18021`/`18023` 未受影响。
  - **三区试用**（`192.168.72.66:18007` / `18793`，实例 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`）：已升级至 `linux/amd64` 标准离线包 `1.1.0-20261215-sanqu-trial`（镜像 ID `sha256:7b86f2e0cfbf2c6a853683c6f701646600603b33793fdf38a5aeff2e43a5a8fc`，`source_sha256=40841886b17604562d2c1576be43547a32c071f06585f756172f8ad7c6708acb`，`source_revision=86d9c472e8b7`），双容器 healthy，39 工具 MCP、`/monitor`、页签 `<title>业务数据网关 · 三区试用</title>` 与 `debug-source/v1/.../manifest`（25 分块）验证通过；既有 `18001`/`18005`/`national-bus-sdk-bridge`/`akg-*`/`capstone-*` 保持未动。

## 当前状态

- `main` 最新业务提交 `a4eb69d`、AKG 联合复验归档 `98abc61`；托管工作包清单 `docs/WORKLIST.md` 中 `P07` 保持 `active`（原有优先级不变），`P10` 保持 `active`（工程链路联合复验打通，生产等值性及 S07 签认待非空真实业务样本）。
- 66 现场原始取证目录 `/opt/data-gateway/validation/p10.3-20261215/` 保持原样未动，同级 `/opt/data-gateway/validation/p10.3-20261215-manifest-supplement/` 补充归档新版 `manifest.json`（SHA-256 `9ec7c9b0feee4b8e1347c7a808e41eb1e4c890ace6604ab0ae8079948c1e9323`，11/11 一致）。
- 最新 `bus-access-p10-v0.2.0` 发行产物摘要：
  - `artifacts/bus-access-client-0.2.0.jar`：36,562 B，SHA-256 `75b0db59b95a5893d802347b0a65e3ba79eef885333f6de668ffaa0086e4cc89`
  - `artifacts/bus-access-service-0.2.0.jar`：76,474 B，SHA-256 `b3ff007d1b8d6bd0403134984b988538fcbd4f68032b2cfbcbffce95a3490366`
  - `artifacts/sgai_bus_access_client-0.2.0-py3-none-any.whl`：14,980 B，SHA-256 `4ee13601512556488be335f835d0103ea85a05f69e5d9652f7ab204c98669426`

## 后续外部门槛

1. **P10 生产等值性与 S07 签认**：取得真实生效业务应用及非空对象/窗口后，核实量测点结构、`dataType`/`interval`/`timeSpace` 合法组合与异常映射，执行原应用同窗对拍、盲测、授权审计等价验证、`maturity="production"` 描述冻结与 S07 签认。
2. **P07 外部验收**：继续按 `docs/integration/Capstone数据网关接入与执行约定.md` 推进获准 Capstone 实例的自主拆解与独立复算。
