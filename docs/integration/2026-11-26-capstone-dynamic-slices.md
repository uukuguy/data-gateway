# Capstone 动态切片调用说明

从当前 MCP 发布目录查找 `prepare_dynamic_slice` 和 `read_dynamic_series`。网关启用 `DATA_GATEWAY_ENABLE_DERIVED_PREVIEW=1` 时注册两者。按实例、授权视图和契约修订刷新工具 Schema。

## 数据库

- 清单调用 `prepare_dynamic_slice`，传 `{"kind":"dictionary","object_type":"grid","province_only":true}`。执行 `data.reads` 中的业务对象目录调用。沿原调用增加目录回执的 `next_offset` 翻页，到偏移为空时结束。省级筛选由网关下推，返回 ID 和名称。
- 时序调用 `prepare_dynamic_slice`，传 `{"kind":"series","object_type":"grid","names":["北京","江苏"],"metric":"发受有功","sample_seconds":60,"start_time":"2025-06-10T00:00:00+08:00","end_time":"2025-06-10T01:00:00+08:00"}`。按对象处理 `data.reads` 和 `data.issues`。同一对象出现多个 `requires_choice` 动作时，先依据指标定义和粒度确认选项。
- 执行返回的 `read_dynamic_series` 动作。网关按最多 30 分钟分窗。多个来源返回正常 MCP 响应及 `data.stage=choose_source`，展示候选后提交 `data.options[].action`。续页使用 `data.next_page`，动作保留已选来源和原查询终点。

## 国调

时序请求增加 `provider_id=epri-national-dispatch-bus`。执行返回的原生发现动作，再按原生回执选来源、准备任务和读页。可用性以当前授权发布为准。

上述流程直接读取数据，持久视图创建数为零。数据库时序动作携带 30 分钟有效的临时计划引用。每次读取核对授权范围、来源修订与指标引用。国调动态字典及国调任务统一续接仍待完成。

## 本机联调

发布版本为 `20261126-dynamic-slice-v2`。Capstone 容器沿用 `http://host.docker.internal:18001/mcp`，重新发现工具。部署后通过真实 HTTP MCP 取得 33 条省级电网名称与编码，北京和江苏指定小时各 60 个点，分别按两页交付。来源选择和续页均按返回动作执行。该次直接 MCP 验证未创建持久视图。Capstone 模型从自然语言完成同样流程仍需单独验收。

## 大表全量交付

用户要求全量时，试读的扫描风险保留在 `gaps` 中。已有可执行路径时，模型应继续执行并交付用户请求的完整范围。

- 首次构建返回 `data.stage=continue_source_read` 时，直接执行 `data.next_actions` 中的同源读取动作。动作包含来源表、原列、原筛选和主键升序，每页最多 1,000 行。时间窗已绑定到原筛选。
- 每个稳定页按 `data.next_page` 提供完整续页动作。检查返回状态、行、稳定排序和 `next_offset`。成功页无续接偏移表示读到末页。失败页、非稳定排序或缺少应有的续页动作需要保留为覆盖缺口。
- 已保存视图如返回 `data.partition_plan`，使用 `data.next_actions` 推进全部分片，按返回行数核对覆盖。分片签发时检查范围和性能，读页继续校验来源版本。
- Capstone 批量落盘使用试读或分片计划回执中的 `/data/next_actions` 作为入口，按 `/data/next_page` 继续，从 `/data/rows` 取行。用户只需指定数据范围和文件。用户明确要求切片视图时，若当前可执行动作是同源直读，应明确告知。

## 将视图作为分析输入

分析计划可保存同一网关的 `slice_view_id` 和本次业务范围。先用 `list_slice_views` 发现视图，再用 `describe_slice_view` 获取定义、来源、验证状态和 `analysis_actions`。这两步只读取定义。已验证的固定记录视图可把原动作直接提交给 `summarize_slice_view`，返回按原筛选计算的行数。按已选字段分组时设置 `group_by`，并检查结果的完整性标记。比如比较两份设备清单，分别按两个视图引用取计数，再用两个计数计算差值即可。

时序分析按契约传递原 `metric_ref`、来源及任务时间窗。验证引用用于保存定义，续页引用用于续读各自的页。智能体应依据消费工具的参数契约传递对应类型的引用。分析步骤需要逐行数据时才执行明细读取。

### 从业务请求直接构建分析输入

以母线清单为例，传业务词给 `prepare_slice_view`，选中业务来源后，字段说明中的 `dynamic_analysis` 给出临时构建动作。智能体依据分析目标填写列和筛选。网关预检后返回 30 分钟有效的 `plan_ref`。构建和后续计数均无需调用保存工具。

执行 `actions.count` 可取得原范围的总行数，添加 `group_by` 可按一个已选字段统计。需要明细时再执行 `actions.read`，使用返回的续页动作。各次调用使用同一引用、授权范围和来源修订。跨任务复用按需使用独立的视图验证和保存流程。

### 服务总线的记录切片

内网总线选择 `provider_id=epri-service-bus`。按业务词调用 `prepare_slice_view`，选择发现的来源与表、核对字段，再按回执构建动态记录切片。国调选择 `provider_id=epri-national-dispatch-bus`，使用目录声明的模型域。两种切片均保留来源、表、列与等值筛选，构建回执给出临时引用。构建成功只表示取得引用，实际可读性以原生调用回执为准。

按引用读取时每页最多 200 行，沿返回的动作续页。计数和按选定字段分组时，内网返回准备好的结构化查询引用，国调返回任务引用。执行回执中的动作后，再读取统计结果并核对覆盖。跨任务复用通过可选的验证和保存动作完成。内网量测沿本源目录选择服务和方法，使用原生 query_ref 取值、dataset_ref 分析。
