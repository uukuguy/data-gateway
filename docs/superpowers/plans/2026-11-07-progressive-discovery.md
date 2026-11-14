# 渐进发现实施计划

目标：实现已同意的轻量协商、批量契约及原子派发版本绑定，真实客户端首次执行零tools/list。

- [x] tests/test_progressive_discovery.py：先写失败测试，覆盖目录无Schema、分页/修订/授权、批量部分失败/容量/outputSchema缺失、指纹和派发拒绝。
- [x] src/data_gateway/progressive_discovery.py：标准资源传输入口、不可变可见快照、规范指纹、精确有界批量，独立于业务源。
- [x] server.py：握手声明、resource template、派发前meta验证；旧接口保持不变。
- [x] scripts/progressive_mcp_client.py：公开SDK调用与精确Schema本地校验；完整链路计数不触发隐式全量。
- [x] 定向旧接口/鉴权回归、本机构建重载，真实SDK端到端与故障响应验证。
- [x] 固定实际协议文档、样例、版本证据和Capstone接入说明，更新状态记录。

按顺序自主执行，不新增依赖，不改变provider策略，不部署远端，不批量提交现有脏树。

完成证据：docs/releases/2026-11-07-progressive-discovery-v1.md。最终使用标准资源路径，不用query参数，避免当前SDK模板正则处理问号的问题。未提交既有脏树、未部署远端。
