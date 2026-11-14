# Capstone bus 真实智能体验收（2026-11-06）

状态：两个场景均未通过。66 的 Capstone general-pi 已选数据网关连接指向 `http://192.168.72.66:18001/mcp`。通过现有 Thread v2 API 提交两个 enterprise-research 任务，未更改模型、凭据或连接。提示要求少量源请求、15 分钟窗口，不循环分页。

- 开放探索：`thr_cf6891df7df2f8cec24f` / `attempt_54c37dbe1ca778da`，终态 `attempt_failed`，`native_model_read_timeout`。真实 Pi 使用 dsv4，三次模型请求均发生 `model_transport`，没有网关调用。general-pi 日志显示每次上游响应 HTTP 200 后 90 秒未接收响应数据而 `ReadTimeout`；具体网络或模型服务原因尚未确定，不能归因于网关。
- 跨窗口调查：`thr_70c9d69922d4e16facc6` / `attempt_a4dc943b6a27946a`，终态 `attempt_cancelled`。真实智能体成功调用网关发现服务、对象和指标，但自行探索的是 `offline-dameng` 的 busbar，未观察到目标 bus provider 的真实时序采样或两个窗口比较。运行超过 20 分钟，产生 545 条事件；包括 19 次合同描述、18 次组合程序、8 次 bash 和 3 次目录搜索，反复检查服务结构。为限制异常消耗，按现有 `cancel_work` 协议停止，已确认取消终态。生成的 context.json 是中间资料，不是验收报告或采样证据。

私有运行回执、事件、取消回执及脚本保存在 `runtime/validation/bus-live-20261106/capstone/`。不能将目录发现或取消视为端到端通过。后续需修复或稳定模型流响应，并在任务中准确指定独立服务总线 provider、限定调用次数，验证其对象发现、两个小窗口真实取样、来源和持久化报告；不能重提交这两个已结束的命令。
