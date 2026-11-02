# 初期演示模型交付与客户端计算验证

更新：2026-10-25 05:08。源拓扑为完整本地SQLite中的真实记录，电气/状态/工况包含明确演示假设。

结果：七范围×两格式14项HTTP MCP、华北两格式stdio均完成构建、分块下载、SHA256校验、原生SDK加载、非零负荷AC潮流及线性优化。求解在验证客户端执行，网关没有新增求解API。

共同版本：pandapower3.4.0、PyPSA1.3.0。因pandas2/3依赖冲突，两个独立锁定环境运行；没有强行混装或覆盖依赖。

| 范围 | 演示母线 | 线路 | 变压器支路（含人工星形臂） | 合成平衡源 | 两格式AC潮流/线性优化 |
|---|---:|---:|---:|---:|---|
| 国网范围 | 4688 | 3373 | 2861 | 63 | 通过 |
| 华北 | 1571 | 878 | 1147 | 13 | 通过 |
| 华东 | 998 | 893 | 563 | 8 | 通过 |
| 华中 | 643 | 569 | 297 | 5 | 通过 |
| 东北 | 491 | 325 | 320 | 4 | 通过 |
| 西北 | 3154 | 1577 | 2170 | 48 | 通过 |
| 西南 | 452 | 400 | 225 | 9 | 通过 |

## 明确边界

- 以上是显式demo_power_flow场景，不是真实运行潮流输入。power_flow_ready=true仅限该演示用途，同时demo_only=true、real_power_flow_ready=false。
- 设备状态、缺参数的支路、电压控制/工况、平衡电源、限额及成本的假设逐项保存在demo-assumptions.json。参数配置initial-demo-v2，源节点映射和完整源记录保留。
- 无支路的孤立源节点从数值演示模型中排除并逐项记录；没有按前N个节点裁剪。源拓扑与可选展示视图仍保留。
- 三绕组通过显式人工星形及演示臂参数表达，不冒称由实测参数推导。
- 当前验证是AC潮流及线性OPF（pandapower rundcopp、PyPSA optimize/HiGHS）。不声称AC OPF、安全约束、机组组合或实际经济调度已验证。
- 严格power_flow请求仍按真实输入缺口拒绝。源参数表读取路径已补齐，但本地缺表；一次达梦只读探测失败，未重复访问或冒称补导成功。

## 证据与复现

- report.json：七范围14项HTTP MCP交付、SHA256、版本、SDK与计算检查。
- stdio/report.json：华北两项stdio交付与计算。
- source-probe.json：一次远端失败探测，不含凭据。
- `uv run --extra models python scripts/validate_network_models.py --purpose demo_power_flow --output docs/validation/model-demo-2026-10-25`
- `uv run --extra models python -m unittest discover -s tests -q`：299项回归通过。

验证客户端下载后使用独立临时目录，不读取服务器产物路径。尚未在另一实体机执行，也不替代capstone自身的业务消费验收。新版双架构离线包未重建。
