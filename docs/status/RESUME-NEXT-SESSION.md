# Live Session Checkpoint

> Updated: 2026-12-05 13:18. **国调总线工作已全面收口，内网服务总线及 63 按用户指示暂缓。**

## TL;DR

- 已补齐国调总线全链路实现：`metric_defaults` v4（23 条缺省映射）与 `省网负荷` 接入 `discover_national_bus`、`DynamicSlice` 国调 `电网` 后缀重试与 `kind="dictionary"`，以及切片视图 V2（`substation_jurisdiction`）原生接入 `query_national_model_records`；218 项 pytest 与 `release_check.check_resources()` 全部通过。
- 已构建并将 `192.168.72.66:18007/18793`（“三区试用”）升级至 `1.1.0-20261205-sanqu-trial-v2`（实例 UUID 保持 `c05b4dbd-3a0d-44a8-b0fe-b9f1cc510da6`，对外 33 工具），完成切片视图 V2、跨省/气象/模型切片视图、`DynamicSlice` 及 S01–S10 / Q01–Q44 抽蓄/电网发电/断面/直流/事件表的端到端真实国调取数验证；`18001/18787`、“18005” 及 `national-bus-sdk-bridge` 保持未动。
- 按用户 2026-12-05 指示，优先聚焦并已全面干净完成国调总线业务；`epri-service-bus` 大体量工作（远端 `192.168.40.32:20880` `ConModel`/`OrgModel` RPC 超时排查、生产与切片视图功能补齐）及 `192.168.72.63` 仅内网总线新实例部署记入待办、暂缓处理。

## Deferred / Next When Resuming Intranet Bus

1. 抽空排查并待远端电科院内网服务总线 `192.168.40.32:20880` 的 `ConModel` RPC 超时恢复后，在 66 上补齐 `epri-service-bus` 功能与真实取数台账回填。
2. 之后按已记录范围在 `192.168.72.63` 新建仅接入 `epri-service-bus` 的独立网关实例并完成上线验收。
3. Capstone 可直接通过 `/opt/data-gateway/releases/sanqu-trial-18007-20261205/capstone-mcp-connection.json`（或带 `debug_source_read` 的调试连接文件）连接 `http://192.168.72.66:18007/mcp` 使用国调总线全部能力。

## Ruled-out / Do not repeat

- 不要修改或重启 `192.168.72.66:18001/18787`（三区研发）、`18005` 或 `national-bus-sdk-bridge`，当前不要改动 `192.168.72.63`。
- 不要丢弃本地工作树未提交改动；它们已纳入 `1.1.0-20261205-sanqu-trial-v2` 构建快照。

## References

- [66 三区试用发布记录](../releases/2026-12-05-sanqu-trial-18007.md)
- [指标核对台账](../integration/2026-12-02-capstone-metric-audit-checklist.md)
- [WORKLIST](../WORKLIST.md)
