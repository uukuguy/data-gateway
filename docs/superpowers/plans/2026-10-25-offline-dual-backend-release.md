# 双架构双后端离线部署实施计划

用户授权：amd64研发服务器、arm64本机；服务启动前用参数选择SQLite或达梦。沿用已确认Docker离线交付及配置/状态/凭据分离设计。

## 交付

- 双架构镜像包含最新业务/50工具探索、模型服务及独立锁定pandapower3.4.0/PyPSA1.3.0、dmPython2.6.1；Linux镜像使用原生DPI。
- install.sh校验并导入本机架构镜像，gateway.sh提供configure/start/stop/status/logs/doctor；--backend sqlite|dameng在启动前选择。首次安装可只导入镜像，不强制连接数据库。
- Compose两后端覆盖文件和完整配置模板；快照只读外置，达梦凭据独立只读挂载，状态卷按后端隔离；MCP/工作台共用后端及令牌。
- 启动预检配置/只读快照配对/凭据结构和可读性/驱动SDK；可显式连接探测，失败不冒称业务数据在线。
- 程序包不包含业务SQLite、真实.env/令牌、凭据或本地运行记录；唯一发布标识和源码指纹，--skip-build不能装入旧源码镜像。

## 验收任务

1. 先写参数选择/预检/安装环境保留/包白名单及版本校验测试，再实现container_cli、doctor、安装控制脚本和后端模板。
2. 构建两架构、锁定依赖并实际加载SDK/dmPython；根据源指纹导出镜像及SHA256，生成合并与分架构离线包。
3. 在独立测试项目/端口实际运行SQLite HTTP/MCP/原生SQL/工作台，验证重启持久化、后端切换和失败预检；达梦模式验证驱动与配置/服务启动，联网条件允许时做只读源探测。amd64为本机仿真，研发服务器现场另验。
4. 通过实际解包、install、start/doctor流程验证离线程序包；arm64在本机独立端口保留可用实例。现有18000旧容器及18001开发服务保持可用。
5. 更新部署说明/证据/WORKLIST及活动恢复点，不把现场amd64或未取得的数据标为完成。

## 文件责任

deploy/{install.sh,gateway.sh,compose*.yaml,.env.example,config,README.md}为安装/启动契约；src/data_gateway/{container_cli.py,deployment_health.py}为容器参数和预检；scripts/build_container_package.py为源码/依赖/镜像指纹和离线包；tests与本次validation目录为证据。
