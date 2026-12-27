# Next-Session Handoff

> 更新于 2026-12-27 +08:00。基于 `main 4f71669`，最新网关实现 `272dfa7`。用 `git log -1 -- docs/status/RESUME-NEXT-SESSION.md` 定位本次交接。云端合成验证完成，未在内网部署。

## TL;DR

- 首读[组合工具、采样窗与内网复验](../validation/2026-12-27-sample-window.md)。与 [Capstone PR #867](https://github.com/uukuguy/capstone/pull/867)（实现 `981b5828d`）完成联调，见[消费侧回归](https://github.com/uukuguy/capstone/blob/1391a3da3ccc30d657b478e357e7775973e9c22d/docs/reviews/2026-12-27-research-recovery.md)。客户端和网关可独立回滚。先核对实例实际发布的 `companion_tools`，再看本地或量测时序是否满足 `sample_summary` 条件。默认生产工具集、示例工具集和站内定制工具集须分别核对。
- 云端常驻 MCP 的只读发布清单与本轮隔离模型实验均使用 `examples/synthetic/gateway.json`，量测关闭。常驻清单中 6 个 `synthetic-example` 工具提供样例，3 个 `grid-default` 工具支持目录与区域，另有 5 个基础工具。与内网实际提供方分开验收，先确认发布修订和来源范围。
- 精确检索未命中时同对象候选只供选口径。区分功率矩形估算与区间电量合计，检查并列最大值截断标识。新增 4 条定理、64 组判定、7 个错误变体。整套证明、两类 MCP 回放及 226 项离线检查通过，真实业务数据继续只在内网复验。

- `7363098` 后又修复了冷启动和快照身份，部署须取本文件最新提交。版本固定和未固定的合成快照均已用 MCP 对照。内网先核对 `instance-profile`、`directory-facts` 和授权工具回执的来源、业务版本、结构指纹。客户端的工具目录修订另记。
- [P07、P10](../WORKLIST.md) 继续 active。先看[新旧四组合与上线顺序](../validation/2026-12-27-p0-release.md)。开发实例先升级网关，再升级 Capstone。核对真实提交、实例身份、目录修订、授权工具、保护资源和日特征 v2，再从冲突项与半窗缺测开始验收。
- 发现按[gateway-navigation/1](../integration/2026-12-26-gateway-navigation-v1.md)签发经口径、来源和发布过滤的动作。混合批次只允许复核已解项，不能把目录建议当作覆盖。分页扣账、派发和写页分别有状态前置条件。未知调用先查原任务，禁止自动重发。
- [回源保护](../integration/2026-12-23-gateway-source-access-v1.md)在网关和新版客户端各自进程内有效。两独立网关进程对同一合成源的峰值仍是 2。多副本上线前需要同源限流或单活，P1 补共享预算和故障演练。
- 两个制包脚本均接入[发布门禁](../../tools/gateway_verification/README.md)。在构建机准备 Lean 4.36.0、Java、已校验的 TLC 1.8.0 JAR 与锁定的 Python 环境。另做跨仓回放需要 Node 和相邻 Capstone 检出。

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

## 留在内网的材料

实查 JSON、原始异常、历史回放和 `deliverables/2026-12-25-sanqu-r41b-handoff/` 留在原环境。完整 `make test-fast` 中依赖 `measure-switch-generator.json` 的测试须在内网验收。不要上传、伪造或强制跟踪这些材料。

交付清单、校验命令和原始验收范围见 `git show bcd7c95:docs/status/RESUME-NEXT-SESSION.md`。工作记录见[日志](JOURNAL.md)，交接方法见[索引](INDEX.md)。
