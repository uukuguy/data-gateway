# 数据库 Provider

网关宿主插件，provider身份沿用grid-default；达梦、SQLite及合成数据库采用相同业务工具契约。不是独立MCP，不提供独立run命令。

```sh
make help
make install UV_FLAGS=--offline  # 安装包含插件的网关；需依赖缓存
make test
make build UV_FLAGS=--offline   # 构建主网关wheel/sdist
```

- src/grid_database/context.py：数据库专属执行上下文，由标准网关宿主管理；不包含总线方法，屏蔽总线与CSV配置，契约热更新保留资源。
- src/grid_database/database：驱动、目录、受控查询、只读SQL、时序、聚合缓存。
- src/grid_database/toolsets：原数据库工具集的业务操作；网关保持原注册契约绑定。
- 旧data_gateway.database及default_toolsets下operations是兼容模块别名，指向同一实现。私有函数、类型身份和旧路径补丁仍有效。
- src/grid_database/domain：对象目录、表语义、区域、指标/覆盖、天气、停电、转供、资源及网络连接业务辅助层。
- 模型源表读取、源表定义、数据库默认时间范围与数据库操作注册均归本provider；旧路径仅转发。
- 网关公共契约、预算、诊断、通用缓存、模型引擎调度与导出仍由data_gateway提供。

插件随主网关发行，不独立安装成第二份包。单元测试使用合成/临时SQLite或驱动替身；迁移验收另通过make business-sqlite-validate读取现有业务SQLite，核对真实查询结果。不读取已断开的内网达梦。独立目录/查询MCP仍在services/，不受本插件目录迁移影响。

这轮是代码归属调整，不改变数据库账户权限、缓存有效期、后台重建策略或现有配置。标准InstanceContext路径已使用DatabaseContext。旧data_gateway.service.Gateway仅作库级兼容组合；预算、诊断、模型执行与通用缓存等仍依赖宿主。上下文分离不是进程或账户权限隔离。
