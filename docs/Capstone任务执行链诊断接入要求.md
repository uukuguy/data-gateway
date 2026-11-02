# Capstone任务执行链诊断接入要求

## 入口

规则以运行网关自描述为准：`discover_gateway` → `describe_gateway_contract(concept="diagnostics")`。本文件说明应用侧必须补齐的链路，不替代动态工具Schema。

## 实现边界

以网关运行时自描述为准。本说明用于实现交接和验收，不应复制成Capstone的固定工具目录、业务提示词或逐工具规则。Capstone在MCP资源接入层一次实现任务关联协议支持：发现网关声明的diagnostics约定后，在实际调用时从应用上下文取task/run/trace标识，统一写入MCP元数据。字段协议需要代码支持；工具名称、工具集、业务含义和数据覆盖从网关动态取得。

不让LLM生成任务身份或决定是否带标识。应用任务ID与执行轮次由Capstone拥有，网关只生成自身request/span并记录关联。没有声明相应能力的服务按其实际契约处理，不强加数据网关专有字段。

## 调用层必须支持

在MCP客户端适配层统一注入关联上下文，不依赖模型为每次工具调用填写标识。HTTP与stdio均放在tools/call的params._meta，而非业务arguments：

```python
context = {
    "task_id": task.id,
    "run_id": run.id,
    "trace_id": run.trace_id,
    "parent_span_id": current_application_step.span_id,
}
response = await session.call_tool(
    tool_name, arguments, meta={"gateway/diagnostics": context}
)
```

- task_id：一个研究任务的稳定ID，持续交互修正保持不变。
- run_id：一次执行/修订的ID，每轮修正新建；同轮重试不换run_id。
- trace_id：本轮调用链身份；同轮并行调用共用。
- parent_span_id：当前应用步骤span，准确表达父子关系。
- 标识限1—128字符，字符集为A-Z/a-z/0-9/下划线/点/冒号/横线，不含问题文本或秘密。
- 每次实际重试保存独立的应用调用span及attempt/retry_of，不复用上次request_id。读取响应provenance.request_id/span_id作为跨端证据。分页是不同调用，不标成重试。
- 客户端必须保留业务错误响应的provenance，不只保留文本；传输失败可能没有网关响应，应记录本地span与失败阶段，不伪造request_id。

## 应用需要记录的事件

记录任务开始/完成/失败/取消、修订关系、模型请求起止、编排步骤依赖、工具调用发出/收到、报告生成、人工修正与复用结果引用。记录排队时间、模型等待、工具往返、重试和取消。不要记录隐藏推理或默认持久保存敏感提示词。

模型和报告阶段在应用侧发生，网关无法代为观测。前端取消应传递至MCP调用；已提交的后台job是否另需取消，以该工具契约为准，不把取消HTTP等待等同于后台停止。

复用结果须记录reused_from_run_id及原request_id/产物版本；不制造新的网关调用日志。依赖关系需保存为图，避免用日志时间顺序冒充串行关系。

## 用户进度

展示当前阶段、已经获得的结果摘要、仍在等待的事项、已用时间与可恢复错误。重复底层日志折叠到诊断详情，详情允许复制task_id/run_id/request_id。没有可验证总工作量时不显示百分比；用有意义的阶段及已完成项计数。重试说明原因和当前次数。

## 联合诊断

应用调用耗时包含客户端调度、网络和网关处理；网关内部span是嵌套区间，不能直接求和后当总耗时。依赖图才能确定关键路径。跨机墙钟可能不同，比较各侧单调时钟duration，不能仅相减时间戳。

网关运维入口：

```sh
sudo docker exec data-gateway-rd-gateway-1 python -m data_gateway.diagnostics \
  --path /var/lib/data-gateway/diagnostics/calls.jsonl \
  --task-id TASK_ID --run-id RUN_ID
```

诊断输出仅含网关观察到的调用和内部阶段。无结束事件标incomplete，不能据此断言任务仍运行。日志轮转可能使旧链不完整，需结合应用证据与保留范围。

## 联合验收

1. 同任务首次分析和一次修订：task_id相同、run_id不同，复用结果可追溯。
2. 同轮两次并行查询、分页及一次失败重试：关联不串线，父步骤和重试关系正确。
3. 按应用显示request_id在网关找到相同调用，能看到数据库读取/缓存阶段；该阶段未发生时不能伪造。
4. 模型等待和源查询等待在用户进度与诊断详情中可区分；关闭浏览器/取消/传输失败有准确终态。
5. 仅给网关地址和认证即可通过自描述发现规则；日志和页面不泄漏令牌或业务数据。

## 当前边界

网关已有任务关联与起止事件；本阶段增加数据库read（含执行、获取、转换的总时间）、月缓存等待与查询阶段。尚不包含全部数据库连接生命周期、所有缓存类型、模型后台任务继承或完整应用关键路径。Capstone实际接入及用户进度需应用项目独立实施验收。

## 2026-10-29本地架构验收发现

使用Capstone当前源码DataGatewayMcp直接连接新架构合成实例，数据发现、负荷、统计和气象均通过；但该客户端call方法尚未向session.call_tool传入gateway/diagnostics元数据。实测响应的task_id/run_id为空、chain_scope=gateway_only。因此不能据此宣称完整前端任务链已关联。

需要Capstone在调用适配层把现有task/attempt上下文映射为上述字段，再传入MCP的params._meta，不应添加到业务arguments，也不依赖模型填写。同一task的不同执行轮次使用各自run_id。修改后按相同task/run检查网关持久日志及响应request_id是否对应；同时保留模型和产物阶段的应用侧记录。网关侧四个平台接口已通过带元数据的真实HTTP调用与持久日志核对，零工具集时也可读取诊断约定。
