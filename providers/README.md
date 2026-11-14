# 数据网关 Providers

本目录承载依赖数据网关运行的 provider 插件。各插件拥有自己的后端配置和业务实现；数据库、服务总线和外部黑盒 MCP 可以由不同 provider 接入。独立 MCP 项目放在 `services/`，不迁入本目录。

总线核心已迁入 `epri-service-bus/`，数据库核心及10组工具操作已迁入 `grid-database/`，均由网关打包并加载。旧路径保留兼容入口和契约绑定；部分业务辅助组件及Gateway上下文仍待解耦。每个迁入的 provider 项目必须同时提供自己的 Makefile 和 README，不能只移动代码而遗漏命令入口。

统一命令约定：

| 命令 | 用途 |
|---|---|
| `make` / `make help` | 默认只显示命令说明，不启动网关或访问后端 |
| `make install` | 安装明确列出的网关及插件开发依赖 |
| `make test` / `make check` | 执行本插件离线测试，使用合成夹具 |
| `make build` | 按插件实际分发方式打包；不把插件包装为独立 MCP |

需要网关宿主的联调命令必须明确说明配置及宿主依赖。真实后端检查、部署均使用显式命令，不能隐含在 test/build 中。独立 MCP 的 Makefile 另提供 run/mcp，启动该 MCP 本身。
