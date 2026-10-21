# 网关测试与 capstone 接入

本项目提供语义数据、通用统计和测试驱动。capstone负责正式智能体编排、专题判断及业务报告。本项目尚未部署，不保留被新接口覆盖的旧调用形式。

## 主要验收目标：发现能力后构造数据请求

capstone通过标准MCP的tools/list获取工具定义，再调用find_operation_data发现对象和指标。每个候选包含口径、单位、来源、语义确认状态及query_capabilities。后者说明可调用工具、支持的统计量、分组、实际输入粒度、阈值要求和限额；应用据此选择数据、时段及统计组合。专题拆解、同期选择、历史基准和结果解释由capstone执行，网关不返回固定的“今夏分析步骤”。

调用方应先核对对象范围、指标、单位及语义确认；候选有歧义时不能自动认作全国数据。availability只是配置状态，live_data_verified=false不承诺某时段有数据。按业务需求生成查询后，检查实际回应是否包含需要的统计字段、完整的时间覆盖及正确来源。MCP调用成功、缓存命中、合成输入通过，均不能代替真实业务数据就绪。

发现驱动的客户端验证不预置data_ref或专题查询列表，从实际发现结果中构造查询并核对返回：

```sh
uv run --locked python scripts/validate_discovered_requests.py --gateway-config examples/synthetic/gateway.json --object-name 合成测试电网 --start-time 2024-07-01T00:00:00+08:00 --end-time 2024-07-03T00:00:00+08:00 --output-dir tmp/discovered-synthetic
uv run --locked python scripts/validate_discovered_requests.py --gateway-config config/gateway.example.json --query 用电 --start-time 2026-06-01T00:00:00+08:00 --end-time 2026-09-01T00:00:00+08:00 --output-dir tmp/discovered-demand
```

可用--mcp-url连接已有标准MCP HTTP端点；--resolution选择需要的粒度，--threshold由调用方指定，未指定时客户端不请求超阈值统计。这个确定性客户端验证发现信息能否形成正确请求，不实现自然语言意图拆解。capstone接入时应验证其智能体依据相同发现信息能否自主完成拆解。

产物分别记录construction_status（能否构造请求）及每项data_support（实际数据支撑），并保留发现信息、原始arguments与MCP回应。检查身份/单位、统计字段、极值时间、期间窗口、逐组连续覆盖、源采样粒度、阈值和缺点。数据不足保留partial/unavailable，不能仅凭schema通过判为可用。

[合成发现验收](validation/discovered-synthetic/report.md)：自动发现负荷和电量，正确区分可用统计量，仅标记synthetic_only。[全国需求离线发现验收](validation/discovered-demand-offline/report.md)：候选映射与数据未就绪，返回unavailable。真实应用数据是否就绪独立记录为real_application_data_ready；当前均为false。后续真实capstone的专题拆解质量仍需在capstone项目验证。

### 校验capstone拆解出的标准MCP请求

capstone可将已形成的get_operation_statistics参数原样导出为JSON，顶层为queries和可选cache_mode，无需增加网关专用的专题计划格式。客户端先进行标准MCP发现，再逐项核对data_ref、统计量、分组和阈值条件；按请求自身窗口执行，保留其原始序号。

```sh
uv run --locked python scripts/validate_discovered_requests.py --gateway-config examples/synthetic/gateway.json --requests-file examples/validation/application-requests-synthetic.json --output-dir tmp/application-requests
uv run --locked python scripts/validate_discovered_requests.py --mcp-url http://127.0.0.1:8000/mcp --requests-file /path/to/capstone-exported-arguments.json --output-dir tmp/capstone-requests
```

文件模式不需要--start-time/--end-time，窗口、统计量、分组和cache_mode均取文件。省略的默认参数从MCP schema和发现结果的default_statistics补齐；requested_arguments保留原输入，arguments记录实际发出的请求。query_capabilities.default_statistics来自实际服务模型，避免客户端猜测。

未知data_ref、未声明统计量、缺少阈值或非法时间窗口会在construction_gaps逐项列出，其余请求可继续执行。这些是客户端依据发现信息作出的拒绝，不伪装成源服务缺数据。若网关整批拒绝（如组数超限），保留原始回应及batch_rejected并说明rejection_scope=batch；应用可依据发现限额重新组织请求。

facts.json的request_index与输入queries下标对应，报告分别给出请求是否可构造、每项输入的数据支撑及缺口。默认只要求的max/sum等字段也能独立验证；空分组按实际valid_points判断，缺数据保留partial。未知语义、合成输入和真实输入继续分别标记。

[应用请求合成验收](validation/application-requests-synthetic/report.md)验证不同窗口/统计字段与缺失历史输入，属于测试样例，不是capstone运行记录。[全国请求离线核对](validation/application-requests-demand-offline/report.md)中负荷查询未接入，电量sum因可加口径未确认而被发现能力检查拒绝。恢复实际映射后可用相同流程重新核对capstone导出的请求。

缓存与耗时检查属于辅助验收；下述全工具和长窗口测试继续用于排查接口、统计及性能问题。

## 离线验证

```sh
uv sync --locked
uv run --locked python scripts/validate_gateway.py --scenario examples/validation/summer-statistics-synthetic.json --output-dir tmp/summer-statistics
uv run --locked python scripts/validate_gateway.py --scenario examples/validation/national-demand-offline.json --output-dir tmp/national-demand
```

第一条场景使用明确标识的合成负荷与电量，验证基础序列、分组和期间统计、混合状态及缓存命中。第二条禁用远端访问，按全国用电数据要求发请求，验证未接入时的回应；它不会生成真实全国指标。

每个输出目录含report.md、facts.json、evidence.json、series.svg和实际发现的mcp-tools.json。测试事实不等于capstone的正式业务事实模型；evidence包含实际MCP请求及响应，可直接参考arguments复用。

[已生成合成验证](validation/summer-statistics-synthetic/report.md)；[已生成全国需求缺口验证](validation/national-demand-offline/report.md)。passed_with_gaps表示契约检查通过但存在缺口，需继续检查data_path_validated及每项status。

## 整夏窗口月度缓存验收

```sh
# 默认92天、1分钟采样，每次使用隔离临时数据与缓存
uv run --locked python scripts/validate_monthly_cache.py --output-dir tmp/monthly-cache
# 更快的回归，其他验证步骤相同
uv run --locked python scripts/validate_monthly_cache.py --step-minutes 60 --output-dir tmp/monthly-cache-quick
```

脚本启动真实MCP stdio服务，完成冷读、跨月补取、阈值/分组复用、bypass、refresh后其他窗口补取、整夏窗口、进程重启、电量sum及容量淘汰。期间和每组统计与独立输入计算核对；输出facts.json、evidence.json和report.md，失败退出码为1。输入JSON和SQLite仅存于临时目录，执行完删除。

[已生成92天/1分钟验收](validation/monthly-cache-synthetic/report.md)：132,480个采样点，62项检查通过。耗时记录为本机合成基线，不代表远端吞吐或全国业务验证。缓存字节数见facts.json的cache_usage，按JSON内容计算。

## 本机HTTP验证

终端一启动：

```sh
export DATA_GATEWAY_TOKEN='本机测试令牌'
uv run --locked data-gateway --config examples/synthetic/gateway.json --transport streamable-http
```

终端二设置相同令牌，再连接真实MCP客户端：

```sh
export DATA_GATEWAY_TOKEN='本机测试令牌'
uv run --locked python scripts/validate_gateway.py --scenario examples/validation/summer-statistics-synthetic.json --mcp-url http://127.0.0.1:8000/mcp --output-dir tmp/summer-http
```

capstone使用相同MCP地址和Bearer认证，初始化后list_tools获取当前schema。当前统计工具仅接受queries列表及cache_mode；单项查询也传一个列表。时序工具仅提供源采样序列，分组计算集中到统计工具。

## 全国用电分析需要的数据请求

capstone先确定对象范围、期间和比较口径，再发现实际数据引用。可参考[请求样例](../examples/validation/national-demand.request.json)，当前以grid.load和grid.consumption_energy表达基础需求，分别请求本期和同期的日统计。日期是演示窗口，不是网关内置的“今夏”定义。

- 负荷：日最大、最小、样本均值、极值时刻和有效点数；summary提供期间汇总。
- 电量：已核实可加桶的日sum及期间sum。日均电量应基于完整自然日的日累计，不能把分钟桶的mean当作日均电量。
- 阈值统计：调用方指定数值阈值；above_days是有过超阈值样本的日期数，不是连续持续时间。
- 同期和历史基准：同一工具指定不同窗口，分别返回结果。跨期解释和专题判断由capstone完成。

每个query返回独立result，保留质量、来源和统计口径；不会自动把各省峰值相加构造全国峰值。当前全国基础映射未接入时，应保留unavailable及原因。

## 缓存核对

cache_mode=use复用已读取的月度采样区间；refresh先清除涉及月份再按本次窗口取源，失败不返回旧成功；bypass不读写。检查每项result.provenance.served_from_cache以及result.calculation.cache中的hit、status、storage、age_seconds、ttl_seconds、expires_at、reused_months、fetched_intervals和months。批次calculation.cache_hits给出命中项数。served_from_cache表示用过缓存，hit表示全部输入来自缓存，部分复用为partial_hit。每次返回新request_id，并用source_query_ids/source_queried_at保留混合输入来源。

默认缓存1年，可配置一周、一月、一年或不过期；完整和partial使用同一配置，失败和不可用结果不缓存。默认SQLite持久化LRU，重启后复用，有条目和JSON内容字节预算。配置含data_revision可标明源数据修订；无源版本时TTL只限制陈旧时间，需要新结果时用refresh。

## 研发网恢复后的验证

当前研发网未连接，本次不进行远端复测。[原有真实链路证据](evidence/2026-10-21-epri-mcp.json)保留为历史观察。恢复连接后可运行summer-statistics-epri场景，仍按未知含义指标验证协议与缓存，不称为全国负荷。日期与样本窗口均可由场景JSON调整。
