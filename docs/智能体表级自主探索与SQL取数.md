# 智能体表级自主探索与 SQL 取数

当前 SQLite MCP 发布 50 个工具。网关无需 LLM；Capstone 理解任务、编写 SQL/程序并决定取数策略，网关提供发现信息、数据连接与查询执行。

## 三种取数入口

| 入口 | 适用情况 | 智能体如何处理 |
|---|---|---|
| 已适配业务工具 | 对象、指标、曲线、资源、气象、事件等已有明确契约 | 使用对象/指标引用，发现真实历史窗口和来源，再调用 |
| prepare_data_query / execute_data_query | 简单投影、筛选、关联与聚合 | 结构化参数确定性转 SQL；此接口仍有最多两次等值连接等限制 |
| prepare_readonly_sql / execute_readonly_sql | 智能体自行编写 SQL，使用 CTE、子查询、窗口、UNION、多表关联等 | 原生 SQL 由 SQLite 执行，不经有限查询 DSL，也不调用网关 LLM |

入口由智能体选择。查询计划和扫描风险只是信息；网关不因表大或计划出现 SCAN 而禁止查询。分批、分页、窗口划分、重试和结果计算由智能体编程实现。单次行数、字节和时间边界用于有界服务调用。

## 发现到哪里取数

1. `discover_data_capabilities` 返回实际工具清单、后端、已登记时序映射和 `autonomous_exploration` 路线/查询约定。
2. `search_data_catalog` 按表/字段中文名称、说明或物理标识检索。`readable_only=true` 只找可读记录；默认同时展示源元数据声明。
3. `describe_data_table` 返回字段定义、原始单位说明、字典绑定、已登记关系、实际索引、宽表布局、数据访问入口和可执行 `next_actions`。
4. `data_availability=declared_only` 表示定义存在但当前没有导入/连接的数据。它不能作为 SQL 取数目标。`readable=true` 也不证明非空、所需窗口有数或业务含义已核准。

返回的 `table_ref` 是逻辑来源标识，不是可从 Capstone 直接打开的服务器文件路径。现有 MCP 连接不等同于直接数据库连接，也不传递数据库凭据。

当前快照登记 1047 表，导入清单 299078399 行：530 元数据表、498 模型表、19 历史表；132 表在导入清单中为零行。源元数据有 3278 个有效表名，其中 2764 个未在本次导入范围。计数来自快照登记，未重新扫描约139GB数据文件。

## 原生 SQL 请求

```json
{
  "sql": "WITH chosen AS (SELECT ID, NAME FROM grids WHERE ID=:id) SELECT ID, NAME, ROW_NUMBER() OVER (ORDER BY ID) AS rn FROM chosen",
  "tables": {"grids": "SG_DATACENTER.SG_CON_PWRGRID_B"},
  "parameters": {"id": "0101110000"},
  "max_rows": 20
}
```

将此请求传给 `prepare_readonly_sql`，再把返回的 `query_ref` 作为 `expected_query_ref` 连同相同请求传给 `execute_readonly_sql`。预检可选；智能体也可直接执行。预检包含实际 SQLite 执行计划、绑定来源和资源信息，不执行结果查询。

`tables` 将 SQL 中的局部表名 `grids` 绑定到已经发现的逻辑来源。网关为本次连接建立临时视图，数据库据此执行 SQL。无需智能体知道本地文件、附加库名或快照中的散列物理表名。一次 SQL 可绑定多个来源，再自由使用数据库支持的只读 SQL 语法。

`parameters` 支持命名对象（对应 `:id`）或位置数组（对应 `?`）。值以数据库参数绑定，不拼入 SQL。写入、附加外部数据库、扩展/文件访问及未绑定来源不在此通道范围。当前原生 SQL 适配仅对 SQLite 发布；达梦仍保留原有结构化/业务通道，其原生 SQL 方言适配未完成。

## 客户端编程示例

以下 `session` 使用 Capstone 已建立的认证 MCP 连接，不需要共享网关工作目录：

```python
async def data_call(session, tool, arguments):
    result = await session.call_tool(tool, arguments)
    response = result.structuredContent
    if result.isError or response["status"] not in {"ok", "partial"}:
        raise RuntimeError(response)
    return response["data"]

request = {
    "sql": "SELECT ID, NAME FROM grids WHERE ID=:id",
    "tables": {"grids": "SG_DATACENTER.SG_CON_PWRGRID_B"},
    "parameters": {"id": "0101110000"},
    "max_rows": 20,
}
plan = await data_call(session, "prepare_readonly_sql", request)
result = await data_call(session, "execute_readonly_sql", {
    **request, "expected_query_ref": plan["query_ref"]
})
columns, rows = result["columns"], result["rows"]
```

SQL 返回 `columns` 与数组形式的 `rows`，保留同名列及其顺序。可以直接交给 DataFrame 或按列位置处理；不要直接转成字典而丢掉重复列名。

`max_rows` 为 1..1000，结果数据最多 2MB，超出返回 `partial`、`truncated=true` 和具体原因；超时返回 `query_timeout`。`whole_result_returned` 只说明提交的 SQL 结果是否返回完整；SQL 自己的 LIMIT、筛选及聚合并不证明覆盖全表。网关不预设通用分页方案；智能体可在 SQL 中使用自己的 ORDER BY、范围、LIMIT/OFFSET 或其他提取算法，并验证排序键及完整性。

## 取数前需要知道的信息

- `data_type` 是源数据库声明，`storage_data_type` 是当前连接的实际类型，`source_encoding` 是已记录的拷贝编码。无损拷贝中的 NUMERIC/DECIMAL 可能实际存为 TEXT。原生 SQL 比较、隐式转换和聚合遵循 SQLite；智能体应自行显式转换或取回原值用 Decimal 计算，不能把源类型当成本地执行类型。
- `connected_indexes` 是当前 SQLite 真正存在的索引及列顺序；`source_declared_indexes` 是源端导出记录，两者不保证一致。查询计划提供本次 SQL 的实际访问方式，不是耗时保证。
- `storage_layout` 给出映射、对象/指标/来源/时间字段、时区、桶长、采样间隔和宽值列。V00..V59 是同一指标的时间偏移，不是60个业务指标；COUNT(*) 是存储记录数，不是有效采样数。智能体可自行解码，也可调用已有解码接口。
- `profile_data_table` 是无全局排序的物理前缀样本，不能外推总体分布；有筛选时仍可能扫描较多记录。`check_data_relation` 只验证有限样本，不能代替全表唯一性、业务关系或历史有效性的证明。
- 单位、状态和身份未核准时保留未知。原生 SQL 的结果可用性不等于业务结论正确。

## 已实测路径与剩余边界

真实 HTTP 已验证：字段搜索→未导入声明说明；气象站→关系抽样→结构化查询；原生 SQL CTE/关联/窗口；大历史表信息→客户端取数和宽表解码；北京电网→发电有功→2024历史窗口→显式来源→5分钟曲线。

这证明 MCP 信息和执行路径可用，不等于 Capstone 自主规划质量已经验收。尚无全库自动覆盖扫描、智能同义词检索或对所有表族的业务解码/单位核准；缺数据的声明表仍待补导。新离线容器包、另一实体机、达梦原生 SQL 与 Capstone 独立验收另行完成。

[审查与前后证据](validation/agent-exploration-audit-2026-10-25/README.md)。原生 SQL 只读执行采用 SQLite 官方的[授权回调](https://www.sqlite.org/c3ref/set_authorizer.html)，并结合只读源文件、query_only 和运行资源边界；不是仅检查 SQL 字符串前缀。
