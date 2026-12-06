# Next-Session Handoff

> Updated: 2026-12-06 14:05. **国调总线全量业务、54 项指标台账与 66 三区试用真源实测已全面收口；内网服务总线及 63 新实例按用户指示继续暂缓。**

## TL;DR

- **代码与配置收口**：修复 `tests/test_execution_reliability.py` 死锁并将 `config/providers/epri-national-dispatch-bus.example.json` 升级至 `national-metric-defaults-example-v5`（33 条缺省映射，含抽蓄 `30022001`/`00002001` 双向有符号实证说明、直流输送能力 `00002005`、频率 `00001001`、断面限额/受阻与负荷管理/需求响应映射）[fa0ba5d]。`make test-fast`（246 项）、`test_national_*.py`（198 项）、pytest 国调/切片批跑（48 项）及容器构建期非可编辑 wheel `.venv/bin/python -I -m data_gateway.release_check` 全部通过。
- **`66:18007/18793` 升级与真源闭环**：已构建 `data-gateway-1.1.0-20261206-sanqu-trial-linux-amd64.tar.gz`（`source_sha256=d3b7a8eb1ca1babe814d834c92b94b9df9599e8bc048dd1d4c778de03a53268f`）并直接升级 `192.168.72.66:18007/18793`（实例 UUID 保持 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，对外 33 工具仅发布国调总线）。完成 `33aadec`（`SG_CON_SECTION_B` → `grid`）、v5 导航、新版切片视图 V2（`92c99aff6fd157de8bcaa30c12ccd4c1`）、`debug-source/v1` 分块读取与旧摘要拒绝、有界 1 日年度 CSV 交付（1,440 点/SHA256 校验）、调查绑定/日志跨工作空间隔离及达梦真库 `dmPython` 只读事务（`CODE:-6506`）与 V2 实测。
- **54 项核对台账回填**：已在 [指标核对台账](../integration/2026-12-02-capstone-metric-audit-checklist.md) 逐项回填 S01–S10 与 Q01–Q44 的国调实测表、指标码、实测计数/窗口或源端缺口，并给出可直接供 Capstone 复跑的省网负荷、抽蓄（正发电/负抽水）与迎峰度夏窗口。
- **范围边界确认**：按用户 2026-12-06 指示，Capstone 已全面升级，不再对三区研发（`66:18001/18787`）做升级/回退演练；因 `192.168.40.32:20880` 复测 `ConModel`/`OrgModel` RPC 仍 10–25 秒超时（`40.232:2030` 报 `spring/datasource ERROR`），继续暂缓 `epri-service-bus` 大体量补齐与 `192.168.72.63` 仅内网总线新实例部署。

## Next / Deferred Backlog

1. **待远端电科院内网服务总线恢复后**：在 `192.168.40.32:20880` 恢复响应时补齐 `epri-service-bus` 真实量测/模型取数、切片视图 V2 适配与 `192.168.72.63` 新端口独立网关实例部署。
2. **中长期代码评审遗留项**：Linux `dmPython` 语句级超时与只读连接池、三份数据库驱动抽取共享包、`slice_tools.py` 内部细分、44 个历史重导出 shim 下线、工作台前端 DOM 改造，以及主仓 `tests/` 历史 P07 前旧测试清理。
3. **Capstone 接入**：直接通过 `http://192.168.72.66:18007/mcp`（凭据见 `66` 上 `/opt/data-gateway/releases/sanqu-trial-18007-20261205/capstone-mcp-connection.json`）复跑台账中列出的省网负荷、抽蓄与度夏窗口。

## Ruled-out / Do not repeat

- 不要修改或重启 `192.168.72.66:18001/18787`、`18005` 或 `national-bus-sdk-bridge`；当前不要改动 `192.168.72.63`。
- 抽蓄功率（`30022001`/`00002001`）不要当作单纯正值发电读取：实测正值发电、负值抽水，独立抽水码 `42192001`/`13302001` 当前实时量测接口为空。

## References

- [66 三区试用发布记录](../releases/2026-12-05-sanqu-trial-18007.md)
- [指标核对台账（含 54 项逐项回填）](../integration/2026-12-02-capstone-metric-audit-checklist.md)
- [WORKLIST](../WORKLIST.md)
