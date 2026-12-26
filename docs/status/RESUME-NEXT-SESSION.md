# Next-Session Handoff

> Updated: 2026-12-26 17:45 +08:00 · 核对基线 `main` / `bcd7c95`。本次仅更新研发指引和交接，未部署。

## TL;DR

- [P07、P10](../WORKLIST.md) 保持 active。继续研发时，先用两个进程复现同一来源的合计访问压力，按[回源保护协议](../integration/2026-12-23-gateway-source-access-v1.md)明确共享预算、取消和恢复条件。现有 `Gate` 只管单进程。
- 下一项是将 `make check-gateway-verification` 接入发布前检查。它目前是独立命令，接入后需验证失败能阻止发布。
- [日特征回执 v2](../../tools/gateway_verification/README.md) 与 Capstone `b678587ba` 的离线回放已通过。仍需核对其他客户端时间字段和内网真实会话。三区试用上次确认的网关为 `r41b`，未随源码更新。

## 离线复验

在仓库根目录运行。第三条使用相邻的 Capstone 检出，也可以通过 `CAPSTONE_ROOT` 指定路径。

```sh
make offline-check
uv run --locked --extra models python -m pytest -q tests/test_national_access_guard.py tests/test_national_daily_features.py
.venv/bin/python -c 'from tools.gateway_verification.check import replay; replay()'
```

本次离线回归 226 项通过，远端访问尝试为 0。回源保护和日特征 32 项通过。跨仓只验证回执投影，覆盖电网、缺日、有符号断面和无效时标，未运行完整发布门禁。形式化检查依赖 Lean、Java、TLC 和 Node，见[验证说明](../../tools/gateway_verification/README.md)。

## 接续原任务

- **客户端**。按[协作说明](../integration/2026-12-24-capstone-national-features-handoff.md)核对并列时刻、Unix 毫秒与 ISO 字段，分别记录网关和 Capstone 的验收结果。
- **实例升级**。上次交接记录本机联调 `18001/18787` 为 `r40`，三区试用 `18007` 为 `r41b`、工作台 `18793` 为 `r38`。先核验实际运行版本、挂载与[回退方案](../releases/2026-12-05-sanqu-trial-18007.md)，分实例安排升级。目录同步策略由管理入口维护，不写入 `gateway.national.json`。
- **算例与来源**。继续扩展 SGAI 历史等值算例时区分复算与真实工况。未获授权前不重试[受限接口](../reviews/2026-12-23-sanqu-national-access.md)，不重开专用月度工具。国调数据不得用达梦或演示参数补齐。

## 留在内网的材料

实查 JSON、原始异常、历史回放和 `deliverables/2026-12-25-sanqu-r41b-handoff/` 留在原环境。完整 `make test-fast` 中依赖 `measure-switch-generator.json` 的测试须在内网验收。不要上传、伪造或强制跟踪这些材料。

交付清单、校验命令和原始验收范围见 `git show bcd7c95:docs/status/RESUME-NEXT-SESSION.md`。工作记录见[日志](JOURNAL.md)，交接方法见[索引](INDEX.md)。
