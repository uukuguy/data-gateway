# 安徽、河北电网离线复测

2026-12-19 通过三区试用网关重新查询 2026-12-01 北京时间零点至次日零点（不含）。按电网目录精确匹配省网，同一电网的三个指标使用相同数据源。PwrgridConMeasure 的六次任务均成功，与历史缓存逐点相符。仅保留时间、数值、样本有效性及网关表达式结果，私有文件位于本机 runtime/atlas-replay，未纳入 Git 或离线目录发布包。

| 原题 | 风电 16012001 | 含低压分布式光伏 51112001 | 含低压分布式发受电 51032001 | 可计算分钟 |
| --- | ---: | ---: | ---: | ---: |
| 24 安徽 | 1440 | 1440 | 1440 | 1440 |
| 19 河北 | 0 | 1440 | 1440 | 0 |

在项目根目录执行 `.venv/bin/python scripts/replay_national_grid_day.py --check` 检查完整性和计算一致性。去掉 `--check` 可在本机查看峰值百分数、所有并列北京时间、新能源总出力及同期分项。数值单位和业务质量未知。河北应说明风电缺测，不能用光伏单项代替新能源总出力。

智能体隔离复测可使用本项目虚拟环境的 Python，以脚本绝对路径和 `--stdio` 为参数启动。调用 `replay_grid`，参数为 `{"grid":"安徽电网","date":"2026-12-01"}` 或换成河北电网。仅限受信任的本地测试客户端。该工具验证固定窗口的分析与答复，未覆盖在线目录发现、任务调度或模型自行选指标。原始文件及同名 .sha256 校验文件须同时存在，校验用于检测意外损坏。

复测使用网关的时间对齐和比值计算代码，再用独立的十进制计算核对峰值和分项。缺测不插值，分母为零跳过。固定样本用于历史回归，不代表当前总线可用性。

## 私有 Atlas 网关与本地模型

本机在项目根目录直接运行以下命令。第一条从本机原题文件读取问题，通过回环地址上的 Ollama Qwen3-4B-Instruct-2507:Q8_0 提取电网、日期及风电、光伏、发受电原文。程序核对原文，按固定的单日渗透率工作流调用 MCP。模型不会拿到量测值。第二条无需模型，启动独立 stdio 服务验证目录、来源、取数、分页、分析和越界拒绝。

```sh
.venv/bin/python -m scripts.ask_private_national_grid < runtime/atlas-replay/question.txt
.venv/bin/python -m scripts.check_private_national_atlas
```

其他受信任的本地智能体可载入私有配置 `runtime/atlas-replay/mcp.json`。也可将项目虚拟环境 Python 和 `scripts/private_national_atlas.py` 的绝对路径分别作为命令和唯一参数。无须配置内网地址、令牌或连接文件。服务禁止网络连接，使用只读 SQLite 和进程私有临时任务目录，关闭后任务失效。目录版本固定，时效不随当前时钟重判。回放中的请求计数只表示本地分片调用。不要将该配置或数据发布到共享离线网关。

- 使用 `discover_national_bus`、`search_national_directory` 和 `query_national_model_records` 核对对象和口径。量测发现使用 `lookup_source=true`，依据候选 evidence.samples 检查原窗口。多来源须核对共同来源，空窗不补零。
- `list_offline_windows` 按方法、对象和指标分页面向历史任务列出可用窗口。移除 samples 后可将其余字段传入 `prepare_national_measurement_query`。支持原采样网格上的子窗口。优先匹配精确窗口，重复采集取最后一条，分片不跨任务拼接。
- `list_offline_queries` 分页列出结构化查询条件。将请求传给 `prepare_national_query` 再以 `read_national_result` 分页读取。仅允许已采集的表、字段、域、过滤和分组聚合组合，重复组合取最后一次。不会用近似条件推断结果。
- 未收录的对象、来源或日期不能据此判定生产无数据。模型入口仅处理明确三分项的单日题。其余问题通过通用工具测试。没有还原用户附件、历史会话依赖或 dky3-dev、dky3-stable 的模型与权限环境。

### 数据与验收范围

2026-12-19 从三区试用实例提取活动目录 1,371,809 行、358 个成功量测任务的 1,196,701 个样本、1,377 个成功结构化任务的 250,007 行。保留业务编码和原数值，不复制连接配置、令牌、原始任务号或调用日志。各库独立读取，无跨库事务一致性保证。

验收检查了 323 个去重对象窗口的回放点数和边界，其中 46 个为空。其余共 1,056,029 点，窗口间可能重叠。电网、电厂、发电机、直流系统和断面各抽一个窗口走 MCP 任务链。1,000 组不同结构化条件覆盖 118 张表，逐组检查任务和首屏。另核验 17 组业务发现、1,241 条声明归属及两省逐分钟回放。以上不等于 26 道原始会话均已端到端验收。

### 私有制品重建

本机已有索引。需要重建时停止该私有进程，在项目根目录执行 `.venv/bin/python scripts/private_national_atlas.py --build`。该命令验证本地两个 gzip 包的 SHA-256 后重建数据库，不使用网络。仅在获准的三区实例内运行 `scripts/export_private_national_replay.py`，默认输出目录和量测，传 `--records` 输出结构化查询。输出为二进制 gzip 流，分别保存为私有目录中的 atlas.jsonl.gz 和 records.jsonl.gz，校验文件为 atlas.sha256 和 records.sha256。两省独立基准文件须单独保留，刷新数据不能自动覆盖基准。

## 本地联调 18001 验收

2026-12-19 r29 将回放接入本机 127.0.0.1:18001/mcp 和 18787 工作台。r28 只有三个目录工具，单独运行 stdio 验收不能证明本地联调已发布。今后联调必须经原连接验收。

```sh
.venv/bin/python -m scripts.check_private_national_atlas --local-integration
.venv/bin/python -m scripts.ask_private_national_grid --local-integration < runtime/atlas-replay/question.txt
PYTHONPATH=.:$(echo ../capstone/packages/*/src | tr ' ' ':') .venv/bin/python scripts/check_capstone_offline_atlas.py
```

本机实例仅监听回环。国调提供方单独配置 private_replay_path 指向本机 runtime/atlas-replay，state_path 指向实例独立任务目录。使用 scripts/national_snapshot_contracts.py 中的 replay_registrations() 生成国调工具注册。不可混用在线连接、令牌文件或 metadata_only 配置。离线目录包仍使用 registrations()，不含私有数据。

实际 HTTP MCP 发现 111 个工具，其中 20 个国调工具。安徽 4,320 点、河北 2,880 点逐点一致。Capstone 新连接已发现国调入口，本机模型提取问题分项后，由测试程序通过 Capstone 客户端调用国调工具，核对峰值、时间和同期两项出力。未验证已有会话的模型自主选路。旧 SQLite 业务库及 epri-query 的表覆盖独立，不能用其缺少 2026 分区判断国调回放覆盖。

## r31 本地普通业务入口

本地 18001 使用原连接。Capstone 验收从实际发布的入口工具说明开始。本机 Qwen 在六个入口中选择 discover_data_capabilities，再从原题提取对象、日期和分项。网关核对授权回放的原始时间窗、粒度、有效点数和来源交集，客户端按返回步骤取数。测试程序负责渗透率公式和对照检查。无需用户在问题中指定数据源。

通用入口无参时仍返回能力目录。传 object_name、business_goals、start_time、end_time 和 sample_minutes 时，只有一个完整同源方案才返回可执行步骤。检查已覆盖安徽完整、河北缺测、未收录日期和口径不清四种情况。模型选入口与任务执行已通过上节 Capstone 命令复验，不代表所有自由对话已验收。

本机仅国调历史回放声明了 historical_window_v1。旧库发现结果提示如何核对其他来源，未修改其原表、查询结果或来源身份。不将此项计为在线全库自动比较。
