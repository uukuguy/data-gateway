# 数据库执行上下文与业务辅助层

当前已授权离线解耦，provider由网关宿主运行。

- 将数据库初始化、连接访问、provider绑定、缓存、模型资源引用和业务派发归入grid_database.context.DatabaseContext。
- 标准InstanceContext加载数据库工具时使用专属上下文，屏蔽总线连接和CSV配置，无总线业务方法。宿主按grid-default保留资源，在契约更新/工具改名后复用。
- data_gateway.service.Gateway只保留旧库级兼容组合，不作为标准进程的provider上下文。旧显式Gateway调用保持兼容。
- 将14个数据库业务辅助模块迁入grid_database.domain，旧路径保留同一模块别名。模型执行、通用预算/诊断/缓存等宿主组件暂不在本轮迁移。
- 红绿验证禁止构造旧Gateway/总线服务时完成SQLite读取和改名热发布；基线38项业务测试先通过，迁移后数据库/总线/业务/UI回归通过。
- 构建wheel/sdist，并从wheel验证独立数据库上下文及标准宿主同时调用数据库与总线；补查外部MCP接入。

不访问内网，不部署；不将上下文拆分当作进程级或账号权限隔离。provider授权过滤和批量分片仍未实现。
