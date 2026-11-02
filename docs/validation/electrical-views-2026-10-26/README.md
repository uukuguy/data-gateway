# 电气结构及模型元素映射验收

2026-10-26。本机联调发布20261026-05，SQLite实际52工具；源码研发同步。Capstone代码未修改。

## 已验证

- 新增open_network_model_view/read_network_model_view，八个独立记录流、源端口/派生端口、未知状态、绕组构成关系、来源及问题记录。
- 实际华北和华东使用同一接口；本机联调华北站点188设备/186端口/75连接节点/180连接/26构成关系，49页读取完成。华东站点67设备/99连接。缺口保留，不补造连接。
- 独立HTTP华东演示模型3310个实际引擎元素均有映射，源映射缺失0；计算结构998母线、3768端口及连接，共同源基线一致。此实际大模型仅构建/回读/映射验收，没有执行求解；小型确定模型双引擎计算测试另验。
- 新增20项契约/映射测试、已有17项模型服务测试、17项演示/场景测试、6项工具发布和4项旧拓扑测试通过。1092份实际清单、记录和页通过数据schema核验。
- 三绕组构造器忽略自定义source_id的行为已复现并修正；导出后原生回读保留源变压器身份。
- 本机固定发布源码摘要与当前src一致；真实认证MCP发现、数据库取数及新接线分页验证通过。认证与连接地址沿用。

## 证据

- report.json：两个实际范围及华东演示产物映射、版本和计数。
- north-station.json / east-station.json：实际局部视图和全部记录流。
- tools.json：独立验收服务的实际工具schema；因未配置统计缓存少1个覆盖索引工具，共51项。
- integration/report.json / tools.json：固定联调服务实际52工具及新接口验收。
- delivery.json：发布源码摘要和验证范围。
- concurrent-read-failure.json：并行启动两个源扫描时触发原20秒单查询预算的失败记录；改为串行复测通过，未通过增加预算掩盖失败。

## 明确边界

源结构冻结是对本次读取结果固定内容；数据库事务一致性未验证。按用户D30，一致快照为高级能力，不作为当前低频更新库前置条件；达梦路径已解除阻挡并有本地策略测试，但本次断网未做真实达梦新增接口验证。

当前仅站点及设备下钻；电压层/间隔独立分区、强一致抽取、完整真实工况及通用新模型适配器后续独立验收。演示模型始终demo_only=true。缓存满/过期视图需重新打开。独立审查代理因工具模型配置错误无法启动，本轮进行了逐项代码自查和上述验证。

复测命令：

```sh
.venv/bin/python scripts/validate_electrical_views.py --build-mapping
.venv/bin/python scripts/validate_electrical_views.py --connection runtime/connections/local-integration.json --scopes north --output docs/validation/electrical-views-2026-10-26/integration
```

应用按docs/superpowers/specs/2026-10-26-purpose-grid-model-capstone-response.md接入；绘图、Authority求解、结果保存及着色由应用实现。
