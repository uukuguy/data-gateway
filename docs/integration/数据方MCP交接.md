# 数据方与数据网关的 MCP 交接

本文给电科院数据团队。它说明一个数据服务要顺利接入数据网关时，MCP 交接面必须满足的条件，并指出 `examples/table-data-provider` 里对应的示范文件。

网关侧如何编写适配、核对指纹和启动进程，见[外部 MCP 接入说明](external-mcp-adapter.md)。真实电科院地址、认证和工具资料仍未接入。范例使用本机合成库，不能当成电科院服务。

## 交接的是 MCP 服务

数据方交付一个独立的 Streamable HTTP MCP 服务。数据库、连接和凭据留在数据方。网关不接收对方内部达梦的账号，也不打开数据方的数据库。

工具保持数据方自己的名称和字段。网关团队根据下面的材料判断它能支撑哪个已有业务入口，并编写参数与结果转换。数据方不需要先把工具改成网关工具名，也不需要一次适配整个平台。首次只选一个已经能查询的工具。

填写 MCP 地址即可导入工具集。新导入的工具集默认不启用，开通由网关实例操作。把原生工具接到已有业务入口时，客户端继续调用网关已有的工具名，原生名称不进入对外目录。

## 服务必须满足的条件

### 连接与认证

- 给出内网 Streamable HTTP 地址，包括服务路径。
- 认证使用数据方自己的请求头。不要复用网关令牌。
- 凭据通过约定渠道交付。配置和契约里只写请求头名称和环境变量名，不写凭据值。调用方环境变量中的值是完整请求头，例如 `Bearer ...`。
- `/health` 可以不校验认证，并返回服务是否在运行。对外监听必须启用数据方自己的令牌。

示范里，数据方进程读取 `TABLE_PROVIDER_TOKEN`。网关进程用另一个变量 `TABLE_MCP_AUTH` 携带完整的 `Authorization` 头。

### 工具契约

每个要被网关使用的工具同时满足：

- `tools/list` 中的名称稳定。
- 输入是自包含的 JSON Schema，能通过 Draft 2020-12 校验。不要使用指向外部文档的 `$ref`。
- 有明确的 `outputSchema`。成功调用的 `structuredContent` 是一个对象，字段与该 schema 一致。
- 注解给出三个布尔值：`readOnlyHint`、`destructiveHint`、`openWorldHint`。只读查询的 `readOnlyHint` 为真。网关不根据工具名称推断副作用。

导入为网关工具时，缺少 `outputSchema` 或上述三个注解的工具会被拒绝。接到已有业务入口时，网关还会在启动时比对已核对的输入、输出 schema；`readOnlyHint` 不为真时，绑定不会建立。

### 结果、空数据和失败

无记录、无权限、超时和断连必须能从协议结果上区分。

- 无记录返回成功，`structuredContent` 中的记录列表为空。不要把空结果标成工具错误。
- 工具执行失败时使用 MCP 的错误结果。网关把它记为上游工具错误，不把它当成“没有数据”。
- 分页规则固定，并写明单次最大条数、时间范围和通常耗时。示范使用 `next_offset`：还有下一页时给出继续读取的偏移，没有下一页时为 `null`。

### 一个服务里有多组工具

发布资源 `data-gateway://toolsets`，媒体类型 `application/json`。内容满足：

- `contract_version` 为 `1`。
- `toolsets` 非空。每一项有 `id`、`title`、`description`、`tools`。
- `id` 只使用字母、数字、`_`、`.`、`-`，最长 128。
- `tools` 是非空列表。元素可以是工具名，或 `{name, level}`。`level` 只使用 `business`、`provider_global`、`provider_fallback`。
- 提供方名称和版本写在该工具集上，或写在描述符顶层。
- 可选的 `registration_id` 使用字母、数字、`_`、`.`、`:`、`-`，最长 160，并保持稳定。
- 每个 `tools/list` 发现的工具恰好出现在一个工具集中。

划分不完整时，网关把整个服务收成一个工具集。同一工具集里的工具使用同一选择层级。

### 变更

字段、类型、必填项、注解或业务口径变更前通知网关团队。网关保存核对过的 schema 指纹，启动时与线上工具比较。指纹不一致时拒绝绑定，不会自动接受新契约。变更期间的调用结果不被接受。

## 首次接入要交的材料

外网协作只使用合成请求和合成响应。真实数据和真实凭据留在内网。

| 项目 | 要填写的内容 |
|---|---|
| MCP 地址 | 内网 Streamable HTTP 地址及服务路径 |
| 认证方式 | 请求头名称、凭据如何申请与更新；凭据通过约定渠道交付 |
| 工具名称 | `tools/list` 返回的原生名称 |
| 输入 | 字段名称、类型、必填项，以及一个合成示例 |
| 输出 | 字段名称、类型，以及一个合成示例 |
| 业务定义 | 指标含义、单位、对象编码、区域归属、时区、时间窗边界 |
| 可见范围 | 哪些年份、区域、粒度可用；哪些内容暂时没有 |
| 查询限制 | 单次最大时间范围、条数、分页办法、通常耗时 |
| 空数据和失败 | 无记录时怎么返回；无权限、超时、断连分别怎么识别 |
| 只读确认 | 该工具是否只查询；有没有写入或触发计算 |
| 变更联系人 | 谁负责字段或口径变更通知 |

## 示范代码

`examples/table-data-provider` 在同一个 MCP 进程里示范两种交接。

目录工具 `catalog_list_tables`、`catalog_describe_table`、`catalog_read_rows` 返回 `{status, data, gaps, provenance, calculation}`，记录在 `data.rows`。这个结果对象定义在示例包内，MCP 进程不导入 data-gateway。导入后按原名登记为网关工具，同属工具集 `table_catalog`（数据表目录与读取）。

原生工具 `native_records` 保持数据方自己的字段：输入 `code`、`limit`、`offset`、`columns`、`match`，输出 `{code, columns, rows, next_offset}`。它放在工具集 `table_records`。网关把它接到已有的 `query_source_records`，客户端不调用 `native_records`。`code` 是 `schema.table`。`match` 是参数绑定过滤，不做文本搜索，也不做指定排序。

数据方照着实现的文件：

| 文件 | 它示范的交接面 |
|---|---|
| `examples/table-data-provider/src/table_data_provider/operations.py` | 四个操作。`native_records` 返回原生 `NativeRecordPage`；三个 `catalog_*` 返回上面的结果对象。读取使用标准库 sqlite。 |
| `examples/table-data-provider/src/table_data_provider/server.py` | MCP 服务、只读注解、`/health`，以及 `data-gateway://toolsets`。 |
| `examples/table-data-provider/src/table_data_provider/partition.py` | `table_catalog` 与 `table_records` 的划分和层级。 |
| `examples/table-data-provider/src/table_data_provider/authentication.py` | 数据方自己的 Bearer，与网关令牌分开。 |
| `examples/table-data-provider/README.md` | 启动、凭据，以及「作为电科院 MCP 的接入范例」。 |
| `examples/table-data-provider/Makefile` | 本机启动 MCP，默认 `http://127.0.0.1:18009/mcp`。 |

本机查看该服务：

```sh
make -C examples/table-data-provider mcp
```

默认配置是示例目录里的 `provider.json`。`make` 会在旁边生成 `sample.sqlite`。回环地址可以不设令牌。换地址、端口或配置时覆盖 `HOST`、`PORT`、`CONFIG`。

下面两个文件由网关团队维护，数据方用来对照字段，不必自行修改：

- `examples/table-data-provider/src/table_data_provider/binding.py`：把 `query_source_records` 映到 `native_records`，并保存 schema 指纹。
- `examples/table-data-provider/gateway-binding.example.json`：实例配置只写地址、认证变量名和适配模块。

`export_contract.py`、`api.py`、`native.py` 示范目录工具的契约导出、HTTP 和进程内装配。电科院这条 MCP 交接不依赖它们。

## 网关团队拿到材料之后做的事

网关团队确认该工具支撑哪个已有入口，编写同步的输入、输出转换，核对 schema 后把指纹写入适配模块，并在实例配置 `external_mcp` 中写入地址、认证变量名和适配入口。进程启动时连接并核对指纹，进程退出时关闭连接。已有记录提供方不会被第二次绑定悄悄替换。

真实电科院接入沿用这一份形状：换成对方地址和认证变量，按对方字段重写转换并重新保存指纹。仓库里不填写真实地址或凭据。
