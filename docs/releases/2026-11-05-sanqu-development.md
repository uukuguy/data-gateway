# 三区研发部署（2026-11-05）

- 服务器：root@192.168.72.66；新安装，未改已有应用容器。
- 镜像：data-gateway:0.1.0-20261105-29422052-amd64；本机当前源码加三区环境标识。
- MCP：http://192.168.72.66:18001/mcp；工作台：http://192.168.72.66:18787/。
- 实例：0c266ac6-bf86-4137-ab7c-0e283331ab1f，名称“三区研发”。与192.168.72.63实例及认证独立。
- 部署目录：/opt/data-gateway/releases/data-gateway-sanqu-20261105。
- 状态卷：data-gateway-sanqu-dameng-state、data-gateway-sanqu-models；未复制旧缓存或业务数据。

## Capstone连接文件

本机runtime/connections/sanqu-development.json；服务器部署目录capstone-sanqu-mcp-connection.json。JSON为现行连接格式，含streamable-http地址及Bearer认证，不含管理凭据；权限600，不提交版本库。导出脚本保留三区独立连接。

已使用该文件从本机完成MCP初始化、55工具发现和check_gateway_contract身份验证；工作台环境名、公开地址匹配。

## 验收与未完成边界

- 网关及工作台均healthy；首页、缓存、诊断页面可读，未认证管理接口401。
- 6项实例身份测试通过；当前源码来源指纹见runtime/releases/sanqu-deployment-20261105/release.json。
- 达梦探测失败：三区宿主及容器到现用达梦连接不可达，宿主errno113（No route to host），dmPython -70028。同一配置从192.168.72.63仍可达。
- 已向用户询问三区独立达梦配置或网络开通条件；不修改路由或建立跨区代理绕过限制。
- 业务取数与缓存构建尚未通过，不能因健康/MCP连接通过称为数据接入完成。未切换到SQLite或导入其他环境缓存。
- 192.168.72.63现用服务与本机现用服务未重启。P07仍开放。

## 数据源已恢复：双网卡路由及客户端验证

- 63与66网关容器均有dmPython 2.6.1；问题不是缺少网关驱动。
- 63经192.168.72.254访问达梦，66原来选用另一网卡默认网关。临时单地址路由测试使TCP及容器SELECT 1成功，测试路由随后移除。
- 已在NetworkManager的eno4连接持久化达梦目标单地址路由，并应用当前运行路由；默认网关保持。原配置备份在服务器部署目录route-before-dameng.json。未重启主机或网关，未建立代理转发。
- 66独立命令行客户端入口：/opt/dameng-client/disql。复现63客户端与29项运行依赖，保留加密模块及dependencies/external_crypto_libs结构，避免修改系统SSL库。
- disql SELECT 1、容器doctor --connect及模型引擎导入探测通过。
- 真实MCP discover_data_inventory、describe_data_table及query_source_records单行读取均ok，业务载荷留内网，本机仅保存布尔回执。不能据此宣称全量业务覆盖已验收。
- Capstone原连接JSON再次验证通过，实例身份、地址、访问令牌不变。此前网络阻塞已解除，无需另提供数据库配置。
- 官方客户端用法参考：[DISQL](https://eco.dameng.com/document/dm/zh-cn/start/tool-dm-disql.html)。运行/回执位于runtime/releases/sanqu-deployment-20261105/。
