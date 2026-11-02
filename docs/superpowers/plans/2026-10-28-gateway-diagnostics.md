# 调用链诊断第一阶段

设计依据：../specs/2026-10-28-gateway-call-diagnostics-design.md。

1. diagnostics.py：ContextVar隔离调用上下文，MCP _meta关联任务/执行轮次/父调用；JSONL轮转写入，失败不影响业务；受限CLI按任务重建调用链。
2. server.py：FastMCP入口包装全部工具调用，记录开始/完成/取消/异常，并将统一关联ID写入provenance。
3. tests/test_diagnostics.py：先复现模块缺失；验证并发隔离、敏感数据不落盘、错误终态和轮转。
4. 本地相关MCP回归；部署独立版本并用达梦真实MCP验证任务关联、日志及健康状态。保留旧镜像回退。
5. 后续阶段补数据库/缓存span、后台任务关联和关键路径分析；第一阶段不宣称完整前端链已接入。
