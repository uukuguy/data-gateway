# 统一数据库后端实施计划

## 已确认边界

- 一个数据库后端，两种驱动适配（达梦、SQLite），共享发现、查询、时序、统计与MCP。
- 元数据来源与取数后端解耦；服务总线可复用本地metadata.sqlite。
- SQLite默认metadata.sqlite与data.sqlite分开，同一版本清单发布；统计缓存独立。
- CSV仅兼容旧配置；新数据库路径不依赖四张CSV。
- 用户已统一确认设计，按本会话执行，不重复请求流程确认，不自动提交其他累计工作。

## 执行顺序

1. 定义驱动无关的连接/结构目录/参数化查询接口；SQLite与达梦只承担SQL与连接差异。后端实现分页、限定字段/过滤、来源封装，禁止把CSV全量内存snapshot扩展到亿级对象记录。
2. 统一MetadataProvider：结构目录、源业务字典与对象检索，来源和版本明确；两个数据后端使用同一套MCP元数据工具。
3. 从已验证JSONL导出构建只读SQLite包：保存源结构/类型/键/索引与来源；元数据定义和业务记录分离；分片事务及断点续建；完成后完整性检查。先测试精确小数、NULL/空串、复合键、非法文件与中断恢复，再启动全量构建。
4. 实现表族到时序的配置映射与统一统计，先验证分钟/秒级、跨年、空值和源标识歧义；原始查询不缓存，统计共用月度输入缓存。
5. 运行相同驱动契约测试、真实SQLite/达梦MCP验收及服务总线回归。最后更新双架构离线包，独立目录导入部署验证。

## 当前进度

统一DatabaseBackend及SQLiteDriver/DamengDriver、分页与参数绑定、精确小数和时间比较、跨年宽表/长表时序解码已实现；时序与统计复用Gateway既有算法。配置分别为data_backend/database/metadata_database，可由服务总线复用数据库元数据。新增MCP能力/结构/原始记录/明确映射时序入口。

已真实通过两引擎MCP对照：目录、复合主键、对象/指标字典、单位、分钟点、秒级频率和统计一致。SQLite为明确标识的真实导出子集；不能代替全量建库完成。完整元数据530表已本地建库。Linux原生分支复验遇到当前宿主/容器TCP均超时，按网络不可达记录，不继续反复探测。

以下为离线构建器验收和全量建库切片。

## 当前切片：离线SQLite构建器

文件：src/data_gateway/snapshot_builder.py、scripts/build_sqlite_snapshot.py、tests/test_snapshot_builder.py。

接口：build_snapshot(export_directory, output_directory, groups=None)；构建者读取已验证export-scope.csv、逐表schema.json、table.json及JSONL分片，按full_metadata写metadata.sqlite，按full_model/recent_history写data.sqlite。

元数据库保存_dg_tables（源schema/table到唯一物理表名、完整结构JSON与导入状态），两库保存_dg_info（版本）及_dg_imports（表/分片事务进度）；元数据库保存所有表结构目录，供总线实例独立发现。对象行查询还需对象目录投影或data.sqlite，不能宣称仅530字典已覆盖全部对象。实际数据原字段保留，DECIMAL/NUMERIC与日期使用TEXT，SQL NULL保持NULL，原始INTEGER保持INTEGER。物理表名使用源schema和table的无歧义编码，不直接拼接不受信标识符。

- [ ] RED：小型真实gzip导出夹具验证两库分流、原字段/复合键元信息、精确小数、NULL/空串。
- [ ] RED：断点恢复不重复分片，内容身份变化拒绝混用，中断不得发布完成清单。
- [ ] GREEN：分片流式写入，分片事务提交后记录进度，哈希和实际行数核验；只根据本地文件工作。
- [ ] GREEN：先保存全部源约束但不盲目重建源唯一约束，质量问题不丢行；建立必要非唯一查找索引，最终检查并发布manifest。
- [x] 启动全量离线构建，记录PID/进度与可用空间；本步骤可能持续较久，但不依赖远端数据库。

验证命令：`.venv/bin/python -m unittest discover -s tests -p test_snapshot_builder.py`。

2026-10-24 19:27：181项回归通过，全量本地构建已启动（监督PID16093），完成以runtime/sqlite/full-20261024/manifest.json为准。
