# 统一数据库后端验收记录

2026-10-24：同一 DatabaseBackend 通过 DamengDriver / SQLiteDriver 提供目录、参数化记录查询、时序和共享统计。数据库配置发现16项MCP工具，保留服务总线模式与独立元数据来源。

## 全量本地快照

- 构建开始19:26:53，完成20:31:42，约65分钟。
- 1047表、299078399行、3820分片全部提交；两库版本和清单一致。
- metadata.sqlite：30879744字节；data.sqlite：139258855424字节（约139.26GB / 129.70GiB）。
- 输出：runtime/sqlite/full-20261024；manifest.json为完整构建清单。
- 每片SHA256及实际解码行数核对，分片事务续建；两库最终SQLite quick_check通过。
- 20:32完整快照MCP验收通过：目录、复合键、业务字典、单位、分钟和秒级点、共享统计。验收未联系远端数据库。证据full-snapshot/verification.json及full-snapshot/mcp/。
- 窗口抽查不证明连续三年均有数据；保留源数据缺口和2026既有质量备注。

## 驱动与容器

较早的真实SQLite子集/达梦JDBC同窗口对照通过，见sqlite-mcp.json、dameng-mcp.json及summary.json。新Linux dmPython适配因网络不可达尚未完成远端查询复验；两架构dmPython导入检查通过。

amd64（仿真）/arm64镜像均在network=none下通过真实子集MCP；见container/amd64.json、arm64.json。Compose外置SQLite只读挂载和HTTP MCP通过，见container/compose-sqlite.json。完整快照Compose检查另见container/compose-full-sqlite.json。

程序离线包：dist/database-container-deployment/data-gateway-0.1.0-linux-amd64-arm64.tar.gz及.sha256，约208MiB。不包含业务数据库，amd64/arm64共用外置数据。Compose使用compose.sqlite.yaml覆盖配置，缓存独立可写。

181项回归通过；新增打包载荷检查通过。独立审查代理无法启动，不计审查通过。现有capstone服务未切换到新数据库配置，应用正式业务验收仍单独跟进。
