# 业务数据网关（BUSINESS DATA GATEWAY）

[产品定位与演进路线](docs/architecture/2026-12-12-data-gateway-product-roadmap.md)说明 Data Gateway、AKG 与 Capstone 的分工及试点建议。[设计与代码实现评审](docs/reviews/2026-12-12-gateway-review.md)记录 `a306bef` 的工程风险和验证结果。[P07 改进与验证记录](docs/validation/2026-12-12-p07-review-improvements.md)列出本次修复、接口变化、升级注意事项及现场待验项。

## v1.1.0 架构与安全说明

当前版本已演进为多提供方（Multi-Provider）语义数据网关，包含核心主机（`src/data_gateway/`）、三个可插拔提供方（`providers/grid-database`、`providers/epri-service-bus`、`providers/epri-national-dispatch-bus`）以及两个独立微服务（`services/epri-catalog-mcp`、`services/epri-query-mcp`）。

- **工作台与管理安全基线**：工作台默认监听回环地址 `127.0.0.1`；远程管理变更默认关闭，仅在显式配置 `DATA_GATEWAY_ALLOW_REMOTE_MANAGEMENT=1` 时放行；对外暴露时可通过 `DATA_GATEWAY_WORKBENCH_TOKEN` 为 `/api/*`（除 `/api/config`）与 `/runs/*` 启用 Bearer 鉴权。外部 MCP/HTTP 连接凭据引用（`headers_env`）禁止读取控制面及宿主敏感环境变量。
- **达梦只读与原子状态**：达梦连接会话强制执行 `SET TRANSACTION READ ONLY` 与凭据字段白名单；绑定切换、密钥存储及工具集发布状态均使用文件锁与 `0o600` 原子写入。

### 现场检查

运行 `make capstone-field-check` 生成单文件工具，使用现场 Capstone 环境核对来源、双服务授权、表结构和聚合预检。详见[单文件现场检查工具](docs/integration/Capstone数据网关接入与执行约定.md#单文件现场检查工具)。

### 本地回归

- [AKG 双仓协作与验收](docs/integration/2026-12-12-akg-cooperation.md)说明 `make test-akg` 隔离演练和 `make evaluate-capstone` 本机只读验证。两项独立于常规构建。

- `make test-fast` 在各自环境运行两个独立服务，另跑三个 Provider、网关核心、字典、授权和切片测试。
- `make test-all` 运行包级测试、全新环境 wheel 验证和根目录全部 pytest 用例。两套根测试均加载锁定的 `models` 依赖，全量测试还会独立准备 `engines/pypsa`。根目录执行清单位于 `runtime/validation/test-manifest.json`。核心用例缺失、跳过或失败会使门禁失败。
- `make test-wheel` 单独检查三个发行包。首次联网准备依赖时，在项目根目录执行 `uv sync --locked`，在两个 `services/*-mcp` 项目执行 `uv sync --locked --group test`，并确保本机缓存包含锁定版本和 wheel 构建依赖。验证脚本本身只用本机缓存。

Linux 达梦可在启动服务前设置 `DATA_GATEWAY_DAMENG_ISOLATION=1`。每个只读会话使用独立子进程，每个服务进程最多 16 个并发会话。超时回收本地子进程，远端执行结果仍需核查。该开关默认关闭，尚待真实驱动与现场负载验证。

### 发布前验证

构建机先准备 `uv sync --locked --extra models`、GNU Make、Lean 4.36.0、Java 和本地 TLC。用 `LEAN4`、`TLA2TOOLS_JAR` 指定可执行文件和已核验的 JAR。`make check-gateway-release` 在集成发布和容器制包入口自动执行。验证失败时先处理失败项，不会进入安装或镜像构建。运行已构建的服务无需安装证明工具。有关依赖、离线验收和跨仓测试，见[验证说明](tools/gateway_verification/README.md)与[国调导航回执](docs/integration/2026-12-26-gateway-navigation-v1.md)。

## 人工验证工作台

`make workbench-database` 创建合成数据库，通过回环地址启动 MCP 与工作台。默认端口分别为 18003、18789。可用以下命令覆盖端口。

```sh
make workbench-database MCP_PORT=18003 WORKBENCH_PORT=18789
```

`make workbench-stdio` 使用小型合成数据库和标准输入输出。真实部署的地址、工具数量、数据来源和发行摘要以目标实例的启动回执、MCP 握手和当前授权目录为准。工作台单列自身构建信息。历史联调记录只适用于其标明的版本和环境。

详见[网络部署与连接](docs/网络部署与连接.md)。


Python MCP 数据网关，面向电网智能体提供数据发现、运行时序、区间统计、业务记录、网络快照和文档证据。数据侧维护对象、指标和源服务；网关维护数据语义和通用计算；应用侧负责迎峰度夏等专题编排、比较和报告。

两份报告第一部分的 **44 组问句**都纳入[覆盖矩阵](docs/coverage/迎峰度夏覆盖扫描.md)。工具可用与数据可得分别记录，尚未接入的数据返回 `unavailable`。

**历史联调**　2026-10-21 已通过真正的 MCP 客户端访问研发网 `192.168.40.232:2030`，返回历史五点；同窗口统计读取 75 个一分钟点。[联调证据](docs/evidence/2026-10-21-epri-mcp.json)。后续源字典已确认该样本为北京电网的“电网发电有功”，单位仍未提供，结果保持 `partial`；不能据此生成真实负荷结论或宣称整个迎峰度夏报告已贯通。

2026-10-22研发网恢复，已完成真实样本七天、跨月及缓存复测，24项技术检查通过；该处为此前技术样本观察；新源目录与定义见[数据侧接入设计](docs/数据侧元数据与服务接入设计.md)。[复测报告](docs/validation/epri-online-acceptance-2026-10-22/report.md)。

## 运行

需要 Python 3.12+ 和 uv。在仓库根目录执行：

```sh
uv sync --locked
# 无需内网：用明确标识的合成数据验证 MCP 客户端、发现、查询及统计
uv run --locked python scripts/check_mcp.py
# stdio 服务，交给 MCP 客户端启动
uv run --locked data-gateway --config examples/synthetic/gateway.json
# 本机 Streamable HTTP；MCP 地址 http://127.0.0.1:8000/mcp
uv run --locked data-gateway --config examples/synthetic/gateway.json --transport streamable-http
```

配置分开选择，不自动回退或混用数据：

| 配置 | 用途 |
|---|---|
| `config/gateway.example.json` | 语义目录模板，默认关闭远端量测访问；其余来源待映射 |
| `config/gateway.epri.json` | 明确启用研发网量测服务，只登记一个含义未确认的真实样本 |
| `examples/synthetic/gateway.json` | 可重复测试数据，所有结果标记 `origin=synthetic` |

内网部署命令：

```sh
# 通过部署环境注入 DATA_GATEWAY_TOKEN，勿将实际令牌写入仓库
export DATA_GATEWAY_TOKEN='替换为部署令牌'
# Host 校验应包含客户端访问时使用的实际域名/IP及端口
export DATA_GATEWAY_ALLOWED_HOSTS='网关实际IP:8000'
uv run --locked data-gateway --config config/gateway.epri.json --transport streamable-http --host 0.0.0.0 --port 8000
```

远端 MCP 客户端使用 `http://网关实际IP:8000/mcp`，请求头 `Authorization: Bearer <部署令牌>`。外部监听必须设置令牌；代理入口可承接内网现有 TLS 和认证。`GET /health` 只验证网关进程，**不证明源服务可用**。当前采用共享令牌进行技术验证，不含多租户权限系统。

stdio 客户端配置示例（把绝对路径换成实际路径）：

```json
{
  "mcpServers": {
    "grid-data": {
      "command": "uv",
      "args": ["--directory", "/absolute/path/data-gateway", "run", "--locked", "data-gateway", "--config", "config/gateway.epri.json"]
    }
  }
}
```

无外网的部署环境需要事先在匹配的操作系统、CPU和 Python 版本环境准备依赖；`uv.lock` 固定版本，不保证跨平台离线包已准备。可在联网构建环境 `uv build` 后将 wheel 和依赖一同导入。

## 应用怎么调用

优先使用 `list_source_tables` 发现实际源表，再用 `query_source_metadata` 检索对象及指标的原始记录。应用从返回结果选择明确源键，通过 `query_source_series` 或 `query_source_statistics` 访问真实量测；不要求用户记住编码，也不把数据侧分类强行统一成应用分类。既有已绑定引用仍可用 `find_operation_data` 与 `data_ref` 访问。

| 工具 | 输入重点 | 结果 |
|---|---|---|
| `list_source_tables` | 可选 refresh | 实际加载源表、字段、行数、检索键及元数据版本 |
| `query_source_metadata` | table、query、filters、limit/offset | 数据侧原字段记录与分页，不等同量测有数 |
| `query_source_series` | 源对象表/ID、指标 OBJ_ID/MEAS_ID、时段和源协议参数 | 直接取源的原始序列及原始字典，不读写量测缓存 |
| `query_source_statistics` | 同一组源键、statistics/resolution、cache_mode | 源采样通用统计；保留单位缺失与原始字典 |
| `find_operation_data` | `query`、可选 `kind` | 定义、单位、粒度、来源、接入状态和 data_ref |
| `get_operation_series` | data_ref、起止时间 | 保留质量标记的原始序列 |
| `get_operation_statistics` | queries列表、cache_mode | 多指标/多时段的期间、小时、日、月统计及覆盖；各项独立回应 |
| `query_operation_records` | record_type、object_name、起止时间 | 事件、检修、风险、容量、响应、计划、预测、约束等记录 |
| `get_network_snapshot` | object_name、at_time | 时点有效的对象关系、拓扑及约束快照 |
| `search_operation_documents` | query、可选 object_name | 文档片段及来源定位 |

完整参数与返回公共结构：[实际导出的 MCP schema](docs/api/mcp-tools.json)。语义和边界：[接口契约](docs/MCP数据服务语义与接口契约.md)。

示例：`get_operation_statistics` 的 arguments：

```json
{
  "queries": [
    {
      "data_ref": "demo.load",
      "start_time": "2024-07-01T00:00:00+08:00",
      "end_time": "2024-07-03T00:00:00+08:00",
      "resolution": "day",
      "statistics": [
        "max",
        "min",
        "mean",
        "count",
        "above_days"
      ],
      "threshold": 115
    },
    {
      "data_ref": "demo.energy",
      "start_time": "2024-07-01T00:00:00+08:00",
      "end_time": "2024-07-03T00:00:00+08:00",
      "resolution": "day",
      "statistics": [
        "sum",
        "count"
      ]
    }
  ],
  "cache_mode": "use"
}
```

合成配置下负荷汇总得到192个有效点、最大值119、最小值100；电量汇总得到5181，日电量为2590和2591。每项分组数据在result.data.points中，期间汇总在result.data.summary中。换成真实配置必须使用已发现和核实的引用，不能把 `demo.load` 当成真实负荷。

统一返回 `status/data/gaps/provenance/calculation`：

- `ok`：本次请求可用；仍检查来源和口径。
- `partial`：有数据，但存在缺测或元数据未确认；只支持覆盖范围内的结论。
- `unavailable`：未接入、未映射、无有效数据或能力不适用；单项result.data=null，批次仍保留各项及缺口。
- `error`：实际调用失败或源数据损坏；MCP 同时设置 `isError=true`。

输入参数不合法由 MCP 返回工具错误，调用方应修正参数。缺测不补零；未知单位不猜测；错误不伪装成空结果。

## 数据侧和网关侧要补什么

数据侧只需按已有管理维度提供对象字典、指标字典、单位和口径、可访问服务及有效数据范围。当前资料提到 `sg_meta_object`、`SG_<对象>_B`、`sg_sys_meas_b.meas_id`、`SG_ORG_DCC_B`；**还没有已验证的元数据查询接口**，目前已支持这四个原表导出的CSV快照经MCP直接发现/检索及按明确源键取数，保留GB18030、前导零、NULL和字段内换行。既有已核准字典导出/导入保留。生产数据库提供者的接口已分离，实际数据库驱动和连接尚未配置；不要求数据侧按专题新建接口。具体操作见[元数据接入与设备量测](docs/元数据接入与设备量测.md)。

网关维护者复制语义目录模板，按具体电网或设备建立稳定的引用，例如 `某区域.load`：

```json
{
  "id": "region.load",
  "kind": "timeseries",
  "object_name": "已核实区域名称",
  "indicator": "用电负荷",
  "definition": "填写统计边界和业务口径",
  "aliases": ["区域负荷"],
  "unit": "MW",
  "value_kind": "power",
  "semantics_confirmed": true,
  "backend": "measurement",
  "service": "dcloud.bigdata.measure.ConMeasureHis",
  "method": "PwrgridConMeasure",
  "object_id": "填写已核实编码",
  "measurement_id": "填写已核实指标编码",
  "source_id": "填写已核实数据源编码",
  "interval_minutes": 1,
  "step_minutes": 15,
  "data_type": 0
}
```

这里只是字段示意，编码占位符不可直接联调。`interval_minutes` 选择源数据表粒度，`step_minutes` 是原始序列查询步长。统计和窗口聚合使用所选源表完整粒度，避免用展示抽样计算极值。若源表本身仅有15分钟粒度，不能据此声称捕获一分钟极值。

设备服务 `DevMeasureHis` 已核对同一提供者，并通过真实MCP得到文档样例的空数据回应；设备模板与厂站字段可通过字典导入维护。[设备联调证据](docs/evidence/2026-10-21-epri-device-mcp.json)。

未确认的映射保持 `semantics_confirmed=false`；不能因接口有数就设为 true。源编码在部署配置中维护，MCP 不暴露任意接口调用或 SQL。配置修改后重启服务生效。

记录、快照和文档目前支持已登记的本地 JSON 来源，便于接入经核实的数据导出；尚无这些数据域的远端适配器。配置 `backend=local`、`path`（相对于配置所在目录）即可，示例见 `examples/synthetic/`。公共字段和类型约定见接口契约。`available_start/end` 是目录中的已知范围提示，不是在线完整性证明。

应用侧使用相同工具组合本期与历史、气象与负荷、供给与需求，计算创新高次数、同热率、供需缺口和报告结论。算法、基准和假设由应用维护。

## 量测访问与性能

统一入口是 `MeasurementHistoryService`。当前适配器使用服务提供者的 Dubbo 文本诊断 `invoke`，面向研发网快速验证；它不是完整的官方 SDK。`192.168.42.4:9999` 为服务管理入口，当前不能作为量测 HTTP API。`group` 保留服务标识，文本诊断通道不执行总线路由；同一接口多分组时须先核实提供者选择。后续可替换官方 SDK/Java 桥接，不改变 MCP 语义。

- 时间必须带时区，窗口统一为 `[start,end)`；日/月按北京时间分桶。源端结束时刻为闭区间，适配器转换为 end 减1毫秒。
- 均值为有效样本算术均值；阈值为严格大于，above_days 为出现超阈值样本的北京时间日期数，不表示整日持续超限。
- `sum` 只开放给已确认可加的电量桶；不对功率直接求和。源端 dataType10/11 的口径仍需实测核准。
- 默认按7天分段，增量统计；输出最多5000点、扫描预计最多600万点、查询预算120秒、单响应8MiB、本地来源16MiB。超限明确返回，调整目录旁的 limits 可改变预算。
- 单进程最多4个并行工具执行；统计默认缓存1年，按LRU及配置的条目/内容容量限额淘汰。默认使用本地SQLite持久化，重启可复用；默认64个月数据块、16MiB缓存内容预算。保存原始采样及实际已读取时段，完整和partial使用相同保留期，无有效采样及失败时段不缓存。请求默认cache_mode=use；refresh清除涉及月份后全新取数计算，bypass不读写。本地文件修订、源映射和data_revision变化区分缓存。
- 目前不下推源端月特征值，不以月极值替代任意窗口极值；尚未进行大规模负载测试。

## 验证和更新

```sh
uv run --locked python -m unittest discover -s tests -v
python3 scripts/scan_coverage.py
python3 scripts/scan_coverage.py --check
uv run --locked data-gateway --export-schema docs/api/mcp-tools.json
# 只读访问真实研发网，结果不作为业务含义确认
uv run --locked python scripts/probe_measurement.py --output tmp/epri-probe.json
uv run --locked python scripts/check_mcp.py --config config/gateway.epri.json --data-ref epri.sample --start 2021-01-05T00:00:00+08:00 --end 2021-01-05T01:15:00+08:00 --output tmp/epri-mcp.json
```

覆盖维护源 `config/coverage/summer.json` 保存问句、组合逻辑、数据要求、实际服务、MCP工具和引用；脚本检测接口/目录引用及资料变化，输出 Markdown 和 JSON。业务语义变动由人复核，不通过关键词猜测。[维护说明](docs/coverage/README.md)。

[工作清单](docs/WORKLIST.md)记录后续元数据核准、业务报告实现和内网联合验收。当前完成数据网关技术链路；真实迎峰度夏总体分析仍取决于已核实的业务数据。

## 用电分析能力验证及capstone接入

本仓库只交付网关和测试驱动；正式智能体编排、跨期解释、专题计算与业务报告归capstone项目。当前优先验证“今夏全国用电情况分析”所需的负荷、电量、本期/同期及历史基准通用数据能力，元数据完善后置。

- [统计请求与缓存方案](docs/全国用电分析数据能力实现方案.md)
- [本机HTTP与capstone接入步骤](docs/网关联调与capstone接入.md)
- [全国数据需求的MCP请求样例](examples/validation/national-demand.request.json)：现有全国基础映射未接入时明确返回缺口。
- [合成统计验证报告](docs/validation/summer-statistics-synthetic/report.md)：可离线复现，包含原始MCP请求、响应和schema。

```sh
uv run --locked python scripts/validate_gateway.py --scenario examples/validation/summer-statistics-synthetic.json --output-dir tmp/summer-statistics
```

统计统一使用queries列表；本项目尚未部署，不保留旧参数形式。时序工具只提供原始序列，时间分组统计集中在统计工具。

## 缓存保留与新计算

默认配置：

```json
{
  "limits": {
    "cache_ttl_seconds": 31536000,
    "cache_path": ".cache/statistics.sqlite3",
    "cache_entries": 64,
    "cache_max_bytes": 16777216
  }
}
```

cache_path相对网关配置文件目录。保留期可设一周604800秒、一月2592000秒（30天）、一年31536000秒（365天）；null表示不过期，只按LRU和容量淘汰。0关闭缓存，cache_entries=0也可关闭。cache_path=null使用纯内存缓存；默认持久化文件不可写时降级为有界内存缓存并记录日志，响应storage会说明实际方式。容量计算缓存JSON内容字节，数据库索引和日志等开销另计。

默认有有效缓存就使用。客户端通过每项result.provenance.served_from_cache判断是否使用过缓存，result.calculation.cache.hit只在整个请求无需取源时为true，部分复用为status=partial_hit；months列出每月请求范围、复用及补取情况。source_queried_at为缓存原始获取时间，queried_at为本次回应时间，expires_at为过期时间；批次外层calculation.cache_hits给出命中项数。

需要全新结果时，在统计请求顶层指定 `"cache_mode": "refresh"`，会先删除所有涉及月份的缓存，再按请求范围读取数据源重算；失败不会返回旧成功值，其他重叠请求也无法读到已清除的旧月份。`"cache_mode": "bypass"`读取源数据但不改变已有缓存。

统计缓存按北京时间自然月组织，短查询仅取请求范围，已读区间与源数据完整性分开记录。后续重叠查询只补缺口；改变阈值、统计量或分组无需重复取源。网关重新扫描缓存采样计算summary和分组，不存依赖失效复杂的最终请求结果；均值按全部有效样本计算，超阈值日期去重。扩展月份不延长旧采样有效期，保守按块内最早获取时间到期。当前部署使用一个网关进程（内部4个工具线程），多个并行进程应使用各自cache_path；不支持多个进程共同更新同一月缓存。

整夏月度缓存可重复验收：

```sh
uv run --locked python scripts/validate_monthly_cache.py --output-dir tmp/monthly-cache
```

默认生成92天、1分钟粒度的隔离合成输入，通过真实MCP客户端验证重叠复用、阈值/分组变化、刷新、重启及LRU；可用`--step-minutes 60`快速回归。输出事实、请求回应及耗时报告，失败退出码非零。见[本机验收记录](docs/validation/monthly-cache-synthetic/report.md)。

capstone通过标准MCP发现能力：先tools/list，再find_operation_data。候选的query_capabilities描述具体指标可用工具、统计量、粒度、阈值和限制，供智能体根据用户需求自行拆解数据请求。对象/口径未确认、合成输入和真实有数分别标记，不由网关预置专题分析步骤。主要客户端验收见[发现与请求支撑验证](docs/网关联调与capstone接入.md)。

验证capstone已拆解的实际数据请求，可将标准`get_operation_statistics`参数导出为JSON，再运行：

```sh
uv run --locked python scripts/validate_discovered_requests.py --mcp-url http://127.0.0.1:8000/mcp --requests-file /path/to/arguments.json --output-dir tmp/capstone-requests
```

客户端先发现再核对、逐项执行，保留原始参数和查询序号；超出声明能力与实际缺数据分别列出。无需在网关固化专题拆解方案。离线测试样例见[应用请求验收](docs/validation/application-requests-synthetic/report.md)。

本地独立MCP client与智能体代入演练已完成：

```sh
uv run --locked data-gateway-client --gateway-config config/gateway.example.json discover --query 用电
uv run --locked python scripts/replay_agent_session.py --output-dir tmp/agent-replay
uv run --locked python scripts/render_agent_report.py --evidence-dir tmp/agent-replay --output tmp/agent-replay/今夏用电分析.html
```

[单文件图表回答](docs/validation/agent-demand-session/今夏用电分析.html)来自Codex通过本地client实际发现、拆解、调用后的MCP数据，全部数值为合成场景，实际全国数据仍未就绪。原决策、调用轨迹和确定性重放分别保留。client支持stdio/HTTP、发现、单次调用及JSONL会话；[离线验收与研发网复测说明](docs/离线智能体验收与研发网复测.md)记录五项推进及交接包准备步骤。

### 自主验证客户端与任务要求入口

正式业务智能体由 capstone 负责；此入口用于验证 MCP 数据能否支持模型自主拆解、分析和交付。设计见 [任务要求入口与自主验证客户端设计](docs/任务要求入口与自主验证客户端设计.md)。

验证客户端在每次任务开始时读取授权目录，按任务环境筛选工具。对明确声明只读且无破坏性的工具，客户端在原描述后附上服务提供的适用问题、别名、前置条件和范围限制等选用提示。配套工具只列出当前任务可见的同一提供方只读工具，服务自述入口唯一时才标注。提示有长度限制，实际调用仍须遵守参数契约。工作台调整发布或授权后，新任务重新发现，运行中的任务不会自动刷新提示。可在任务目录的 `instructions.json` 核对首轮工具定义，在 `model-trace.jsonl` 的 `active_tools` 查看各轮可调用的名称。

验证客户端将 48 个工具或 64 KiB 的工具定义 JSON 作为切换阈值（含本地工具，UTF-8 编码）。超出任一阈值时，首轮保留网关发现入口、最多 8 个服务自述入口和本地工具。模型可用 `select_task_tools` 搜索名称、用途、别名、提供方和操作角色，或用 `names` 选择完整名称。每轮最多选择一次，一次最多 8 项，下一轮生效并替换上次选项，未命中保留原选择。留空可按 `next_offset` 遍历。搜索只读本次任务已筛选的目录，不能用作业务证据。客户端仍读取完整授权目录并在本地核对契约。阈值用于切换加载方式，不保证单个工具的大小或模型总上下文长度。

网关握手声明支持渐进发现 v1 时，客户端核对授权目录分页、工具名与输入契约，在 `run.json` 记录 `access_view_id` 和 `publication_revision`。每轮请求模型前与生成报告前复核授权和发布版本，每次网关调用还绑定工具契约版本。发现变化或无法核对时，任务停止并标记 `reason=evidence_invalidated`、`evidence_usable=false`，需新建任务重新发现。已发出的请求无法撤回，保留的旧证据仅用于排查。未声明该协议的服务沿用标准 MCP 调用，不提供这项版本校验。

任务需要限定来源时，可在工作台任务要求 JSON 的 `data` 中设置 `expected_data_environment`，或在 `run` 命令追加 `--set data.expected_data_environment=live_production`。也可用 `data-gateway-client requirements --set data.expected_data_environment=live_production` 查看生效配置，此命令不调用模型。可选值为 `live_production`、`historical_copy`、`historical`、`synthetic`、`recorded_sample`，后两项还需 `data.allow_synthetic=true`。默认 `null` 沿用原任务模式。问题文字不会自动启用此限制。

指定环境后，验证客户端按当前授权目录识别各提供方唯一的只读服务自述入口。业务工具须支持环境、来源指纹和服务指纹三项约束。客户端在调用前核对服务自述并补齐约束，返回后再次核对实际来源。自述不匹配时不发起该服务的业务读取，返回来源变化时丢弃该结果并要求重新发现。只有本地历史副本时，生产任务应报告数据缺口。环境声明不能证明时效或覆盖。此设置只影响本次验证任务，不变更网关发布、授权或其他客户端的行为。

指定环境时，验证客户端为核对成功的服务自述分配任务内来源组 `source_group`。业务调用通过 `source_description_id` 引用当次使用的自述。报告沿计算输入、查询预检和服务自述回查，只展示实际引用的证据。多个服务实例声明相同来源时，报告会提示无法作为独立佐证。不同来源标识也可能指向同一底层数据，仍需另外核验独立性。组号只在本次任务中有效。

指定环境的结构化查询由客户端根据已发布的操作角色匹配同一提供方的预检、执行工具。模型先提交预检，收到计划并检查风险后，在后续轮次提交相同的 `request`。客户端核对请求摘要并自动填写 `expected_query_ref`。不同请求可分别预检，执行尝试会消耗对应计划，重新发现服务会清除该提供方的计划。执行结果与预检不一致时停止任务。报告引用执行结果时自动带上对应的预检证据。达梦执行结果还须有 `schema_rechecked=true`，该标记只说明表结构已复核。

查询结果的 `truncated=true` 表示仍有记录未返回。验证客户端向模型标明 `query_truncated=true`，通过 `inspect_result` 也只能查看已返回的行。默认计算拒绝这类输入。明确使用 `allow_partial=true` 时，计算结果保留 `partial`，报告、指标和图表提示范围。若仅因模型预览长度受限，客户端仍能从证据中查回原始响应。指定环境的结构化查询还会核对请求上限、实际行数、返回行数和完整性标记，出现矛盾时停止任务。查询返回完整仍无法证明源数据覆盖完整。

指定环境时，客户端将同一 SQLite 来源首次读取返回的版本用于后续目录与查询请求，不受工具改名或重复服务发现影响。服务自述和静态区域定义不读取文件数据。来源版本变化、缺失或不可核验时，任务停止并在 `run.json` 标记 `reason=evidence_invalidated` 和 `evidence_usable=false`。保留的调用记录只用于排查，重新核验需新建任务。文件版本一致不能证明事务快照一致，达梦不使用 SQLite 版本约束。

```bash
# 先在进程环境配置模型凭据；不会写入任务文件或发送到浏览器。
# GRID_AGENT_LLM_PROVIDER=deepseek，GRID_AGENT_LLM_MODEL=deepseek-flash
# DEEPSEEK_API_KEY；其他兼容接口可设 BASE_URL / KEY_ENV，完整变量以前缀 GRID_AGENT_LLM_ 开头。
data-gateway-client --gateway-config tmp/agent-fixture/gateway.json serve
# 打开 http://127.0.0.1:8787

data-gateway-client --gateway-config tmp/agent-fixture/gateway.json run \
  --question '分析全国合成范围2026年6至8月用电情况，与2025年同期比较' \
  --preset offline-report --output-dir tmp/my-analysis

# 网页导出的任务文件可直接执行；每次使用新的输出目录。
data-gateway-client --gateway-config tmp/agent-fixture/gateway.json run \
  --task-file analysis-task.json --output-dir tmp/my-task
```

生效顺序为默认要求、预设、本次要求、显式 `--set`；列表整体替换。支持输出格式、章节、篇幅、`delivery.max_chars`（摘要与正文展开后的字符数，不含标题/来源/系统标记）、图表、风格及附加要求。自由文字由模型执行，只有结构化字段及引用等规则自动校验，不宣称任意版面/文字要求都能机械验证。

模型通过实际 MCP 发现工具与数据，自行调用、引用计算并提交文档；客户端检查引用、格式、章节、字数与合成数据权限，错误交回模型修正。网页可保存预设、导出任务、提示词或 Skill 草稿；草稿不自动安装。运行目录保留要求快照、工具定义、MCP轨迹、模型可见调用和报告，不保存密钥或隐藏推理。源码测试桩标为 test_stub，真实运行标为 real_model；轮数/时间耗尽与错误不会标为完成。

已完成的真实模型报告：[HTML图表](docs/validation/autonomous-report/report.html)、[300字符约束Markdown](docs/validation/autonomous-brief-limited/report.md)。均为合成样本验证，不能作为真实全国用电结论。详见 [自主客户端验收](docs/validation/自主客户端验收.md)。


### 已接入服务的独立事实扫描

```sh
make scan-data-services
make scan-data-services-stdio
make check-data-services
make scan-data-services SCAN_CONFIG=path/to/scan.json
```

默认扫描自动发布服务发现目录、刷新元数据并验证正在运行的HTTP MCP，stdio入口对独立启动的网关执行相同流程。check-data-services只检查。源提供者实时登记、MCP服务方法/DTO/调用schema、配置元数据快照与可选准确源键样本分别留痕，生成facts.json/report.md/mcp-trace.jsonl；接口差异或调用错误非零退出。研发配置从空目录0服务开始，扫描后网关自动加载新目录，无需重启；未知协议仍须补适配，不能靠扫描猜测实现。目录覆盖与业务有数不合并评价。

新增`discover_measurement_services`发现实际提供者完整量测/源特征服务及逐方法约束，`query_measurement_history`支持明确源编码调用，无需预绑定data_ref或先登记CSV；源记录不缓存或重采样。完整配置、应用流程和边界见[数据服务扫描与MCP发现](docs/数据服务扫描与MCP发现.md)。


### amd64 / arm64 容器部署包

```sh
make container-package
```

生成`dist/container-deployment/data-gateway-0.1.0-linux-amd64-arm64.tar.gz`，包含两架构Docker镜像、Compose、配置、校验清单与自动导入脚本。目标Linux主机解压后执行`./install.sh`，核对源地址，再执行`docker compose up -d gateway`及`docker compose run --rm scan`。首次导入自动生成MCP令牌，扫描与网关共享持久化状态，不需重启即可更新发现目录。可选工作台用`docker compose --profile workbench up -d workbench`。

配置/元数据与状态卷独立于镜像，不内置本机密钥、业务CSV或运行缓存。amd64在arm64 Docker主机上仿真验证，arm64原生验证，均覆盖真实MCP/源样本与持久化；离线导入及Compose演练另验。详见[部署说明](deploy/README.md)和[双架构运行证据](docs/validation/container-deployment-2026-10-23/report.md)。

从源码使用Makefile启动Compose时，先将deploy/.env.example复制到deploy/.env，设置DATA_GATEWAY_IMAGE为构建的`data-gateway:0.1.0-amd64`或`data-gateway:0.1.0-arm64`并生成令牌；之后使用container-up/container-scan/container-workbench/container-down。离线包的install.sh会自动完成镜像选择及.env初始化。

### 数据库后端（达梦 / SQLite）

一套后端、两种驱动；配置及离线构建命令见[数据库后端与本地SQLite](docs/数据库后端与本地SQLite.md)。`make sqlite-build` 从本地导出构建或续建完整快照；`make database-validate` 执行真实子集MCP离线重放。完整构建完成前不切换生产配置。

### 数据库 MCP 验证工作台

运行 `make workbench-database` 后打开启动时打印的网络工作台地址（端口18787） ，使用完整本地SQLite验证当前配置发布的MCP工具。支持业务能力、语义目录、结构化查询预检/执行、参数表单、案例复跑及证据下载；不需要模型密钥。详见[工作台与自主探索](docs/MCP工作台与自主探索.md)。旧分析页保留 `/analysis`。

工具按后端配置发布，以discover_data_capabilities的published_tools和实际MCP清单为准。数据库量测使用对象→指标→来源→曲线；总线原生入口只在总线提供者启用时发布。见[后端隔离验收](docs/validation/backend-isolation-2026-10-25/README.md)。

## 电网模型获取

模型MCP工具、双格式下载及数据限制见[电网模型MCP服务](docs/电网模型MCP服务.md)。当前为真实源节点拓扑交付，尚不是完整可计算模型；运行`make network-models-validate`验证七范围双格式获取。

版本化电气结构用`open_network_model_view`/`read_network_model_view`；原生计算包附元素映射，供应用关联分析结果。共同契约见[网关对Capstone的设计与实现回复](docs/superpowers/specs/2026-10-26-purpose-grid-model-capstone-response.md)。绘制电网图、求解和结果叠加由应用负责。

组合电网与分层数据：见[Capstone分层接入契约](docs/superpowers/specs/2026-10-26-capstone-multilevel-grid-integration.md)，10个模型入口，v2显式选择，v1兼容。
