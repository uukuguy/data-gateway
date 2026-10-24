# capstone本地网关部署验收

2026-10-23。使用双架构离线部署包实际解压/校验/导入，运行arm64镜像。

- Compose项目data-gateway-capstone，容器data-gateway-capstone-gateway-1，健康状态healthy。
- 镜像data-gateway:0.1.0-arm64，ID sha256:904cda2341cdccd3216d22aabb3d94aab8f1d06e8f1e5bd194af88d9dcef3093。
- 宿主MCP http://127.0.0.1:18000/mcp；capstone_default内 http://capstone-data-gateway:8000/mcp。
- 四张源CSV只读挂载，扫描同步52方法及11486条元数据，事实与网关一致。
- 从capstone-api-1、capstone-worker-1、capstone-worker-native-1、capstone-worker-pypsa-1内部，通过真实HTTP MCP初始化、tools/list、tools/call成功发现12工具、4服务、52方法、4表11486记录。
- capstone API容器按源键查询北京电网并成功取到1条历史量测；单位仍未知，结果partial，source_access=succeeded。
- 认证通过受保护输入传入验证进程，未写入证据；连接文件与.env权限0600，均位于Git忽略runtime目录。
- 本机原8000/8787服务仍正常；capstone其他阶段容器与配置未修改。

本项验证服务部署、容器网络及标准MCP调用；capstone应用/Domain Pack的正式Authority注册与业务验收另由其项目执行，不把网络探针当作应用已完成接入。

容器内协议探针使用Python标准库，无需向capstone镜像安装MCP SDK。原始安全事实见同目录各容器JSON及gateway-scan-facts.json。
