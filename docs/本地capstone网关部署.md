# 本地capstone数据网关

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
