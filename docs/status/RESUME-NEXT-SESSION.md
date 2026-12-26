# Next-Session Handoff

> Updated: 2026-12-26 16:42

## 一、当前状态

- 项目：Data Gateway，分支 `main`，托管模式 `managed`。
- 活动工作包：P07、P10（均保持 active）。
- 当前重点：国调真实数据服务、SGAI 电网算例、网关形式化验证与三区 `r41b` 对外交付。
- Git 提交状态：代码与验证提交 `76e7e24`、文档与品牌资产提交 `ff0a55c`、状态收口提交随本文件同步推送至 `origin/main`。
- 敏感扫描与测试：133 个改动/新增文件正则扫描 0 命中；`make check-gateway-verification` 通过；18 个修改及新增测试模块 `171 passed, 4 skipped`。

## 二、部署环境

| 环境 | 当前部署版本 |
|---|---|
| 本机联调 `18001` | `r40` |
| 三区试用 `18007` | `r41b`，46 个工具 |
| 三区试用工作台 `18793` | `r38` |
| 本地形式化验证、回源保护与日特征 v2 | 本地源码（已提交 `76e7e24`），尚未部署 |

## 三、本轮收口完成项

### 三区 `r41b` 离线交付包（本地保留，未入库 Git）

所有交付物统一收口于单一目录 `deliverables/2026-12-25-sanqu-r41b-handoff/`（因 `.gitignore` 忽略 `/deliverables/` 且仓库归档包为 158 MB、超过 GitHub 单文件 100 MB 限制，保留在本地供离线交接）：

- **四份双格式指南**（Markdown + Word，共 11 张高清 PNG 配图）：
  - `docs/整体讲解大纲与核心速览.{md,docx}`
  - `docs/业务数据网关架构设计与国调应用开发指南.{md,docx}`
  - `docs/三区试用数据网关工具集与工具详解.{md,docx}`（覆盖 46 个已发布 + 10 个按需交付工具）
  - `docs/业务数据网关改造与部署支持指南.{md,docx}`
- **预配置同主机共存部署套件**（`deploy/`）：
  - 独立分配端口 `18009`（MCP）/ `18795`（工作台）/ `19023`（桥接），项目名 `data-gateway-supervision-18009`，不干扰既有 `18007`/`18793`/`19022`。
  - 含 `init-env.sh`、预编译 Java 8 `bridge-classes/NationalBusReadBridge.class`、`compose.yaml`、`compose.bridge.yaml`、`config/gateway.national.json` 与运维/回滚脚本。
- **纯 `r41b` 完整 Git 仓库交付包**：
  - `data-gateway-sanqu-r41b-handoff.tar.gz`（158 MB）及 `.sha256`（独立解压回归 `124 passed, 1 skipped`）。

### 既有技术基线（已随 `76e7e24`、`ff0a55c` 入库）

- **国调特征值服务**：已验证电网、电厂、交流线路、输电断面四类日特征表；专用月度接口返回 `4005 No Auth`，`r41b` 已撤下月度工具；本地回执 v2 支持指标级质量判断与独立工况候选。
- **SGAI 电网算例**：`SGAI-AH4`（60）、`SGAI-AH5`（5）、`SGAI-AH13`（5）共 70 个历史站级等值算例通过本地 pandapower 3.4.0 复算。
- **形式化验证**：Lean 4 + TLA+ + 回归测试覆盖数据质量与候选工况 80 组、SGAI 计算资格 32 组、总线访问保护 359 状态、长任务 89 状态、发布事务 20 状态、实例切换 10 状态；捕获 13 类注入变异，修复取消派发竞态、异常恢复、发布回滚与配置指纹一致性问题。

## 四、下一步工作

1. **优先实施跨实例国调总线访问保护**，防止多进程或多实例并发叠加访问压力。
2. 将 `make check-gateway-verification` 接入正式发布前强制门禁。
3. 完成日特征回执 v2 兼容性验收与 Capstone 协作交接。
4. 整理升级计划，将最新验证与修复部署至本机联调 `18001` 与三区试用 `18007`。
5. 持续扩展 SGAI 真实电网算例，跟进权威断面文件服务授权。

## 五、必须保留的约束

- 国调数据仅通过国调总线与 Atlas 获取，不借用达梦补充。
- 禁止使用演示参数填补真实电网算例。
- 谨慎访问生产量测；异常后不得自动重试或扩大查询范围。
- 单个指标异常不得否决其他有效指标。
- 优先使用已验证的预计算特征值表。
- Capstone 由其团队自行修改；网关负责契约与交接说明。
- 不将离线验证结果表述为生产部署结果。
- 禁止执行 `git add -f deliverables/`。

## 六、恢复命令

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

## 七、关键文档

- [三区 `r41b` 完整交付目录](../../deliverables/2026-12-25-sanqu-r41b-handoff/README.md)（本地保留）
- [形式化验证设计及实施记录](../../tools/gateway_verification/README.md)
- [国调特征值服务核验](../integration/2026-12-24-national-precomputed-features.md)
- [Capstone 协作交接说明](../integration/2026-12-24-capstone-national-features-handoff.md)
- [三区试用部署及回滚记录](../releases/2026-12-05-sanqu-trial-18007.md)
- [国调总线访问核查](../reviews/2026-12-23-sanqu-national-access.md)
- [项目工作清单](../WORKLIST.md)
