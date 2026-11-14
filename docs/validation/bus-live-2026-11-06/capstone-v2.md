# Capstone 总线跨窗口验收 v2

结果：部分验证，端到端未通过。66 网关镜像为 `data-gateway:0.1.0-20261106-bus-cleanup-91091daa94cb-amd64`。以既有成功 probe 的准确请求构造相邻两个 15 分钟窗口，在内网提交真实 enterprise-research 任务 `thr_d5dca32ed88ffb3496cb` / `attempt_1b021c530aaf472d`，未修改全局配置。

智能体通过 `data_gateway_` 包装器读取四个不同工具契约，均选择 `epri-service-bus` 并返回 ok；经 `agent_tools_execute` 执行两次 prepare、两次 fetch、两次 read。两次 fetch 均返回 partial，分别 15 行且 metadata 标记 complete；两次 read 返回 ok。这证明真实任务到达了总线并读取两个窗口，但不等于完整验收：未观察到 compare 或持久化简报。

终态为 `attempt_cancelled`。客户端监控到 18 个工具启动事件超过 16 而停止，事件中既计入三次 `agent_tools_execute` 外层调用，也计入其嵌套工具；批量事件使监控越过阈值后才停止。这是验收监控计数口径导致提前取消，并非模型或总线失败。15 分钟及调用数是客户端观察约束，不是模型强制配额。此前将观察窗口延长，因为四次契约查询分别针对不同工具且均成功。

私有请求、事件和取消回执保留在 66 的 `/var/lib/data-gateway/bus-live-20261106/capstone-v2/`，包含业务标识，不应外传。当前 general-pi 注册表仅有一个选中的网关连接 66:18001，未登记独立目录 18021 或 query 18023，因此不能声称这两个端点已作为并行 MCP 入口接入此 Thread。后续需在不重复原命令的前提下，以明确的独立工具调用计数重新验证比较及报告。

## 中断后继续

同 Thread、同 Work 新建继续命令 `attempt_73f94c63e8ebee8a`，复用内网原轨迹中的两个 dataset_ref，禁止再次取源。真实模型调用了 `data_gateway_compare_measurements`（partial，一条比较记录）和 `data_gateway_read_measurement_result`（ok），未观察到新 fetch；终态 `attempt_completed`。发布 `compare_15min_report.md`，已通过 Thread API 下载到 66 私有目录并校验 SHA-256；报告包含来源、时间、单位、缺失和限制的说明。两阶段合起来验证了真实取数、比较和报告持久化；首次 attempt 仍为监控误取消，不能称单次完整运行通过。两次 fetch 的 partial 状态应保留为结果质量限制。
