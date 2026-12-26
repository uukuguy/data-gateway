# Next-Session Handoff

> Updated: 2026-12-26 16:45 end of session.

## TL;DR

- 三区 `r41b` 对外交付全部收口于本地目录 `deliverables/2026-12-25-sanqu-r41b-handoff/`（含 4 份双格式指南、11 张高清图、同主机共存部署套件与 158 MB 纯 `r41b` 完整仓库包）。
- 本地代码、测试、形式化验证、设计/集成文档及状态收口已分 3 次提交（`76e7e24`、`ff0a55c`、`1ba4211`）并推送至 `origin/main`，工作区干净。
- 下一轮首要任务：实施跨实例国调总线访问保护，并将 `make check-gateway-verification` 接入发布前强制门禁。

## 一、当前状态

- 项目：Data Gateway，分支 `main`，托管模式 `managed`（`docs/WORKLIST.md`）。
- 活动工作包：P07、P10（均保持 active）。
- Git 状态：`main` 与 `origin/main` 同步于 `1ba4211`，无未提交或未跟踪文件。
- 验证结果：133 个改动/新增文件敏感扫描 0 命中；`make check-gateway-verification` 通过（112 组判定、478 状态、13 变异、142 项测试、3 个子测试）；18 个修改与新增 pytest 模块 `171 passed, 4 skipped`。

## 二、部署环境

| 环境 | 当前部署版本 | 说明 |
|---|---|---|
| 本机联调 `18001` / `18787` | `r40` | 常驻运行，未改动 |
| 三区试用 `18007` | `r41b`（46 个工具） | 线上基线，已撤下专用月度工具 |
| 三区试用工作台 `18793` | `r38` | 与 `18007` 并行运行 |
| 形式化验证、回源保护与日特征 v2 | 本地源码 `76e7e24` | 已入库并离线验证，尚未部署 |

## 三、本轮交付内容

### 1. 代码、文档与状态入库（已推送 `origin/main`）

- `76e7e24`：国调电网算例（`SGAI-AH4`/`AH5`/`AH13` 共 70 个历史站级等值算例，pandapower 3.4.0 复算通过）、日特征回执 v2、单实例回源访问保护（`access_guard.py`）与形式化验证套件（`tools/gateway_verification/`）。
- `ff0a55c`：国调算例、特征值服务、回源保护、CASE/文件服务接入评估与品牌设计文档。
- `1ba4211`：同步更新 `INDEX.md`、`CURRENT-STATE.md`、`JOURNAL.md` 与交接文档。

### 2. 三区 `r41b` 离线交付包（本地保留，不入库 Git）

统一存放于 `deliverables/2026-12-25-sanqu-r41b-handoff/`（总计 172 MB，按 `.gitignore` 忽略）：

- 四份双格式指南（`.md` + `.docx`，共 11 张高清 PNG）：
  - `docs/整体讲解大纲与核心速览.{md,docx}`
  - `docs/业务数据网关架构设计与国调应用开发指南.{md,docx}`
  - `docs/三区试用数据网关工具集与工具详解.{md,docx}`（覆盖 46 个已发布 + 10 个默认关闭交付工具）
  - `docs/业务数据网关改造与部署支持指南.{md,docx}`
- 预配置同主机共存部署套件（`deploy/`）：端口 `18009`/`18795`/`19023`，项目 `data-gateway-supervision-18009`，含 `init-env.sh`、预编译 Java 8 `NationalBusReadBridge.class` 与运维/回滚脚本，不干扰线上 `18007`/`18793`/`19022`。
- 纯 `r41b` Git 仓库交付包：`data-gateway-sanqu-r41b-handoff.tar.gz`（158 MB）及 `.sha256`（独立解压回归 `124 passed, 1 skipped`）。

## 四、下一步工作（按优先级）

1. 实施跨实例国调总线访问保护，限制多进程或多实例合计回源压力。
2. 将 `make check-gateway-verification` 接入正式发布前强制门禁。
3. 完成日特征回执 v2 兼容性验收与 Capstone 协作交接。
4. 制定并执行本机联调 `18001` 与三区试用 `18007` 升级方案。
5. 扩展 SGAI 真实电网算例，跟进权威断面文件服务授权。

## 五、已排除路径（勿重复尝试）

- `gateway.national.json` 不支持 `directory_catalog` 配置键；目录同步策略保存在 SQLite `settings` 表，须通过 `/bus-catalog` 或 `POST /api/toolsets/manage` 配置。
- 禁止执行 `git add -f deliverables/`；`data-gateway-sanqu-r41b-handoff.tar.gz` 为 158 MB，超过 GitHub 单文件 100 MB 硬限制。
- 国调 `CalculateConMeasHis` 与 CASE/通用文件服务当前返回 `4005 No Auth`（注册中心 `NoNodeException`）；未获总线管理员授权前不得恢复探测或重开专用月度工具。
- 本地使用 `mmdc` 渲染 Mermaid 时，默认 Chromium 易超时；须通过 `puppeteer-config.json` 指定系统 Chrome 路径。

## 六、必须保留的约束

- 国调数据仅通过国调总线与 Atlas 获取，不借用达梦补充。
- 禁止使用演示参数填补真实电网算例。
- 谨慎访问生产量测；异常后不得自动重试或扩大查询范围。
- 单个指标异常不得否决其他有效指标；优先使用已验证预计算日特征表。
- Capstone 由其团队自行修改；网关仅提供契约与交接说明。
- 不将离线验证结果表述为生产部署结果。

## 七、恢复命令

```bash
git status -sb
git log --oneline -5
make check-gateway-verification
```

真实历史算例离线复验：

```bash
CHECK_PRIVATE_AH4=1 CHECK_PRIVATE_AH5=1 \
.venv/bin/python -m pytest -q \
tests/test_national_ah4.py \
tests/test_national_ah5.py
```

校验本地离线交付包：

```bash
(cd deliverables/2026-12-25-sanqu-r41b-handoff && shasum -a 256 -c data-gateway-sanqu-r41b-handoff.tar.gz.sha256)
```

## 八、关键文档

- [三区 `r41b` 完整交付目录](../../deliverables/2026-12-25-sanqu-r41b-handoff/README.md)（本地保留）
- [形式化验证设计及实施记录](../../tools/gateway_verification/README.md)
- [国调特征值服务核验](../integration/2026-12-24-national-precomputed-features.md)
- [Capstone 协作交接说明](../integration/2026-12-24-capstone-national-features-handoff.md)
- [三区试用部署及回滚记录](../releases/2026-12-05-sanqu-trial-18007.md)
- [国调总线访问核查](../reviews/2026-12-23-sanqu-national-access.md)
- [项目工作清单](../WORKLIST.md)
