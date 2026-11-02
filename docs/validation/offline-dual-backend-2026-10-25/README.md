# 双架构离线包验收

发布：`0.1.0-20261025-6b92a403`。源码指纹：`6b92a403c8686daf9fff85d0485f0bdb9990e58f8d3b2665299487419232215d`。

程序包在 `dist/offline-release-20261025/`，分别提供 linux-amd64（研发服务器）、linux-arm64（本机）和双架构合并包。安装说明在 `deploy/README.md`，包内版本号已替换。Docker Engine/Compose由目标机预装，镜像加载与启动不下载依赖。真实数据、凭据和令牌不在包内。

## 已验证

- report.json及两份架构报告：arm64原生、amd64仿真均完成实际离线解包、安装、SQLite→达梦→SQLite切换、令牌保留、鉴权、同网关工作台、原生SQL和双格式模型生成/缓存复用。使用隔离小快照核验流程，不冒充全量业务模型验收。

- 338项单元/回归测试通过，见unit-tests.log。
- 三份外层归档SHA256逐份通过；分架构包的install.sh/gateway.sh执行权限和无.env/业务SQLite/真实连接文件边界通过。单架构manifest和镜像指纹在实际安装中核对。
- 本机实际完整SQLite快照启动了独立Compose项目data-gateway-local，MCP18002、工作台18788健康，50工具/原生CTE窗口SQL通过；目录报告1047可读表。local-mcp.json为实际MCP结果，local-doctor.json为实际SDK预检。
- 同一镜像支持 `--backend sqlite|dameng`；状态卷按项目与后端隔离；令牌和配置保留。doctor默认不连接达梦，显式 `--connect` 才执行SELECT 1 FROM DUAL。

## 修复及边界

实际已安装wheel的模型worker曾将整份site-packages放进PYTHONPATH，导致PyPSA错用根环境pandas2。已改为只传递应用源码路径；doctor现在运行实际worker：pandapower3.4.0/pandas2.3.3、PyPSA1.3.0/pandas3.1.0。旧eee241b0候选包为已否决产物，不交付。

单架构临时目录复制脚本曾丢失执行权限，已改为保留文件模式并重新打包；实际归档验证和重新解包安装覆盖此问题。

达梦模式提供48工具；原生SQL文本适配尚未实现。当前模型构建需要一致SQLite快照，实时达梦一致模型快照适配未完成。不能因镜像包含SDK就声称两后端业务等同。SQLite快照配对预检只读控制元数据，139GB文件完整性另由传输SHA256核对。

amd64使用本机ARM64上的Docker仿真；研发服务器实际安装、网络、账户权限和性能尚待现场验证。达梦切换演练使用测试连接配置，不能作为真实达梦连通证据。既有18000容器和18001/18787开发服务保持原部署。
