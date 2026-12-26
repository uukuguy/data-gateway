# 数据网关与 Capstone 回源保护协作协议 v1

版本标识为 `gateway-source-access/1`。适用于受信任 MCP 连接上的生产回源准入。有效范围是一个网关进程和一个 Capstone 服务进程内同一网关实例的全部会话。客户端减少重复提交，网关独立执行最终限额。接入协议不能扩大业务权限。

## 发现与版本

初始化并核验网关身份后，通过 MCP resources/read 读取 `gateway://source-access/v1`。读取不接触国调总线。protected_tools 是当前授权视图内可能回源的工具原名集合，按当前目录映射，不按前缀猜测。下例仅展示两个操作。

```json
{
  "schema": "gateway-source-access/1",
  "scope": "gateway_process",
  "auto_retry": false,
  "protected_tools": ["fetch_national_measurements", "prepare_national_query"],
  "client_max_inflight": 1,
  "max_pending": 2,
  "queue_seconds": 2,
  "failures_to_open": 3,
  "cooldown_seconds": 300,
  "lanes": {
    "measurement": {"interval_ms": 1000, "max_inflight": 1},
    "model": {"interval_ms": 500, "max_inflight": 1}
  }
}
```

离线、未配置或不可见时可只返回 schema 和空列表。旧网关没有资源、版本不支持、缺少可信实例身份或资源读取失败时，保留原调用权限及服务端限制，不能据此认定已启用客户端协同。重新建立目录时重新发现。策略不能替代合同、身份、授权与输入校验。

## 状态与责任

| 事件 | 网关 | Capstone |
|---|---|---|
| 受保护请求 | 每个实际出站分页或分片分别准入，历史宽表与专用量测共用串行通道 | 按 instance_id 跨会话互斥，已有在途调用时拒绝新的受保护调用 |
| 重复或拥塞 | 相同在途请求不重复发送。每通道至多两项等待，争锁最多两秒，等待消耗原时间预算 | 返回 gateway_operation_retry_blocked，禁止自动重放、改表、改源或拆分窗口规避限制 |
| 有 job_id | 已落盘状态与结果可读，推进任务需重新准入 | 保存原 job_id，优先查状态和已有结果。未确认执行结果时不得新建同一任务 |
| 传输异常 | 超时、桥接繁忙和指定传输故障连续三次后该通道熔断 300 秒。成功响应清零 | 按事件延迟阻止同一实例全部受保护调用。结果未知的传输失败默认暂停 30 秒 |
| 冷却到期 | 通过通道互斥锁限制探测，失败可重新熔断 | 仅允许新的显式操作，不定时重放原指令 |
| 本地读取 | 状态、读取已存结果、取消操作不受回源限额影响 | 不因熔断禁用这些操作，不跨用户共享结果或认证信息 |

## 响应

追加字段位于 `structuredContent.provenance.source_access_policy`。业务状态、原有 gaps 和 source_requests 保留。客户端同时检查成功、部分成功和错误包。以下为熔断期间未送至桥接的示例。

```json
{
  "schema": "gateway-source-access/1",
  "lane": "measurement",
  "reason": "source_circuit_open",
  "trigger": "source_circuit_open",
  "source_access_attempted": false,
  "retryable": false,
  "retry_after_seconds": 287
}
```

reason 可为 source_duplicate、source_queue_full、source_queue_timeout、source_deadline、source_circuit_open 或桥接异常码。trigger 保留实际触发原因，例如第三次超时为 source_timeout。source_access_attempted 仅说明最后一次受限尝试是否进入桥接，不能证明上游收到请求。当前工具累计以 source_requests 为准，不与后台任务累计数相加。异步任务另查持久状态，不假定原提交响应包含事后失败。

retry_after_seconds 按单调时钟计算。网关本地拒绝建议等待 2 秒，传输失败 30 秒，熔断时取剩余秒数向上取整。客户端只接受 1 至 300 秒的有效范围，冷却结束不代表源端恢复。用户提示应区分本地拦截与已经尝试的失败，保留未完成范围和任务引用。禁止把异常解释为量测值为零或国调服务宕机。

## 验收和发布

先更新网关，再刷新客户端目录。核验可见工具集合、跨会话并发、跨网关隔离、本地读取、超时熔断和错误投影。仅使用隔离测试，禁止向生产总线压测。回滚客户端不影响网关强制准入。旧版 guard-r38a 只有网关强制保护，不能宣称支持本协议发现。进程重启会清空冷却状态，多副本不共享限额。持久缓存、跨进程配额、实时监控面板及自动任务合并不在本版承诺范围内。

网关测试见 tests/test_national_access_guard.py 与 tests/test_national_directory_projection.py。客户端实现和验收由 Capstone 项目负责，见下方交接清单。历史证据见[访问核查报告](../reviews/2026-12-23-sanqu-national-access.md)。

## Capstone 交接清单

网关与 Capstone 已分别实现进程内策略并完成合成 MCP 对照。首次未发现策略的旧服务沿用原权限。同一连接与目录修订已知的限制只可增加，后续读取失败不能解除。任务冻结的限制继续生效。目录或实例变更重新核对。线上仍需确认镜像、运行时授权和实际出站次数。下列项目保留为部署验收清单。另见[导航回执](2026-12-26-gateway-navigation-v1.md)。

1. 在已认证的目录初始化和刷新流程读取策略，按实例身份共享准入。覆盖普通目录和渐进式目录。新旧网关切换后不得沿用错误策略。
2. 用两个会话同时访问同一实例，验证第二个受保护请求不会发出，另一实例和本地读取不受影响。取消与异常均须释放在途标记。
3. 模拟部分成功、超时和熔断，验证冷却期间不自动重试、不改接口绕行，保留原任务与已完成数据。提示用户等待时间和已知执行状态。
4. 用隔离环境提交测试结果，注明双方版本、策略发现结果、出站次数和降级行为。客户端验收通过前不得标记联合上线。
