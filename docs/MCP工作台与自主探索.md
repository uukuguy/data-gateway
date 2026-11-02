# MCP 工作台与自主探索

## 启动

`make workbench-database`

打开启动时打印的网络工作台地址（端口18787）。默认config/gateway.database.sqlite.json；覆盖配置/端口：`make workbench-database WORKBENCH_CONFIG=path/to/config.json WORKBENCH_PORT=18788`。验证记录存runtime/workbench/runs，案例存runtime/workbench/presets/mcp-cases。业务SQLite仍只读外置；工作台无需模型密钥。

## 独立验证路径

1. 能力总览查看实际发现的工具，按业务类别进入验证。可发现不代表数据完整。
2. 语义目录按中文业务名称搜索，查看表、字段、对象定义与声明关联；选择表后构造查询或剖析样本。
3. 查询预检展示请求指纹、目录规模估计、字段业务上下文与连接风险；使用预检结果进入执行。
4. 结果区查看业务数据、partial/缺口、来源；展开完整响应或下载证据ZIP。达到返回上限必须缩小范围，不能当全量。
5. 保存名称/工具/参数为案例，载入后再次执行。已有调用可从验证记录回看。复杂参数支持JSON，普通参数由实际Schema生成表单。

原有智能体分析页面保留在/analysis。

## capstone 的自主探索

先调用discover_business_services。可以沿对象的exploration入口下钻，也可search_data_catalog→describe_data_table直接查未预置业务表族。表和字段含中文源定义、对象/量测映射、字典及关系证据；缺失解释保留未核准，不强行限于已注册业务对象。

prepare_data_query/execute_data_query提供结构化只读关联与聚合；profile_data_table给出有界样本质量；check_data_relation核对有限样本关联基数。结构化接口支持2等值连接、30条件、40输出、1000返回行/2MB；复杂SQL可改用prepare_readonly_sql/execute_readonly_sql，由SQLite原生执行CTE、窗口、子查询和多表关联，无需网关LLM。取数策略由智能体自行编程，扫描计划仅作信息。结果携带语义上下文，业务可加性与单位转换不自动推断。

覆盖证据可用get_metric_coverage_report按需生成，再用list_metric_coverage_index检索；按快照隔离，只证明已查询范围。align_object_metrics提供共同时间桶的独立样本统计，缺测不填充、来源不合并。

## 验证边界

当前SQLite数据库模式50项适用工具；本地SQLite HTTP和真实浏览器验证见[验收记录](validation/semantic-exploration-2026-10-25/README.md)。旧18000服务和旧离线包未升级；达梦联网复验及capstone实际自主验收另行推进。

## 不知道必填参数时

常用曲线：选择“对象指标曲线” → “选择对象和指标” → 输入名称关键词并选定对象 → 按中文指标名称搜索并选择 → “查询可用历史日期” → 选择真实记录起点的5分钟 → “发现并选择数据来源” → 执行验证。引用、编码和时间格式由页面带入，不需要写JSON。

区域、资源类型、通道、数据表、字段及统计项均提供选择器；表查询可以勾选字段、添加条件生成request。时间控件明确为北京时间，未默认今天有数据。可选技术参数默认折叠。换表清除旧字段/条件，换指标或时间清除旧来源；批量来源选择也按窗口失效。

原生服务接口与复杂连接/聚合仍保留高级JSON入口，并标明用途和前置发现流程。见[参数获取验收](validation/workbench-parameters-2026-10-25/README.md)。

工作台各页顶部显示实际MCP服务地址和传输方式，HTTP连接支持复制地址。默认部署使用HTTP；页面显示网络用户可访问的MCP地址，内部连接地址与对外地址分别配置。stdio仅通过显式研发入口使用；工作台自身18787地址不是MCP端点。

默认网络启动方式和认证说明见[网络部署与连接](网络部署与连接.md)。

工具按后端配置发布，以discover_data_capabilities的published_tools和实际MCP清单为准。数据库量测使用对象→指标→来源→曲线；总线原生入口只在总线提供者启用时发布。见[后端隔离验收](validation/backend-isolation-2026-10-25/README.md)。

## 表级自主探索与原生 SQL

语义目录已支持字段中文名、未导入声明及readable_only筛选。表描述提供真实索引、源/存储类型、宽表布局和可执行后续动作；完整说明与代码示例见[智能体表级自主探索与SQL取数](智能体表级自主探索与SQL取数.md)。结构化查询与原生SQL两种入口并存；后者不受两连接DSL限制。

## MCP 使用指引与工具自描述（2026-10-27）

工作台以当前网关自描述接口为必需能力，无旧版兼容分支。缺少 discover_gateway / describe_gateway_contract 时提示部署版本不匹配并停止工具执行。

- **使用指引**：左侧导航进入，按需从MCP读取共同规则、业务概念和版本化Schema；刷新能力使旧契约失效。
- **工具契约与使用指引**：工具验证的请求区展开后读取，查看用途、输入来源、组合条件、输出边界及完整Schema。Schema查询可载入工具验证。
- **使用建议与错误处理**：结果区保留错误码、原因及请求追踪号，展示纠正/重新发现/前置条件/运维策略。服务建议操作只载入参数，点击“执行验证”才调用，不自动重试。
- 工具属性来自实际MCP annotations；完整请求响应、契约查询和失败证据仍可在验证记录中追溯。

研发环境18003/18789用于先行验证；应用固定联调18001/18787从独立发布副本运行。更新完成以固定联调复验为准，Capstone连接地址与认证不变。
