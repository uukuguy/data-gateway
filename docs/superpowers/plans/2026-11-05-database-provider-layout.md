# 数据库 Provider 目录迁移

按已确认边界，grid-database是网关宿主插件，覆盖达梦/SQLite/合成库；services中的独立MCP不动。现有provider_id、契约factory/target、配置格式和缓存路径保持。

1. 记录数据库相关回归基线，添加插件归属、旧模块别名、异常类型和驱动回归，观察迁移断言失败。
2. 将database目录及数据库工具集operations迁至providers/grid-database/src/grid_database，显式引用宿主公共组件。旧模块通过sys.modules指向同一实现，保留私有帮助函数、mock补丁和类身份。
3. 共用SourceError移回网关公共层，旧导入保持同一异常类。
4. 更新主wheel/sdist、Docker复制和工作台指纹，插件Makefile提供help/install/test/check/build，不提供独立run。
5. 对照基线检查测试结果，运行总线共存、旧注册契约、UI/打包回归，验证wheel中加载及SQLite查询。只离线，不部署。

范围外：全部业务辅助类和兼容Gateway上下文解耦、按provider授权、真实达梦验收。目录迁移不能声称这些事项完成。

执行结果：步骤1–5完成，基线91与迁移后95项通过；总线、UI、网关基础和打包回归通过。源码包和wheel包括两个插件，wheel内SQLite查询/MCP目录验证通过；未访问内网或部署。预绑定目录根据注册归属迁入总线插件。
