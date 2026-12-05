# Capstone 切片视图时间窗契约

本机联调发布为 `20261127-slice-window-contract-v1`，MCP 发布修订为 `942fa3c031167e5c327b3b40bfd42443a7e5bd1b810c9c5bd9fd193ca6928d7c`。端点为原联调连接。北京发电有功视图的时间窗修订为 `b5c518ba7ff49ee5ee893f4f490bf075a68921e82acd2d6afee99f4140aa6f0c`。

## 派发前校验

量测视图要求明确时区，结构化国调时间窗也要求偏移。普通数据库记录视图仍能接受源库本地日期。通用 `run_slice_view.inputSchema` 支持无时间窗、源库本地时间和原引用续页。视图约束从 `describe_slice_view.data.window_contract` 读取。

1. 用 `operation=run_slice_view` 和 `selector.parameter=slice_view_id`、`selector.value` 绑定当前视图。缓存按实例、授权范围、MCP 发布修订、视图 ID 与 `window_contract.revision` 隔离。
2. 普通调用以 `data.call_schema` 校验完整参数。量测视图的起止字段包含可执行的正则约束，接受 `Z` 或数字偏移。缺任意一端的偏移都拒绝。现有分页字段限制也在此 Schema 中。
3. 收到网关的 `next_page` 时，使用原动作及对应视图的 `continuation_schema`。该分支只接受视图 ID 和原引用。时间窗语法不应用于续页参数。
4. 跨字段比较由网关执行。带合法偏移但结束早于开始的输入通过字符串 Schema，调用北京量测视图时返回 `invalid_metric_slice`。区间为左闭右开。

实际 HTTP 已验证合法偏移查询成功、两种缺偏移输入在 JSON Schema 校验失败、北京视图拒绝 `page_size`、反向窗口执行拒绝，以及原记录续页成功。合成样例的 ID 用于离线校验时替换相应 Schema 的 `const`。在联调环境执行时使用真实视图 ID 及网关原样给出的续页动作。

[精确 Schema 与合成样例](2026-11-27-slice-view-window-contract.json)
