# 本地capstone数据网关

## 当前开发联调连接（2026-10-26）

网关以源码独立运行，应用只使用远程MCP，不依赖应用容器网络。

- 开发MCP：`http://192.168.8.3:18001/mcp`；工作台：`http://192.168.8.3:18787`。
- 通用连接文件：`runtime/data-gateway-mcp-connection.json`；显式开发文件：`runtime/data-gateway-dev-mcp-connection.json`。
- 原交付入口`runtime/capstone/capstone-mcp-connection.json`同步指向开发地址。以上均含认证，权限0600；应用自行加载，不修改应用项目。
- 源码入口：`.venv/bin/python scripts/serve_network.py --config config/gateway.database.sqlite.json --public-host 192.168.8.3`；当前由后台supervisor运行，状态及日志在`runtime/network-gateway/`。已验证双端点健康、认证MCP初始化及50工具发现。
- 修改Python源码后需重启开发服务，无需构建离线包；启动器不提供自动热重载。主机IP变化后需更新发布地址与交付JSON。
- 离线部署单独保留18002/18788，连接文件`runtime/data-gateway-offline-mcp-connection.json`。它不是默认开发联调入口。

## 旧版部署（保留，非当前连接文件目标）

运行目录：/Users/sujiangwen/sandbox/LLM/speechless.ai/SGAI/data-gateway/runtime/capstone/data-gateway-0.1.0

- capstone容器地址：`http://capstone-data-gateway:8000/mcp`，Streamable HTTP。
- 宿主机地址：`http://127.0.0.1:18000/mcp`。
- 认证连接文件：`/Users/sujiangwen/sandbox/LLM/speechless.ai/SGAI/data-gateway/runtime/capstone/capstone-mcp-connection.json`，权限0600，含Bearer认证头，仅供后端读取。
- 仅接入主开发栈`capstone_default`网络；同名别名由Compose override维护。
- 配置、.env及compose.capstone.yaml在运行目录；持久化卷`data-gateway-capstone_gateway-state`保存发现目录、缓存及扫描证据。
- 源CSV目录`data/metadata-20261022`只读挂载到`/data/metadata`。修改后运行扫描自动刷新。

## 运维

```sh
cd /Users/sujiangwen/sandbox/LLM/speechless.ai/SGAI/data-gateway/runtime/capstone/data-gateway-0.1.0
docker compose -p data-gateway-capstone -f compose.yaml -f compose.capstone.yaml ps
docker compose -p data-gateway-capstone -f compose.yaml -f compose.capstone.yaml run --rm scan
docker compose -p data-gateway-capstone -f compose.yaml -f compose.capstone.yaml run --rm scan check
docker compose -p data-gateway-capstone -f compose.yaml -f compose.capstone.yaml logs --tail=100 gateway
```

自动重启策略unless-stopped，重建保留命名卷；停止时保留卷，不使用down -v。外部capstone网络需先存在。

部署及四个capstone后端容器调用验证见[验收记录](validation/capstone-local-gateway-2026-10-23/report.md)。正式应用接入按capstone自身Authority/Domain Pack规范配置，连接文件包含容器地址及宿主地址，无需模型猜测。
