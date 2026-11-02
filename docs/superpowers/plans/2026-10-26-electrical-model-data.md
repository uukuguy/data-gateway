# 电气模型数据契约实施计划

**Goal:** 在 data-gateway 提供可分页、可追溯的电气接线数据，并为计算产物提供稳定元素映射。

**Architecture:** 保留旧投影；新增纯源接线适配器及冻结SQLite读索引，复用现有模型任务执行器。共同基线采用实际选取源记录内容摘要。应用负责绘图及结果保存。

**Tech Stack:** Python3.12、SQLite、现有MCP/Pydantic与双引擎隔离环境。

## 约束

- 仅修改data-gateway；以当前工作区为基础，保留此前未提交内容。
- 新端口保留源槽位，角色未知为null；源连接与计算母线分开。
- 按用户D30：SQLite/达梦均捕获读取结果；事务一致性作为高级功能，不作为本期门槛。
- 源内容冻结、独立流游标、首次子请求校验版本、TTL与容量限制。
- 不更改运行联调实例，先独立真实HTTP验收，再按已有发布流程更新。

## 任务与验证

- [x] 1. `electrical_structure.py`：从source_records创建devices/ports/connectivity_nodes/connections/device_relations/groups/boundaries/issues；测试 FIRST/SECOND、重复节点、绕组、多站归属及缺接线。先运行失败测试，再实现。
- [x] 2. `electrical_views.py`：冻结基线、持久化索引、独立流分页、受约束下钻、任务恢复与错误码；测试跨页重试、错游标、源变化后旧视图、过期及重启。
- [x] 3. `network_models.py`、`service.py`、`server.py`、`tool_profiles.py`：注册open/read、能力发现与任务路由，保留旧接口。标准MCP调用测试及schema导出。
- [x] 4. `model_element_map.py`、模型导出：实际引擎表索引到源/场景对象映射、端点及归并成员；原生文件回读后验证，附模型包。计算表示只在可追溯产物具备映射时发布。
- [x] 5. 独立HTTP读取真实SQLite站点/分页及错误样例；更新契约回复、工作清单、journal与checkpoint，记录已发布和未实现边界。

执行测试：`.venv/bin/python -m unittest discover -s tests -p 'test_electrical*.py' -v`，随后模型/工具发现相关回归。实际基线验收以独立服务与脱敏证据为准，不运行全量无关CI。

结果：本机发布20261026-05；细项证据见docs/validation/electrical-views-2026-10-26/README.md。P06整体仍active，真实运行输入缺口及高级能力另列。
