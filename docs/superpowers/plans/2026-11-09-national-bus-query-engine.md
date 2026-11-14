# 国调可靠查询执行 Implementation Plan

> 按用户“继续”指令在当前会话内执行；不调用额外代理。设计依据：../specs/2026-11-09-national-bus-query-engine-design.md。

**Goal:** 建立独立国调provider的可恢复查询底座，以真实源验收驱动后续公开工具。
**Architecture:** 源适配器与规划/执行分离。SQLite事务保存分页结果、状态与聚合，结果服务端分页读取。
**Tech Stack:** Python 3.12标准库、SQLite、Decimal、zoneinfo；unittest。

## 全局约束

不改现有provider行为，不读取/外发真实业务明细，不用内网组织模型代替国调，不发布语义未核实的量测。大量既有未提交修改保留；本切片只新增独立模块与测试，包构建仅追加独立包路径。

## Task 1：分区规划及数据协议

Files: providers/epri-national-dispatch-bus/src/epri_national_dispatch_bus/{__init__,planning}.py；tests/test_national_bus_query_engine.py。
接口：plan_query(source_fingerprint, start, end, max_window_seconds, timezone, query) → QueryPlan；计划拥有稳定指纹与有序半开分片。
- [x] 写失败测试：跨年且非整日末片、非UTC时区、空/倒置/无时区输入、来源绑定。
- [x] 运行`.venv/bin/python -m unittest discover -s tests -p test_national_bus_query_engine.py -v`，确认尚未实现失败。
- [x] 生成按自然年和最大窗口拆分的分片；严格验证参数并生成确定性计划指纹。
- [x] 运行同一命令，确认规划测试通过。

## Task 2：持久任务、分页取数与聚合

Files: 同包 execution.py；同测试文件。
接口：Page(points,next_cursor,coverage_verified,response_bytes)；QueryEngine.create(plan)、advance(job_id,fetch,source_fingerprint,max_calls,retry_failed)、read(job_id,cursor,limit)、summary(job_id)。fetch(shard,cursor)→Page。
- [x] 写失败测试：不等片均值、失败页恢复、同页重复/冲突、跨年边界、未知质量、单页上限、来源隔离、显式重试。
- [x] 运行定向测试确认失败。
- [x] 实现SQLite事务检查点、独占推进、预算、分组Decimal统计与分页读取。记录响应完成与采样覆盖的区别。
- [x] 运行全部定向测试并独立核对结果；追加发现的边界回归。

## Task 3：接入与可复现证据

Files: provider README.md/Makefile、pyproject.toml、scripts/validate_national_bus_engine.py、docs/WORKLIST.md、docs/status核心文件。
- [x] 执行跨年、失败恢复和不完整覆盖的可复现实验；摘要写runtime/validation/national-bus-engine/。
- [x] 包构建校验独立模块实际进入wheel，原provider仍可导入。
- [x] 保存测试数量、实验范围和未接真实源/未发布工具的边界。

## 后继验收切片

广域源适配和公开MCP接入依赖Task 1–3。随后目录/模型实际性能、量测语义、批量跨年与源端聚合分别验收；未完成部分保持open，不以底座测试关闭整体工作包。


## 本轮源适配扩展（已验证）

新增source.py、java/NationalBusReadBridge.java、scripts/validate_national_bus_source.py及tests/test_national_bus_source.py。Java会话常驻复用，显式UTF-8，限制只读模型方法；Python有界I/O、超时与业务响应规范化。66上用国调返回对象动态绑定厂站/设备，4请求完整回读通过；原始响应只在66。默认编码损坏中文的反例已复现并修正，增加ASCII默认环境的实际Java回归。

新增acceptance/user-query-cases.json，记录两份指令的38个意图。用户明确仅复用问法/查询形态，实际条件和期望值使用国调源；所有自然语言用例保持not_run。

完整目录、模型持久查询任务、量测语义、源端聚合与公开MCP仍是后继工作，不以本计划底座完成视为整体提供方完成。

## 当前交付目标：工作台可操作（用户2026-11-09明确继续至创建完成）

- 原生注册三个工具集：目录与服务预检、模型/原始量测获取、结构化查询与任务结果；全名national前缀避免冲突。
- provider工厂从实例tool_connections读取独立连接及状态路径，不新增宿主业务配置字段。
- SDK在独立只读桥接进程中复用，HTTP仅监听Docker主机内部地址，独立令牌。网关/工作台复用相同provider包及契约，不替换实例凭据或现有provider策略。
- 工作台沿用工具集管理、手动验证和调用记录页面，能看到新提供方并实际查询、推进/取消任务、分页查看结果及故障。
- 验收包含注册/契约、真实MCP、工作台浏览器操作；真实业务只留66。

## 量测主线核查与修复（2026-11-09，用户明确最主要业务数据）

- 核对随包MeasDataUtil：isNull=1表示非空数值解析成功；0表示空或转换失败。只解释数值存在，不提升为工程质量合格。
- time来自源create_time，collectTime来自独立collect_time列；保留双时间与异常提示，不用采集时间替代查询轴。
- 原生量测返回Map以对象JSON作为键，经Java规范化为严格JSON字符串键，保持原对象身份和数值。
- 请求显式raw dataType=0、interval=1、采样分钟；范围半开、跨年分片、预算、进度、暂停/恢复、后台推进及取消。
- 指标定义按对象基础表读取；字典/响应未给单位则明确unknown，不猜单位、不换算。
- 候选桥接上有界核对旧异常日期、近期、分钟/15分钟、真实跨年边界、原始与规范值；通过后新增量测工具集并在工作台验证。
