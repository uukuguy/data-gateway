# 电科院达梦数据库合成绑定与数据库目录设计

用户已确认。电科院达梦数据库仍是提供方 `grid-default`。达梦、业务 SQLite 快照和研究合成库是这家提供方的三份绑定。工作台改造的前提是研究合成库已经完备可用。

## 完备门槛

研究合成库由下面的命令生成到一个新的空目录：

```sh
.venv/bin/python scripts/build_synthetic_suite.py --output-dir <新的空目录> --profile research
.venv/bin/python scripts/validate_synthetic_suite.py --root <同一目录>
```

构建使用脚本默认种子 `20261028`。确定性校验通过的 `metadata.sqlite` 与 `data.sqlite` 才是合成绑定。`origin` 为 `synthetic`，`source_id` 为 `synthetic-grid-library-v1`，逻辑模式为 `SG_DATACENTER`。

验收程序使用临时网关配置把电科院达梦数据库绑到这个目录，并调用这些已发布工具：

- 数据表：`search_data_catalog`、`describe_data_table`
- 业务对象：`find_business_objects`、`get_business_object`
- 记录：`query_source_records`
- 时序：`query_database_series`

六组工具都返回带 `origin=synthetic` 的有效数据，门槛才算通过。结果同时保留三处既有边界：2026 年夏季窗口、`SYN_` 扩展表、分钟值由 15 分钟信号零阶保持。这些边界写在来源说明里，验收仍算通过。

验收记录写入 `docs/validation/synthetic-research-suite-20261111/report.json`。记录包含目录路径、`profile=research`、种子、manifest 参数、两份 SQLite 的逻辑哈希，以及六组工具的有效结果摘要。验收不启动、不修改 18001、18003 或 66 上的现有实例。

文档中的 `runtime/synthetic-grid-library/suite-v1` 不作为门槛输入。`service-v7` 和候选夹具也不作为门槛输入。

门槛记录不存在或状态不是通过时，不实现工作台切换，也不实现数据库目录页。

## 三份绑定

| 绑定 | 连接 | 结果标记 |
|---|---|---|
| `dameng` | `config/gateway.database.dameng.json` 中的达梦凭据 | `origin=production`，`source_id=internal-service-copy`，`source_nature=configured_database` |
| `sqlite` | `config/gateway.database.sqlite.json` 中的业务快照 | 配置里的 `origin`；配置未写时为 `origin=snapshot`。`source_id=local-business-copy`，`source_nature=sqlite_snapshot` |
| `synthetic` | 门槛验收通过的研究库目录 | `origin=synthetic`，`source_id=synthetic-grid-library-v1`，`source_nature=synthetic_research` |

三份绑定和活动绑定名写入该实例现有 state 目录，与 `.gateway.applied.json` 同级：`providers/grid-default/bindings.json` 与 `providers/grid-default/active-binding.json`。`active-binding.json` 保存活动绑定名和递增的 generation。切换只改这两个字段。人工维护的 `gateway.json` 保持不变。

没有切换过的实例继续使用配置里的当前数据库，并把该数据库对应的绑定名写入活动状态。实例可以只具备其中一份绑定。未配置、缺文件或连接失败的绑定不能成为活动绑定。

数据表和业务对象使用同一份活动绑定。后续 MCP 调用、工作台手动验证和数据库目录页都读这份绑定。每次调用在开始时取得当时的数据库连接。已经开始的调用保持它开始时的绑定。

每条结果写明绑定名、驱动、`source_id`、`origin` 和 `source_nature`。结果缓存和目录缓存的键包含绑定名、驱动缓存身份、`source_id` 和 `origin`。不同绑定的缓存互不命中。

进程启动时恢复已保存的活动绑定。目标绑定缺文件、校验失败或连接失败时，这次切换不写入，活动绑定保持原值。已保存的活动绑定在启动后失效时，工具返回该绑定不可用。程序不改用另一份绑定。操作员另行选择一份可用绑定。

达梦绑定时，只读 SQL 保持现有关闭规则。SQLite 与合成绑定沿用现有 SQLite 开通规则。国调总线和内网总线保持各自通道。

合成绑定在启动和切换时核对验收记录中的目录、逻辑哈希和 `origin=synthetic`。核对失败按上面的失效规则处理。

## 数据库目录页

门槛通过之后，工作台新增 `/database-catalog`。侧栏名称是“数据库目录”，放在“服务总线目录”旁边。这一页只服务电科院达梦数据库。国调总线和内网总线仍使用 `/bus-catalog`。

页面使用服务总线目录的三栏：

- 左栏列出达梦、SQLite 快照、合成数据。选择一项执行活动切换。页顶显示当前绑定、`origin`、`source_id` 和驱动。合成绑定时，页顶同时显示 2026 年夏季窗口、`SYN_` 扩展表、分钟值由 15 分钟信号保持。
- 中栏有“数据表目录”和“业务对象名录”。支持按名称或编码检索，每页 50 条，可前后翻页。
- 右栏显示选中记录。数据表包含中文名、表名、字段和行数估计。业务对象包含名称、编码、类型和所属表。详情标明当前绑定和 `origin`。

列表和详情只调用这些已发布工具：

- 数据表：`search_data_catalog`、`describe_data_table`
- 业务对象：`find_business_objects`、`get_business_object`

工具返回缺口时，页面显示缺口原文。总数未知时显示未知。空结果保持空结果。页面不另建目录缓存，不提供同页表记录查询，不提供目录同步和目录维护。

能力总览的“查看目录”按当前提供方选择入口。当前提供方是电科院达梦数据库时进入 `/database-catalog`。当前提供方是总线时进入 `/bus-catalog`。

## 验收顺序

1. 研究库确定性校验通过。临时绑定上的六组工具返回带 `origin=synthetic` 的有效数据。验收记录写明三处既有边界。
2. 切换成功后重启仍使用该绑定。失败切换保持原绑定。启动后绑定失效时返回该绑定不可用，不改用其他绑定。进行中的调用使用开始时的绑定。缓存不跨绑定命中。
3. `/database-catalog` 可以切换三份绑定，列出数据表和业务对象，并显示缺口与合成边界。能力总览按当前提供方进入对应目录页。

第 1 项通过之前，不实现第 2 项和第 3 项。
