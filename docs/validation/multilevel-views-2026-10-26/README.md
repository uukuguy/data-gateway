# 组合与分层电网验收

本目录是实际SQLite源、真实MCP HTTP验证证据；不包含Capstone界面开发、在线达梦实测或真实潮流求解。

## 数据与接口

- report.json：北三区、南三区、三华、国网四范围的最终研发结构验收汇总。
- rechecked/report.json：北三区与南三区缓存复验。
- remaining/three_hua.json：三华通过的完整概览、下钻路径和局部记录。remaining/report.json保留当时国网首次失败的上下文，不当作整个批次通过证据。
- national/report.json：国网修正查询路径后通过的独立验收。
- integration/report.json：最终固定联调验证结果；以其status为准。
- gateway-electrical-view-v2.schema.json在docs/api；脚本逐响应执行JSON Schema校验。

四范围都验证：独立流分页及无重复、摘要边引用闭包、摘要成员真实线路数量及去重、目录到站点和设备的同版下钻、局部端口连接引用闭包、拒绝错误模型版本。摘要采用源线路厂站端点声明，不推断开关或实际连通。

## 失败、修正与限制

- initial-query-timeout.json：第一轮三华源读取超时。
- remaining/national-sparse-voltage-timeout.json：国网SG_DEV_DIS_B电压筛选超时，源表3164346行，原查询按ID索引扫描。
- sparse-voltage-query-plan.json：改为ID范围SEARCH；纯ID窗口50000，完整记录页最多5000，不提高查询超时。
- integration/preparation-budget-failure.json：小ID窗口造成较多读取轮次，固定08冷准备超600秒；最终09扩大纯ID窗口，保留完整记录预算及空/密集窗口正确推进。

旧失败保留，不能覆盖后声称从未失败。索引仍受2GB容量约束，国网约1.7GB；打开其它大根或大量物化子视图可能淘汰或达到预算。TTL不保证缓存不被淘汰。强一致源快照未实现。

## 相关测试

64项相关测试：电气结构6、冻结视图5、电气MCP6、overview/组合/读取窗口7、元素映射3、原模型17、区域14、工具发布6。最后源读取优化后复跑overview和MCP；原模型在有界读取实现后通过。没有宣称全仓库CI或独立代理审查完成。

复现：

```sh
.venv/bin/python scripts/validate_multilevel_views.py --connection runtime/connections/local-integration.json
```

这会依次准备四个大模型，可能淘汰旧根；单范围使用--scopes north_three等参数。源数据读取只读；认证由既有连接JSON载入，不写入证据。
