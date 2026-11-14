# 三区研发与内网联调最新源码部署

- 发行：`0.1.0-20261109-mcp-identity-d52c349ddb39`。
- 镜像：`data-gateway:0.1.0-20261109-mcp-identity-d52c349ddb39-amd64`。
- 工作台代码指纹：`655d35befa56`；发行标签末尾是构建输入指纹，二者口径不同。
- 使用最新源码和wheel，在66已有依赖镜像上构建，通过release_check，再将同一镜像传至63。
- 部署控制在容器中执行，不依赖宿主Python；私有检查日志仅存各内网主机。
- 隔离候选状态验证成功后切换gateway/workbench；保留原配置、环境凭据、注册策略、实例UUID及缓存卷。active配置指纹按新版本规范化，失败回退原active与Compose基线。
- 两个实例的标准握手name均为`sgai-grid-data-gateway`，title分别为`电网运行数据网关 · 三区研发`和`电网运行数据网关 · 内网联调`。
- 本地真实握手及身份6项测试通过。远端验证包括候选与正式握手、tools/list、健康检查及工作台版本；不代表真实源业务覆盖或完整Capstone报告验收。
- 脚本与技术回执：`runtime/releases/mcp-identity-20261109/`；宿主备份在原状态卷`update-backups/mcp-identity-20261109/`。
