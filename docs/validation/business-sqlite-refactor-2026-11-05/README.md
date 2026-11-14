# 重构后网关：原有业务 SQLite 验收

结论：当前重构源码通过真实 MCP 子进程，成功读取本机原有业务 SQLite 库。此次没有生成测试数据，也没有替换业务库。该结果不代表真实达梦连接已经验收。

## 数据与运行方式

- 配置来源：`config/gateway.database.sqlite.json`，source_id 为 `local-business-copy`。
- 业务文件：`runtime/sqlite/offline-baseline-20261026/data.sqlite`，151,656,714,240 字节。
- 元数据文件：同目录 `metadata.sqlite`，31,346,688 字节。
- 快照登记1131张表，均标记已导入；该数字来自目录元数据，不是本轮全表扫描计数。
- 当前源码启动独立 MCP stdio 进程，仍使用标准 InstanceContext 和重构后的 grid-database provider。
- 数据连接使用 SQLite `mode=ro` 和 `PRAGMA query_only=ON`。缓存关闭，状态和可能产生的模型派生文件路径隔离到临时目录；不触发预处理缓存重建，不修改原联调实例。

## 结果

24次调用达到预期：22次 ok，2次 partial。覆盖提供方发现、表目录和结构、对象详情、区域分页、指标与机构发现、分钟及秒级时序、统计、结构化查询、字典、区域设备、资源、气象、事件和计划。

独立只读 SQL 交叉核对了对象名称、5个分钟采样值及结构化查询结果；统计的数量、最小值、最大值和均值与返回采样一致。秒级窗口返回5点。业务库文件大小和修改时间在验证前后均未变化。

两项 partial 保留以下业务缺口，且确实返回了业务记录：

- 配网事件：覆盖范围未经确认、部分事件目录身份未解析。
- 输送计划：计划值的业务语义未经确认。

这些缺口没有被改成成功或空结果。此次抽样调用最长1.414秒；这是当前本机窗口的观测，不是所有表或时段的耗时保证。

验证配置关闭缓存，因此缓存覆盖索引等依赖缓存的能力不在本轮验收范围；未执行模型构建、全库遍历或真实达梦查询。现有业务库上的代表性链路通过，不等于所有工具和所有数据范围均已验收。

## 复跑

```sh
make business-sqlite-validate
```

可设置 `BUSINESS_SQLITE_CONFIG`、`BUSINESS_SQLITE_PYTHON`、`BUSINESS_SQLITE_OUTPUT`；输出目录须不存在，避免覆盖旧证据。命令使用已有解释器，不安装依赖或联网下载。

脚本：[validate_business_sqlite_refactor.py](../../../scripts/validate_business_sqlite_refactor.py)。报告：[summary.json](summary.json)。只记录状态、耗时、缺口原因及响应摘要，不保存业务行内容。

后续数据库重构应优先复跑现有业务 SQLite 验收；临时合成库用于边界情况补充，不能替代业务库验收。
