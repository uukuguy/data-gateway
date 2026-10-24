# 达梦客户端安装与直连验证（2026-10-23）

- 数据库：192.168.40.222:5236，DM Database Server 64 V8。
- Linux ARM64：实际运行的 capstone 网关容器内 dmPython 2.6.1 登录并执行只读 SQL 成功，见 arm64-probe.json。
- Linux AMD64：amd64 客户端镜像在本机模拟环境中登录并执行相同查询成功，见 amd64-probe.json。
- macOS ARM64：JDBC 8.1.5.45 / JayDeBeApi 1.2.3，经直连原始地址执行成功，见 local-jdbc-direct-probe.txt；ProxySelector 返回 DIRECT，无回环转发。
- 查询结果：登录用户 SYSDBA，11 个可见用户，20125 个可见表。只执行 SELECT 并回滚。
- 初次容器登录报 -70089，确认 DPI 所需 SSL 模块位于包内 dmssl，配置 LD_LIBRARY_PATH 后真实登录成功。
- 初次 macOS JDBC 直连超时；同握手数据经 Python socket 成功、Java socket 超时，JVM 属性显示 socksProxyHost=127.0.0.1 / socksProxyPort=7897。添加数据库精确主机到 socksNonProxyHosts 后直连成功；临时转发已停止。
- 原网关服务健康，scan check 通过：4 服务/52 方法与元数据事实保持对齐。
- 根目录 Dockerfile 已使用新 extra 完成 ARM64 全量构建；两种架构的派生客户端镜像均构建成功。容器相关 4 项现有测试通过。
- 凭据仅在被忽略的 runtime 目录，权限 0600；证据无密码。数据库尚未发布为 MCP 数据源。
