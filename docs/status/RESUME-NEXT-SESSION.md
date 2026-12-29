# Next-Session Handoff

> 更新于 2026-12-27 +08:00。联调验收基线为本仓 `main 146c76e` 与 [Capstone `dev 1ea864bfa`](https://github.com/uukuguy/capstone/commit/1ea864bfa2b9e3107ec863b86fe9384c27513de9)。网关实现 `272dfa7`，实测版本 `067c9d6` 到 `146c76e` 仅更新文档。云端合成验证完成，内网尚未部署本轮版本。

## TL;DR

- 首读[组合工具、采样窗与内网复验](../validation/2026-12-27-sample-window.md)。[Capstone PR #867](https://github.com/uukuguy/capstone/pull/867) 已合入 `dev`，见[消费侧回归及复验步骤](https://github.com/uukuguy/capstone/blob/1ea864bfa2b9e3107ec863b86fe9384c27513de9/docs/reviews/2026-12-27-research-recovery.md)。先升级网关，分别核对生产、示例和站内定制工具集实际发布的 `companion_tools`。用获准的小时间窗验证单点读数，再对照连续时序和缺测时序的 `sample_summary` 准入与回源次数。来源不符、峰值不符或缺测却产生整窗结论时暂停升级，保留现场。客户端和网关可独立回滚。
- 云端常驻 MCP 的只读发布清单与本轮隔离模型实验均使用 `examples/synthetic/gateway.json`，量测关闭。常驻清单中 6 个 `synthetic-example` 工具提供样例，3 个 `grid-default` 工具支持目录与区域，另有 5 个基础工具。与内网实际提供方分开验收，先确认发布修订和来源范围。
- 精确检索未命中时同对象候选只供选口径。区分功率矩形估算与区间电量合计，检查并列最大值截断标识。新增 4 条定理、64 组判定、7 个错误变体。整套证明、两类 MCP 回放及 226 项离线检查通过，真实业务数据继续只在内网复验。

- 冷启动和快照身份修复已包含在上述基线。版本固定和未固定的合成快照均已用 MCP 对照。内网先核对 `instance-profile`、`directory-facts` 和授权工具回执的来源、业务版本、结构指纹。客户端的工具目录修订另记。
- [P07、P10](../WORKLIST.md) 继续 active。先看[新旧四组合与上线顺序](../validation/2026-12-27-p0-release.md)。开发实例先升级网关，再升级 Capstone。核对真实提交、实例身份、目录修订、授权工具、保护资源和日特征 v2，再从冲突项与半窗缺测开始验收。
- 发现按[gateway-navigation/1](../integration/2026-12-26-gateway-navigation-v1.md)签发经口径、来源和发布过滤的动作。混合批次只允许复核已解项，不能把目录建议当作覆盖。分页扣账、派发和写页分别有状态前置条件。未知调用先查原任务，禁止自动重发。
- [回源保护](../integration/2026-12-23-gateway-source-access-v1.md)在网关和新版客户端各自进程内有效。两独立网关进程对同一合成源的峰值仍是 2。多副本上线前需要同源限流或单活，P1 补共享预算和故障演练。
- 两个制包脚本均接入[发布门禁](../../tools/gateway_verification/README.md)。在构建机准备 Lean 4.36.0、Java、已校验的 TLC 1.8.0 JAR 与锁定的 Python 环境。另做跨仓回放需要 Node 和相邻 Capstone 检出。

## 并行任务 (project-handoff)

### dameng-p0 · 待接手

- 进展 达梦 `grid-default` P0-P2 适配已提交为 `2ace967`（前序评审修复 `b565c2a`，均未推送）并完成 `192.168.72.63:18001/18787` 升级与线上脱敏实测：镜像 `data-gateway:1.1.0-20261229-dameng-adaptation-r43`（`source_sha256=828c790609b0a986b350542ee52e8bce930d4ccbe8811b8019b6061c1d4c4aaa`），镜像内 `release_check` 与 `--network none` `active.json.base` 预检通过。
- 63 实测通过：`instance_id=714e7a93-2670-4e27-b729-32834a5e0dee`、`environment.id=remote_integration`；`74` 工具仅发布 `grid-default`；`instance-profile/v1`（4,637B，12 域，7 单位约定）、`directory-facts/v1`（18 类对象，6 时序映射，指纹一致）、`source-access/v1`（双通道 `catalog/series`，33 受保护工具，`3/300s` 熔断）、`debug-source/v1`（29 分块，`3,779,165B`）及 3 次只读达梦探针（`search_data_catalog`/`find_business_objects` 含 `gateway-navigation/1`，`search_gateway_dictionary` 含达梦导航）全部 `ok`。回滚文件 `.env.before-20261229-r43` 与 `compose.before-20261229-r43.yaml`；共存容器未动。
- 边界：本地 3 个提交未推送；`66:18007` 与本机 `18001` 仍为 `r42`；达梦实库只做脱敏结构/导航探针，未写业务值；`192.168.40.32:20880` 仍超时下线。

## 离线复验

```sh
uv sync --locked --extra models
make offline-check
make check-gateway-verification CAPSTONE_ROOT=../capstone
(cd ../capstone && make check-gateway-handoff DATA_GATEWAY_ROOT=../data-gateway)
```

[上一轮 P0 结果](../validation/2026-12-27-p0-release.md)与[本轮验证范围](../validation/2026-12-27-sample-window.md)分别记账。内网真实模型、达梦快照、总线性能和实例切换仍待实测。

## 接续原任务

- **客户端**。按[协作说明](../integration/2026-12-24-capstone-national-features-handoff.md)核对并列时刻、Unix 毫秒与 ISO 字段，分别记录网关和 Capstone 的验收结果。
- **实例升级**。上次交接记录本机联调 `18001/18787` 为 `r40`，三区试用 `18007` 为 `r41b`、工作台 `18793` 为 `r38`。先核验实际运行版本、挂载与[回退方案](../releases/2026-12-05-sanqu-trial-18007.md)，分实例安排升级。目录同步策略由管理入口维护，不写入 `gateway.national.json`。
- **算例与来源**。继续扩展 SGAI 历史等值算例时区分复算与真实工况。未获授权前不重试[受限接口](../reviews/2026-12-23-sanqu-national-access.md)，不重开专用月度工具。国调数据不得用达梦或演示参数补齐。
- **本机 DSH 联调（2026-12-28）**。本机 DSH profile `dsh-tui` 已安装并启用“本机联调”MCP：服务名 `local_integration`，地址 `127.0.0.1:18001/mcp`，按需加载工具；已验证握手、工具加载、`check_gateway_contract` 调用和资源列表（未改仓库源码，实际查询数据未写入交接）。插件源在 `runtime/dsh-local-integration-mcp`（被 git 忽略，含本机令牌，勿提交）。继续在 DSH 调试前，先确认 `18001` 实例存活，再调用 `mcp__local_integration__load_tools`。

## 留在内网的材料

实查 JSON、原始异常、历史回放和 `deliverables/2026-12-25-sanqu-r41b-handoff/` 留在原环境。完整 `make test-fast` 中依赖 `measure-switch-generator.json` 的测试须在内网验收。不要上传、伪造或强制跟踪这些材料。`runtime/dsh-local-integration-mcp` 和 DSH profile 配置也只留本机。

交付清单、校验命令和原始验收范围见 `git show bcd7c95:docs/status/RESUME-NEXT-SESSION.md`。工作记录见[日志](JOURNAL.md)，交接方法见[索引](INDEX.md)。
