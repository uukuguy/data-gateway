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

prepare_data_query/execute_data_query提供结构化只读关联与聚合；profile_data_table给出有界样本质量；check_data_relation核对有限样本关联基数。网关不接受任意SQL，支持2等值连接、30条件、40输出、1000返回行/2MB；更复杂组织由智能体拆成多步处理。结果携带语义上下文，业务可加性与单位转换不自动推断。

覆盖证据可用get_metric_coverage_report按需生成，再用list_metric_coverage_index检索；按快照隔离，只证明已查询范围。align_object_metrics提供共同时间桶的独立样本统计，缺测不填充、来源不合并。

## 验证边界

源码数据库模式41项适用工具；本地SQLite HTTP和真实浏览器验证见[验收记录](validation/semantic-exploration-2026-10-25/README.md)。旧18000服务和旧离线包未升级；达梦联网复验及capstone实际自主验收另行推进。

## 不知道必填参数时

常用曲线：选择“对象指标曲线” → “选择对象和指标” → 输入名称关键词并选定对象 → 按中文指标名称搜索并选择 → “查询可用历史日期” → 选择真实记录起点的5分钟 → “发现并选择数据来源” → 执行验证。引用、编码和时间格式由页面带入，不需要写JSON。

区域、资源类型、通道、数据表、字段及统计项均提供选择器；表查询可以勾选字段、添加条件生成request。时间控件明确为北京时间，未默认今天有数据。可选技术参数默认折叠。换表清除旧字段/条件，换指标或时间清除旧来源；批量来源选择也按窗口失效。

原生服务接口与复杂连接/聚合仍保留高级JSON入口，并标明用途和前置发现流程。见[参数获取验收](validation/workbench-parameters-2026-10-25/README.md)。

工作台各页顶部显示实际MCP服务地址和传输方式，HTTP连接支持复制地址。默认部署使用HTTP；页面显示网络用户可访问的MCP地址，内部连接地址与对外地址分别配置。stdio仅通过显式研发入口使用；工作台自身18787地址不是MCP端点。

默认网络启动方式和认证说明见[网络部署与连接](网络部署与连接.md)。

工具按后端配置发布，以discover_data_capabilities的published_tools和实际MCP清单为准。数据库量测使用对象→指标→来源→曲线；总线原生入口只在总线提供者启用时发布。见[后端隔离验收](validation/backend-isolation-2026-10-25/README.md)。
