# Bus 服务端组合计算实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [x]`) syntax for tracking.
> 当前会话由root顺序推进；仅在获得适用授权时委派，不因本模板自动启动多agent。

**Goal:** 在网关侧完成常见跨指标、分组和多周期计算，以引用返回紧凑结果，避免客户端搬运全量数据后临时编程。

**Architecture:** provider内新增纯运算模块、受控输入校验及引用绑定，延续既有不可变制品和显式任务推进。跨批统计使用有界状态与检查点，不通过放宽单制品上限实现。

**Tech Stack:** 现有Python、Pydantic、unittest、MCP绑定与Store；首批不增加外部计算框架。

## Global Constraints

- 设计依据：`docs/architecture/服务总线工具层能力评估与演进.md`，2026-11-06用户已批准。
- 业务代码在`providers/epri-service-bus`；不增加数据库回退，不修改Capstone代码。
- 现有六组24工具行为保留；新增功能通过相应工具集、schema和自描述发布。
- 输入未知单位/来源/关系不得猜测；缺口、重复冲突和失败必须显式。
- 现有单制品5万行、Store存储上限保留；新机制另设总处理、状态、输出、工作量和时间预算。
- 不提供任意SQL/Python执行器，不宣称未经验证的源端下推。
- 保留工作区既有未提交改动；本计划不授权混合提交、远程部署或源服务启停。

## Task 1：跨指标派生

**Files:**
- Create: `providers/epri-service-bus/src/epri_service_bus/derived.py`
- Create: `tests/test_bus_derived.py`
- Modify: `providers/epri-service-bus/src/epri_service_bus/investigation.py`
- Modify: `providers/epri-service-bus/src/epri_service_bus/implementation.py`
- Modify: `src/data_gateway/assets/toolsets/defaults/epri_measurement_data.json`

**Interfaces:** `derive_measurements` 消费有界输入引用、输入角色、显式对象映射和受限运算说明；输出新的dataset引用、参数和质量证据。纯函数与引用绑定分开；具体Pydantic模型在实现首步定稿。

- [x] 写手算测试：差值/比率、真实零值、零分母、缺失、重复冲突、对象错配、时间错位、单位不明及非法操作拒绝。
- [x] 运行新增测试确认因缺功能失败。
- [x] 实现有限操作及严格输入校验；拒绝任意表达式、跨来源和静默插值。
- [x] 注册绑定/schema、父引用与算法参数，更新发现和使用示例；以MCP调用验证输入/输出契约。
- [x] 跑新增测试及现有bus定向回归，验证旧行为与命名空间隔离。

## Task 2：有界分组聚合

**Files:**
- Create: `providers/epri-service-bus/src/epri_service_bus/aggregation.py`
- Create: `tests/test_bus_aggregation.py`
- Modify: 上述investigation.py、implementation.py
- Modify: `src/data_gateway/assets/toolsets/defaults/epri_measurement_statistics.json`

**Interfaces:** `aggregate_measurements` 消费有界引用集合、显式分组映射、时间桶及统计枚举；输出统计结果引用。首批count/sum/mean/min/max，保留归并所需sum/count状态；分位数不伪装成已支持。

- [x] 先写并运行失败测试：不同对象/时间维分组、边界、未知组、无效点、加权归并、组数/输出超限。
- [x] 实现纯聚合与预算，输出质量、参与/未参与样本数和分组证据。
- [x] 绑定工具、schema和文档，验证默认返回引用/摘要而不是全量明细。
- [x] 运行定向回归；检查重叠输入及累计祖先不能重复计数。

## Task 3：多周期比较

**Files:**
- Create: `providers/epri-service-bus/src/epri_service_bus/periods.py`
- Create: `tests/test_bus_periods.py`
- Modify: investigation.py、implementation.py、epri_measurement_statistics.json

**Interfaces:** `compare_measurement_periods` 消费目标/基线引用及显式时区、时间映射；输出逐点变化引用和有界排名，保留两端原始时间及覆盖。

- [x] 写并运行失败测试：昨日/上周同刻的明确偏移、无匹配点、零基线、不同覆盖和时区边界；不默认业务周期可比。
- [x] 实现有限映射与变化统计，保留缺失/单位/质量；禁止隐式插值。
- [x] 发布schema并验证可接select/read工具；旧compare保持不变。
- [x] 跑定向回归并记录参数、算法及预算。

## Task 4：跨批统计执行

**Files:**
- Create: `providers/epri-service-bus/src/epri_service_bus/streaming.py`
- Create: `tests/test_bus_streaming.py`
- Modify: investigation.py、implementation.py、epri_measurement_data.json
- Review integration: `src/data_gateway/analysis_store.py`，优先复用Store，不先修改全局实现。

**Interfaces:** 有界任务消费明确查询计划或选定数据引用分支，逐页推进Task2可归并状态。具体prepare/advance/read接口在子设计中确定；必须返回进度、已消费分块、预算、失败和紧凑统计引用。

- [x] 明确首版状态模型：任务所有权、选定分支、分块身份、冲突策略和提交检查点，首版消费互不重叠的已保存制品。
- [ ] 后续接源页边获取边消费；必须另验证源端契约、失败与时间边界，不属于本轮已保存制品首版。
- [x] 写失败测试：超过5万总样本但每页有界、不同分页等价、重复推进不双计、中断恢复、取消、失败页和输出预算耗尽。
- [x] 实现显式推进与幂等消费，不自动重试失败，不把所有输入加载到内存或拼成大制品。
- [x] 加有界状态/存储和默认输出检查；源端与本地成本分别记录，披露跨请求无事务快照保证。
- [x] 接入首批聚合，验证可中断恢复且结果与手算/小规模一次性计算一致。

## Task 5：集成、自描述与交接

**Files:**
- Modify: `tests/test_bus_investigation_contracts.py`
- Modify: `providers/epri-service-bus/Makefile`
- Modify: `docs/integration/服务总线Provider设计逻辑与组合使用指引.md`
- Modify: `docs/integration/Capstone服务总线调查工具与长程执行指南.md`

- [x] 核对新的工具数量与分组，不再沿用24工具的旧计数；契约/schema/发现同步。
- [x] 用真实MCP会话完成派生→聚合→周期比较→读取紧凑结果链，检查未调用数据库或不必要源请求。
- [x] `make -C providers/epri-service-bus test`通过；新增测试纳入常用入口。
- [x] 指引提供客户端只传引用和分析说明、按需读片段的完整例子，区分源码可用、已部署和真实源验收。
- [x] 生成本机变更与验收证据并更新本机联调，保留配置、凭据和provider开关。
- [ ] 联网后单独安排同步部署；生产数据范围和源端成本用提供方准确样例验证。

## 后续已批准方向

滚动/持续时间/积分/分位特征，以及跨对象事件同时性与领先滞后，分别制定子计划；依赖时间边界与跨批状态稳定。近似分位需明确算法与误差，不用页分位数均值替代。业务因果解释仍由客户端组织。


## 首批本机交付回执

2026-11-06，本机已更新 `0.1.0-20261106-bus-analytics-7302f6ff0d5d`。新增四工具，六组28工具；原对外57工具与provider开关保持不变（本机measurement模式disabled，总线及两个独立provider原为下线）。常用Make入口146项通过；最终定向测试与安装包MCP记录见runtime/validation/bus-server-analytics-20261106/。6万点跨制品逐批统计、恢复/取消及不重复累计已离线验证。候选和原端口精确读取业务SQLite1行及身份/配置保护核对通过。未访问/部署内网，P1及源页流式获取仍待后续。
