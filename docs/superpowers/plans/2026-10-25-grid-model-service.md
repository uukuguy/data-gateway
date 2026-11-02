# 电网模型服务实施计划

**Goal:** 七个已确认范围、双引擎原生模型及独立MCP获取。
**Architecture:** 只读源适配→带证据规范模型→双引擎导出→持久化任务/缓存→MCP分块获取。
**Tech Stack:** Python、DatabaseBackend、pandapower、PyPSA、MCP。

## 约束

沿用国网范围，不补造单位/状态/阻抗/注入。缺参数模型只能标拓扑用途；严格power_flow请求必须报缺口。源快照、参数版本及规则进入缓存键。所有源设备的导出/排除有清单。当前工作区已有用户状态修改，原地实施并保留。

## 步骤（本会话内顺序执行）

- [x] 1. 源审计：核查实际参数、状态字段和量纲；存储审计证据。
- [x] 2. 测试先行：tests/test_network_models.py覆盖范围、未知状态/参数、严格拒绝、任务与分块哈希/隔离；先运行确认缺实现失败。
- [x] 3. src/data_gateway/network_model_source.py：批量只读源设备/拓扑适配，区域筛选、预算/版本检查、缺口清单。
- [x] 4. src/data_gateway/network_model_export.py：SDK原生导出/再加载，未知参数保留NaN且禁止宣称计算可用。
- [x] 5. src/data_gateway/network_models.py：独立缓存、任务并发合并/原子发布/重启失败/过期与容量。
- [x] 6. contracts/service/server/tool_profiles：配置和六工具注册、能力与错误一致。
- [x] 7. scripts/validate_network_models.py：MCP发现、七范围两格式、任务轮询、分块校验并SDK加载；独立目录无共享路径依赖。
- [x] 8. 完整回归、HTTP实例更新与真实验收，更新文档/schema/状态/证据。若源数据阻塞计算模型，明确记录，继续完成可独立实现的交付功能。

## 验证命令

`uv run python -m unittest discover -s tests -p test_network_models.py -v`
`uv run python -m unittest discover -s tests -q`
`uv run python scripts/validate_network_models.py --help`
`git diff --check`

## 实际结果与未完成范围

291项测试、七范围14项真实HTTP和华北两项stdio获取/哈希/SDK/设备检查通过。以上步骤完成当前源条件下的拓扑交付实现；不代表原目标中的完整电气模型完成。源审计及用户确认表明参数/状态缺失，可信母线归并、完整电气参数转换、计算验证、实时达梦模型构建仍未完成，P06 active。另一实体机、capstone自主消费及新双架构包未验证。独立审查代理因工具模型配置不可用，改为自查和测试。

## 初期演示扩展（用户授权）

目标：保留严格真实模型检查，同时显式请求demo_power_flow生成可执行的演示场景；不把默认补值冒充源事实。网关只交付模型，求解只在验收客户端执行。

- [x] 测试先行：现有隔离开关/接地设备适配、原始参数保留、显式演示模式、原始拓扑不变、两SDK实际潮流和线性优化执行、假设逐项可追踪。
- [x] 源适配：新增DIS/GROUNDDIS，读取可用线路/变压器参数表；缺表不补造源记录；记录远端一次只读探测。
- [x] 演示组装：源节点依据明确演示开关策略归并；保留全部可映射支路；三绕组通过显式星形演示模型跨引擎表达；各电气岛配置明确标为合成的平衡源和低负荷场景，孤立节点单列，不伪装为真实注入。
- [x] 参数、状态、额定限额与成本假设来自版本化配置，记录源缺口、每元素假设、排除和源节点映射。只在显式演示请求使用，严格模式继续拒绝不完整模型。
- [x] 双格式原生导出、MCP发现/构建/质量/缓存一致。power_flow_ready针对所选演示场景，real_power_flow_ready=false、demo_only=true、source_gaps独立报告。
- [x] 客户端下载/哈希/加载后执行pandapower runpp/rundcopp、PyPSA pf/optimize；七范围双格式真实图验证。全库回归、更新运行实例与证据。capstone仍负责应用计算。

初期演示扩展结果：七范围14项HTTP及华北两项stdio在共同SDK基线完成客户端AC潮流/线性OPF；299项回归。可选展示分层及默认未分层通过真实HTTP验证。真实源参数补导失败，保留缺口，严格真实模型/P06整体仍未完成。
