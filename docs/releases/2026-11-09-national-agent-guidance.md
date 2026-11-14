# 国调提供方：面向智能体的自描述、工具指导与缺口修复

2026-11-09，已更新66正式网关。国调仍为4组14工具，未新增业务解析代理；配置、实例UUID、原有注册、开关策略及原量测任务保留。63未更新。

## 智能体从哪里获得指导

1. `discover_gateway`的国调provider.self_description：说明业务问题入口、名称定位、厂站消歧、指标检索、数据源绑定、时间范围、执行/数据状态、未知单位与停止规则。来源是provider自己的`self_description.json`，同步至全部4个工具集；不是只写在仓库说明中。
2. MCP `tools/list`及精确契约：工具description、inputSchema参数description明确编码出处。object_ids来自国调模型codes[].ID；metric_id来自对应对象表指标；data_source_id来自有证据的绑定，不能传national-sg来源标签。
3. `discover_national_bus`及无参`discover_national_measurements`：返回具体对象表、查询字段、方法映射及业务流程。
4. 限定对象/指标的`discover_national_measurements`：读取本源既有成功数值证据，返回数据源、证据时间范围与来源指纹。附原始时间窗时，唯一已观察绑定可生成完整prepare参数。
5. 结果`provenance.next_actions`：公共运行时核对参数schema及当前公开工具名；准备结果给出后台执行动作，状态结果给出已存数据读取动作，读取结果给出准确游标续读动作。建议按用户目标选择，不要求重复完整目录发现。

## 北京电网原业务问题的指导链

用户仍只输入：

> 查一下北京电网2021年1月5日凌晨0点到1点的发电有功，列出前10个分钟点，并告诉我这一小时实际查到了多少点。

客户端从提供方指导取得电网模型定位方式，按NAME=北京电网查询；按对应对象表查询发电有功指标；用对象/指标限定量测发现，取得已观察数据源及原始窗口的下一步参数；准备、后台执行、查看完整任务点数及读取前10点。用户无需知道任何内部编码。

正式MCP验证已完成该工具链：唯一绑定返回0021110000；原2021年窗口、sample_minutes=1保持；任务60点，读取前10点。该验证脚本是确定性客户端工具链测试，**不等于Capstone模型已经自主正确选工具**。

## 证据与空结果语义

- 绑定发现使用同一source_fingerprint、method、object、metric的既有源页及其准确请求。必须观察到数值有效样本，空数组不建立绑定；保留证据job、分片、时间窗、采样及SHA256。
- 这只是“已有成功取数证据中的候选”，不是对源端全部数据源的穷举。最多检查200个候选任务、400个源页；扫描截断、多候选或无观察证据均明确返回缺口，不自动选择。
- 已观察绑定不保证用户新窗口有数据；新窗口必须实际执行并报告覆盖。尚无历史成功证据的新对象，当前会报告绑定缺口，源端通用键发现仍待后续能力研究。
- 不将0021110000硬编码成全源默认，也不把历史宽表自动接成回退路径。
- 0点且覆盖未知：state仍可为succeeded，但结果status为partial，附empty_measurement_result缺口；状态及续读同时给出data_status、expected_point_count、point_count、execution_complete与data_coverage。
- partial=false只描述执行状态；它不覆盖明确的采样缺口。旧job c9a482ba74bf42e4b8460cbbc7565a62保留0点，未覆盖或伪造为成功60点。
- 已知来源标签national-sg、provider_id和本源source_fingerprint不能作为data_source_id，在取源前拒绝。未知显式编码不因字符合法就获得绑定或覆盖认证。

## 后台追踪

后台线程复制诊断上下文，重置启动请求的源计数器；每个业务source span携带job_id及shard_index，源证据写入request/span关联。启动调用的source_requests只统计当前调用，任务总数以持久data.source_calls为准。

## 验证及部署

- 74项国调定向测试及6项provider自描述边界测试通过。
- 候选包在66临时状态中完成无源访问预检；构建wheel并核对Python与self_description.json内容。
- 正式MCP13次调用验证：提供方自描述可见、参数来源可见、按真实名称定位、适用指标查找、成功证据绑定、公开下一步动作、60点/前10点、旧空job缺口、来源标签拒绝及后台source span关联。
- 验收脚本：`scripts/validate_national_agent_guidance.py`。原始响应留在66状态卷`validation/national-agent-guidance-20261109/`；本机仅[脱敏摘要](../validation/national-agent-guidance-20261109/summary.json)。
- 工作台已实操限定量测发现，确认唯一已观察绑定及可用prepare下一步；gateway/workbench/bridge均healthy。
- 组件备份与部署记录：66 `/opt/data-gateway/releases/national-agent-guidance-20261109/`。仅更新provider组件并重启gateway/workbench；Java桥接未变。

Capstone应刷新网关契约缓存或重新初始化会话后，用原始业务指令进行新一轮自主调用验收。旧会话缓存的工具schema及说明不能当成新版已生效证据。
