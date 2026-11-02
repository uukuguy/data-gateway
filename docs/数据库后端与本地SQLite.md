# 数据库后端与本地 SQLite

网关采用一套 `DatabaseBackend`，通过 `DamengDriver` / `SQLiteDriver` 适配连接和 SQL 差异。发现、参数化查询、表族时序解码与统计共用实现。服务总线仍保留，`metadata_database` 可独立指定数据库元数据来源，CSV 仅兼容旧配置。

## 使用入口

```sh
make sqlite-build
make sqlite-status
make sqlite-build-metadata
make database-validate
uv run --locked python -m data_gateway --config config/gateway.database.sqlite.json --transport stdio
```

运行及维护读取统一使用 `runtime/sqlite/offline-baseline-20261026`。`sqlite-build` 默认读取 `runtime/exports/dameng-20261023`，输出独立暂存目录 `runtime/sqlite-build/staging`，不得覆盖运行基线。可覆盖 `SQLITE_EXPORT`、`SQLITE_OUTPUT`、`SQLITE_RESERVE_GIB`。相同命令在中断后按分片账本续建，不重复导入已提交分片。源内容或构建范围改变时必须使用另一输出目录。

独立元数据构建输出默认为 `runtime/sqlite-build/metadata-staging`。`database-validate` 默认使用真实导出子集配置进行离线 MCP 重放，只证明该验证窗口，不证明全量年度覆盖。达梦配置为 `config/gateway.database.dameng.json`，凭据文件不进入 Git。

## 文件和可用性

- `metadata.sqlite`：源表结构目录、键、字段类型、导入状态及 full_metadata 字典记录。
- `data.sqlite`：full_model 业务模型记录及 recent_history 历史记录。
- `manifest.json`：完成后的快照身份、构建范围、表数与行数。
- `progress.json`：当前表、已完成表数及当前表已提交行数；索引阶段可能暂不变化。

两库属于同一版本，网关以只读方式打开，拒绝构建中或版本不匹配的数据库。构建时逐片检查 SHA256 和实际解码行数，完成时执行 SQLite quick_check。构建目录应与正在提供服务的目录分开，完成后再切换配置；不原地覆盖在线快照。

独立元数据快照当前含 530 张字典/定义表，全部 1047 张表的结构可发现，但未携带全部业务对象记录。对象检索需要 data.sqlite 或达梦连接；不把结构可发现误报成数据已可查询。

## MCP 和精度

数据库配置提供 16 个 MCP 工具，包含 `discover_data_capabilities`、`list_source_tables`、`describe_source_table`、`query_source_metadata`、`query_source_records`、`query_database_series`。记录查询仅允许已发现字段、参数绑定与有界分页，不开放任意 SQL。

通用记录保留小数原字符串；时序点同时保留 `source_value`，统计沿用 float64 算法。秒级数据不转换成分钟数据。当前示例明确配置电网分钟和秒级频率表族，其他表可发现和查询，但不能宣称已自动适配全部时序业务。

## 验证边界

SQLite 与达梦 JDBC 已真实通过同一 MCP 样本对照，证据在 `validation/database-backend-2026-10-24/`；后续离线复测在其 `offline-replay/`。新 Linux dmPython 适配复验遇到宿主及容器均 TCP 超时，待网络恢复后补验。独立审查代理启动失败，不计为审查通过。

全量导出已在本地校验完成：1047 表、299078399 行、3820 分片、34.06 GB 压缩文件。全量建库完成以输出 manifest 为准；导出完成不等于 SQLite 建库完成。已有 capstone 容器和旧离线包尚未升级到本次数据库后端。

`make sqlite-status` 只读分片账本显示已提交行数、剩余表、文件尺寸和构建进程状态，不扫描业务数据或连接远端。行数导入完成后仍可能需要建索引和完整性检查；最终可用性以 manifest 和 MCP 验收结果为准。

`sqlite-status`默认检查当前基线；`database-validate`默认使用config/gateway.database.sqlite.json并写入runtime/validation/current-sqlite-baseline。旧离线验证容器已移除，配置和数据卷保留，下次按待验包创建。历史full/supplement目录不是运行依赖，manifest内来源路径仅为历史构建证据；目录尚未删除。
