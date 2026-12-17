# Capstone 国调执行链协同调优说明

日期：2026-12-17。面向 Capstone 编排与适配器研发。配合 [Capstone数据网关接入与执行约定](./Capstone数据网关接入与执行约定.md) 与 [三区试用 18007 发布记录](../releases/2026-12-05-sanqu-trial-18007.md) 使用。

## 一、耗时口径拆解（为什么单日短窗可省 ~20s，而 data-gateway 服务端只剩 ~9.83s）

以三区试用 `18007` 典型国调会话 `work_e86b1c8dca45f66291ab`（端到端墙钟 `76.18s`、LLM `27` 轮、`32` 次 MCP 调用、`44` 次国调总线调用）为基准，两类统计口径必须分开算账：

| 口径层级 | 包含内容 | 基线实测占比 | 主要耗时来源 | 优化主杠杆 |
|---|---|---|---|---|
| **端到端墙钟耗时** | LLM 思考/生成往返 + Capstone 串行编排 + 网关 MCP 执行 | `76.18s`（`27` 轮） | **约 `66.35s`（~87%）为 LLM 多轮往返与编排开销**（平均约 `2.4s/轮`） | **合并/并发调用以压缩 LLM 轮次** |
| **data-gateway 服务端执行** | 网关参数校验、本地索引/磁盘 I/O + 上游国调总线 RPC/SQL | 合计约 `9.83s`（`32` 次 MCP） | 上游真源总线 `44` 次网络/SQL 硬耗时占大头，加上网关本地扫盘/串行轮询开销 | 本地目录索引、持久分片绑定缓存、一步短窗直达与批查接口 |

**为什么“3 条单日短窗取数可从 13 轮（~25s）压到 1 轮（~4s），这一项就能省 ~20s”**：

1. 过去 3 条单日曲线走“串行 prepare → 多次 0 秒/短等待 fetch 或轮询 → 分页 read”共耗费约 **13 个 LLM 串行轮次**。这 ~25s 中，真正落在 data-gateway 执行的时间只有几秒，**约 20s 是“多出 10–12 轮 LLM 推理与工具往返”造成的端到端等待**。
2. 当网关把单日短窗压缩成 **1 次 `prepare_national_measurement_query(..., wait_seconds=15, inline_limit=20)` 一步直达**（`18007` 实测单日 1,440 点仅 `1.42s`），再由 **Capstone 在同一轮并行发出 3 条调用**，端到端即可从 13 轮（~25s）压至 **1 轮（~4s）**。
3. **结论**：只靠 data-gateway 把自身本地代码缩到极致，也只能在 `9.83s` 的服务端口径里省出几秒（因为上游真源总线 RPC/SQL 有物理网络下限）；真正能撬动 `20s–40s` 级端到端提速的，是 **网关提供“批量/一步直达/小时汇总”契约 + Capstone 改为“并行派发/批量传参/一步参数透传”**。

---

## 二、data-gateway 两轮已提供的执行链优化能力

### 第一轮（已部署至三区试用 `192.168.72.66:18007`，`1.1.0-20261217-sanqu-trial`）

- **本地目录索引与缓存**：`18007` 已启用 `directory-catalog` 周期同步（`153,041` 字段 / `1,241` 指标 / `4,361` 表 / `577` 类型 / `2,610` 电网）。`search_national_directory(queries=[...])` 实测 `112.0ms`、`0` 次总线调用；模型表元数据缓存命中后省去重复 `SG_META_TABLE`/`SG_META_PROPERTY` 查询。
- **指标归属冲突前置拦截**：`search_national_directory` 提前标注 `table_object_conflict=true`；`discover_national_measurements(lookup_source=True)` 直接拦截未在目标对象表声明的指标（如 `51032001` 实测 `206.6ms` 即返回 `metric_not_declared_for_object_type` 与 `next_actions=[]`）。
- **分片本地开销下降与短窗一步直达**：持久化 `evidence_dir_stats` 与 `shard_bindings`，分片间本地开销从 `460–835ms` 降至 `128–148ms`；短窗（`<= 10` 分片）在 `18007` 实测单次调用 `1,424.5ms` 即完成 1 日 `1,440` 点全部取数并直接返回 `state="succeeded"`、完整 `aggregates` 与首页样本。

### 第二轮（代码与 MCP 契约已在仓库收口，待发布上线后生效）

- **业务目标批量解析**：`discover_national_bus` 新增 `business_goals`（`1–6` 个同对象、同窗口指标），单次共享模型查表并合并生成 1 条 `discover_national_measurements(metric_ids=...)` 建议。
- **量测绑定批量发现**：`discover_national_measurements` 新增 `metric_ids` / `business_metrics`（`1–8` 项），配合 `lookup_source=True` 使用单条 `MEAS_TYPE IN (...)` SQL 查首小时候选键，一次返回 `batch_results` 与 `batch_summary`。
- **多候选源并列试查（默认裁剪明细）**：`sample_national_measurement_windows` 新增 `data_source_ids`（`1–3` 个候选源，总探查 `源数×窗口数 <= 6`），一次返回 `by_data_source`；默认 `points_limit=0` 仅返回 `non_empty`/`total_points`/`point_count`/`aggregates` 等摘要而省略 `points` 明细（需明细时显式传 `1–60`），同时与 `prepare_national_measurement_query` 一起标记为 `readOnlyHint=true` 以放行并发。
- **72 小时内小时算术统计按需直出**：对 `succeeded`、`point_count` 在 `1..20000`、亚小时采样且跨度 `<= 72h` 的任务，在 `prepare_national_measurement_query` 或 `get_national_measurement_query` 显式传 `include_hourly_summary=true` 即可返回北京时间 `hourly_summary`（`Decimal` 高精度均值/极值/完整度，空桶省略）；默认 `false` 以控制上下文体积。
- **口语别名扩展**：`metric_defaults` 示例升至 `v7`（补充 `风电`、`光伏`、`调度口径负荷`、`全口径负荷`、`全口径光伏` 等高频别名，免多轮猜词）。

---

## 三、Capstone 侧 6 项核心调优建议

### 1. 同轮并行派发独立取数与目录查询（消除串行轮次）

- **建议**：当同一轮需要取多条曲线（例如同一电网的负荷、风电、光伏 3 条单日曲线，或同一指标多日独立任务）时，在单次模型响应中**并行输出多个 `tool_calls`**，不要逐条等前一个返回后再发下一个。网关已将 `prepare_national_measurement_query` 与 `sample_national_measurement_windows` 标记为 `readOnlyHint=true`，中继可直接放行并发。
- **反模式**：第 1 轮 prepare 负荷 → 第 2 轮 fetch 负荷 → 第 3 轮 prepare 风电 → ……（3 条曲线拖出 10+ 轮）。
- **预期效果**：3 条单日曲线的取数阶段由串行 13 轮（~25s）压至 **并行 1 轮（~4s）**。

### 2. 前期发现改用批量入口（把 6–10 轮发现压成 2 轮）

待第二轮批量契约上线后，按如下固定两步走：

```json
// 第 1 轮：一次解析同一对象与窗口下的多个业务目标（1–6 项）
{
  "tool": "discover_national_bus",
  "arguments": {
    "business_goals": ["省网负荷", "风电", "光伏"],
    "object_type": "电网",
    "object_name": "江苏电网",
    "start_time": "2026-06-15T00:00:00+08:00",
    "end_time": "2026-06-16T00:00:00+08:00"
  }
}

// 第 2 轮：按上一步合并返回的 next_actions，单次批量查数据源绑定（1–8 项）
{
  "tool": "discover_national_measurements",
  "arguments": {
    "method": "PwrgridConMeasure",
    "object_ids": ["0101340000"],
    "metric_ids": ["11032001", "16012001", "13062001"],
    "start_time": "2026-06-15T00:00:00+08:00",
    "end_time": "2026-06-16T00:00:00+08:00",
    "sample_minutes": 1,
    "lookup_source": true
  }
}
```

- 需自主检索目录关键词时，同样优先传 `search_national_directory(queries=[...])`（`1–8` 个词一次合并查），不再单关键词反复试词。
- 若返回 `table_object_conflict=true` 或 `metric_not_declared_for_object_type`，**立即停止该指标的量测 RPC 路径**，不盲目重查或强行 `prepare`。

### 3. 多候选数据源消歧使用单次并列试查

- 当 `discover_national_measurements` 返回 `binding_status="ambiguous"` 时，直接透传返回的 `next_actions[0]`，调用 `sample_national_measurement_windows(data_source_ids=[...])` 在原窗首小时一次核对多个候选源：

```json
{
  "tool": "sample_national_measurement_windows",
  "arguments": {
    "method": "PwrgridConMeasure",
    "object_id": "0101340000",
    "metric_id": "51112001",
    "data_source_ids": ["src-a", "src-b"],
    "windows": [
      {
        "start_time": "2026-06-15T00:00:00+08:00",
        "end_time": "2026-06-15T01:00:00+08:00"
      }
    ],
    "sample_minutes": 1
  }
}
```

- **反模式**：把同一个指标的 2–3 个候选数据源拆成 3 轮串行调用 `sample_national_measurement_windows`。

### 4. 严格透传短窗一步直达参数，禁止 `wait_seconds=0` 空轮询

- **短窗（`<= 10` 个分片，如 1 分钟采样 `<= 48` 小时）**：严格按 `discover_national_measurements` 给出的 `next_actions` 参数调用 `prepare_national_measurement_query`：
  ```json
  {
    "wait_seconds": 15,
    "max_initial_calls": 10,
    "background_if_incomplete": true,
    "inline_limit": 20
  }
  ```
  - 当返回 `state == "succeeded"` 时，当次响应已含完整 `aggregates`（若需 72h 内分时均值可同传 `"include_hourly_summary": true`）与首页样本，**不要再追加调用 `fetch_national_measurements`、`get_national_measurement_query` 或 `read_national_measurements`**。
- **长窗后台任务**：仅在 `state` 为 `queued`/`running` 时调用 `get_national_measurement_query(job_id=..., wait_seconds=15, inline_limit=20)`，禁止 `wait_seconds=0` 高频空轮询。

### 5. `<= 72h` 分时趋势与对比按需启用 `include_hourly_summary=true`

- 对于 1 天至 3 天（`<= 72h`）的亚小时曲线分时分析（如早晚高峰对比、午间光伏大发时段均值/峰值定位），在 `prepare_national_measurement_query` 或 `get_national_measurement_query` 中显式传 `"include_hourly_summary": true` 并直接消费返回的 `data.hourly_summary`（默认关闭以保持响应紧凑、避免推高 LLM 推理耗时），**不要再循环调用 `read_national_measurements` 拉取全部 1,440 点到模型上下文，也不要为此额外启动 `prepare_national_export(source_kind="hourly_mean")`**。
- 仅当明确需要交付全量原始 CSV 文件或计算超过 72 小时的长窗小时均值时，再走 `prepare_national_export` 交付链路。

### 6. 冲突提示不盲试宽表，改用同表替代候选

- 当 `search_national_directory(kind="metrics")` 返回 `table_object_conflict=true` 或 `discover_national_measurements` 返回 `metric_not_declared_for_object_type` 时：
  - 两者均已彻底去除 `prepare_national_query` / 未验收历史宽表引导，并返回 `next_actions: []`；
  - 若同批检索或本地指标目录索引已有同表合规候选，将直接附带 `same_table_alternatives`（例如 `51032001` 同表合规替代 `21032001`），无需再转去试探 `SG_CON_PWRGRID_H1_MEA_*`。

### 7. 多序列按时间戳对齐的复合和/比值统计使用 `analyze_national_measurement_series`

- 对“风光之和峰值/发生时刻”、“新能源渗透率 = (风 + 光) / 负荷 最大值”等不同步极值复合计算，不再通过 `read_national_measurements` 把全量原始点拉回模型或客户端沙箱逐点对齐；
- 待各单指标 `prepare_national_measurement_query` 完成后，直接调用纯本地只读工具 `analyze_national_measurement_series`（`readOnlyHint=True`，`source_requests=0`）：
  ```json
  {
    "inputs": [
      {"alias": "load", "job_id": "<load_job_id>"},
      {"alias": "wind", "job_id": "<wind_job_id>"},
      {"alias": "pv", "job_id": "<pv_job_id>"}
    ],
    "expressions": [
      {"name": "new_energy", "op": "sum", "terms": ["wind", "pv"]},
      {"name": "penetration_pct", "op": "ratio", "numerator": ["wind", "pv"], "denominator": "load", "scale": 100}
    ],
    "alignment": "inner",
    "top_n_extremes": 3,
    "include_hourly_summary": true
  }
  ```
- 网关直接返回精确 `Decimal` 计算的 `aligned_valid_count`、`mean`、`sum`、`min`/`max`、`min_time`/`max_time`、`min_components`/`max_components`、`top_max`/`top_min` 与可选北京时间 `hourly_summary`。

### 8. 控制上下文注入体积并透传关联标识

- **按需加载工具契约**：遵循 [Capstone渐进契约发现协议-v1](./Capstone渐进契约发现协议-v1.md)，避免每轮把全部工具大 Schema 与千点级原始数组塞入 LLM 上下文（既降 token，又缩短每轮首字延迟）。
- **透传关联字段**：每次 MCP 调用透传 `task_id`、`run_id`、`client_call_id`（对应网关 `calls.jsonl` 诊断记录中的 `tool.execute` 与 `wait_seconds` / `inline_limit` / `background` / `read_from` 字段），便于联调时精确区分 **LLM 推理耗时** 与 **网关执行耗时**。

---

## 四、发布与联调验真口径

1. **当前生效范围**：三区试用 `192.168.72.66:18007` 最新 `r4` 已包含并发只读标识（`readOnlyHint=True`）、`sample_national_measurement_windows` 默认 `points_limit=0`、`include_hourly_summary` 按需开关、冲突提示去噪与 `same_table_alternatives`，以及纯本地只读多序列对齐工具 `analyze_national_measurement_series`。
2. **上线后同题复跑核对项**（对比基线 `work_e86b1c8dca45f66291ab`）：
   - 总 LLM 轮次（目标由 `27` 轮降至 `<= 8` 轮）；
   - 端到端总墙钟耗时（含 LLM 侧与网关侧分段计时）；
   - `calls.jsonl` 中网关 MCP 总耗时与执行模式字段（`wait_seconds`、`inline_limit`、`read_from`）；
   - 总线调用次数 `service_bus_calls` 与结果数值独立复算一致性。
