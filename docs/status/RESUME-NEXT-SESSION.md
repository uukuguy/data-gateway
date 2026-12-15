# Next-Session Handoff

> Updated: 2026-12-15 14:57 end of session.

## TL;DR

- P10（国调总线访问服务与双语言客户端）已完成 P10.1 离线契约、P10.2 隔离治理与网关自动委托闭环、P10.3 内网 `192.168.72.66` 现场 SDK 直调对照，并由 AKG 完成去原应用/厂商 JAR 的合成工程链路联合复验（MCP 自动委托与越权/撤权阻断打通）。
- 全量网关回归验证无回退通过后，已更新部署最新版本至**本机联调**（`20261215-p10-bus-access`，91 工具）与**三区试用**（`1.1.0-20261215-sanqu-trial`，39 工具），所有提交已推送至 `origin/main`（`78cf07f`）。
- 下一阶段首要动作：等待并获取 AKG 目标生效业务应用的**非空真实业务样本与窗口**，冻结 `maturity="production"` 操作描述并推进原应用同窗对拍、盲测、授权审计等价与 **S07 签认**；同时按原优先级继续推进 **P07** Capstone 自主拆解与独立复算外部验收。

## Where things stand

- **Git 与工作区**：`main` 与 `origin/main` 同步在 `78cf07feb20ad3d4e312bba9a3b4ed8a29c9befa`，工作区干净（零未提交、零未推送改动）。
- **托管工作包（`docs/WORKLIST.md`）**：
  - `P07`：`active`（原有优先级不变，待 Capstone 获准实例自主拆解与独立复算外部验收）。
  - `P10`：`active`（P10.1/P10.2/P10.3 与 AKG 合成工程链路联合复验已收口，操作描述保持 `synthetic`，生产等值性与 S07 签认待非空真实业务样本）。
- **最新实测数据**：
  - `make test-fast`：`epri-service-bus` 137 passed（18 subtests）、`grid-database` 11 passed、`epri-catalog-mcp` 47 tests OK、`epri-query-mcp` 95 tests OK、核心及国调/切片等 657 passed（64 subtests）。
  - `make test-bus-access`：13 passed；`make test-wheel`：3 份 locked wheel 隔离验真通过；`make offline-check`：224 tests OK（`remote_network_attempts=0`）。
  - `192.168.72.66` P10.3 三方对拍（原生 Java 直调 vs `BusAccessServer --mode sdk` Java/Python 客户端）：Case A（`SG_DEV_ACLINE_B` / `00002001`）与 Case B（未映射反例 `99999999`）双端规范载荷 SHA-256 完全一致，均为 `ok_empty` / `completeness="unknown"`；`audit.jsonl` 4 条调用零凭据/零载荷泄露。
- **运行实例状态**：
  - **本机联调**（`127.0.0.1:18001` / `18787`，UUID `3db5bb96-2c27-4d97-8584-346bc4a18656`）：运行 `20261215-p10-bus-access`（`source_sha256=f9d961ca737f9f10801a2ad20930cf9e81e0f4b4b7eabe3f0322230744ae1053`、`source_revision=86d9c472e8b7`），91 工具、`18021`/`18023` 正常，自动备份目录 `runtime/integration/service/update-backups/config-1797317150044338000`。
  - **三区试用**（`192.168.72.66:18007` / `18793`，UUID `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`）：运行 `1.1.0-20261215-sanqu-trial`（镜像 ID `sha256:7b86f2e0cfbf2c6a853683c6f701646600603b33793fdf38a5aeff2e43a5a8fc`、`source_sha256=40841886b17604562d2c1576be43547a32c071f06585f756172f8ad7c6708acb`），双容器 healthy、39 工具、`debug-source/v1/.../manifest`（25 分块）通过；回退点 `compose.before-20261215-sanqu-trial.yaml` 与 `state-backup-20261215.tar.gz`。
  - **未改动既有服务**：`192.168.72.66` 的 `18001`/`18787`（三区研发）、`18005`、`national-bus-sdk-bridge`、`akg-*`、`capstone-*` 均保持原样运行。

## What this session delivered

- `5dac501` / `7552187`：实现 P10.1 离线契约与 P10.2 隔离治理（`services/national-bus-access/` 纯 JDK 8 客户端/服务核心、纯 Python 3.12 wheel、操作描述与合成夹具、`src/data_gateway/bus_access_delegation.py`、`scripts/build_bus_access_release.py`、`docs/validation/2026-12-14-bus-access-p10.md`）。
- `10f676a` / `ad44781`：补齐网关主进程准入与自动委托链路（`src/data_gateway/bus_access_binding.py` 及 `controlled_read.py` / `read_admission.py` / `toolset_runtime.py` / `server.py`）、`ReflectionSdkInvoker` 限时解析与合成 `fake-sdk.jar` 端到端测试、Java 6 项边界对拍及进程级部署/冻结/回退脚本（`scripts/bus_access_lifecycle.py`）。
- `a4eb69d` / `81cbe6b`：完成 `192.168.72.66` 现场 SDK 签名核查与 `ReflectionSdkInvoker` 两处真实适配（Fastjson 非严格对象键回退解析、`ServiceResponse.getErr_info()` 冒号前缀错误码 `4004` 与内层非 `200` `code` 拦截），产出脱敏报告 `docs/validation/2026-12-15-bus-access-p10-3-intranet.md`，重建 `runtime/releases/bus-access-p10-v0.2.0/`（client JAR `75b0db59...`、service JAR `b3ff007d...`、Python wheel `4ee13601...`）。
- `98abc61`：登记 AKG P10 联合复验结论（增强 GOAS 链路打通，保留生产等值性与自动转写边界），并在 `192.168.72.66:/opt/data-gateway/validation/p10.3-20261215-manifest-supplement/` 补充归档新版 `manifest.json`（SHA-256 `9ec7c9b0...`，核对原取证目录 11/11 文件一致且原目录未改）。
- `78cf07f`：完成全量回归无回退验证、本机联调与三区试用升级验收，更新 `docs/releases/2026-12-05-sanqu-trial-18007.md` 与 `docs/status/` 并推送 `origin/main`。

## Next steps (immediate, action-level)

1. **推进 P10 非空生产样本与描述冻结**：取得 AKG 目标生效业务应用与有历史数据的对象/窗口样本后，在 `192.168.72.66` 使用 `BusAccessServer --mode sdk` 执行同身份/同窗口非空直调对拍，核准量测点结构、端点语义、`dataType`/`interval`/`timeSpace` 组合及现场错误映射，再冻结 `maturity="production"` 操作描述。
2. **配合 AKG 完成生产等值性与 S07 签认**：在真实非空样本基础上完成原应用同窗对拍、盲测与授权审计等价验收。
3. **推进 P07 Capstone 外部验收**：按 `docs/integration/Capstone数据网关接入与执行约定.md` 在获准实例（本机联调 `127.0.0.1:18001` 或三区试用 `192.168.72.66:18007`）开展 Capstone 自主拆解与独立复算验收。

## Don't go down these paths again (ruled out)

- **不要假设现场 `ServiceResponse` 存在 `getRet_code()` 或严格 JSON `ret_body`**：实测 `66` 现场 `ServiceResponse` 仅暴露 `isIs_success()` / `getRet_body()` / `getErr_info()`，`ret_body` 含 Fastjson 非严格嵌套对象键，错误码位于 `getErr_info()` 冒号前缀（如 `4004:`）。
- **不要以当前 `SG_DEV_ACLINE_B` 空集窗口冻结生产操作描述**：空集返回且顶层仅有 `result`/`code`/`message` 无完整度信号，必须保持 `completeness="unknown"` 与 `maturity="synthetic"`，不能据此推断非空点结构或端点语义。
- **不要修改 `66` 原始取证目录 `/opt/data-gateway/validation/p10.3-20261215/` 或 `66` 既有运行容器**：原始取证目录已冻结，新版清单补充归档位于同级 `p10.3-20261215-manifest-supplement/`；旧 `/call` 与 `18001`/`18005`/`national-bus-sdk-bridge` 禁止触碰。
- **在 `66` 上操作 Compose 需使用 `docker-compose`（而非 `docker compose`），备份运行中状态卷使用 `tar --warning=no-file-changed`**，避免 `monitor.sqlite` 活跃写入导致退出码 1。
- **`Makefile` 的 `test-bus-access` 不可复用加载 `scripts.gateway_test_gate` 的 `ROOT_TEST`**，否则会因缺少核心测试集报错；需直接调用 `uv run --locked python -m pytest -q`。

## Ready-to-paste commands / configs

```sh
# 1. 本地核心回归与 P10 验证
make test-fast
make test-bus-access
make test-wheel
make offline-check

# 2. 重建并隔离验收 P10 发行包（输出至 runtime/releases/bus-access-p10-v0.2.0/）
make release-bus-access

# 3. 核查本机联调与三区试用健康状态
curl -fsS http://127.0.0.1:18001/health && curl -fsS http://127.0.0.1:18787/api/config
ssh root@192.168.72.66 'curl -fsS http://127.0.0.1:18007/health && curl -fsS http://127.0.0.1:18793/api/config'
```

- 现场 P10.3 原始取证目录（`66`，`0700`/`0600`）：`/opt/data-gateway/validation/p10.3-20261215/`
- 现场新版清单补充归档（`66`，`0700`/`0600`）：`/opt/data-gateway/validation/p10.3-20261215-manifest-supplement/`（`manifest.json` SHA-256：`9ec7c9b0feee4b8e1347c7a808e41eb1e4c890ace6604ab0ae8079948c1e9323`）
- 三区试用部署与回退目录（`66`）：`/opt/data-gateway/releases/sanqu-trial-18007-20261205/`（回退点 `compose.before-20261215-sanqu-trial.yaml`）
