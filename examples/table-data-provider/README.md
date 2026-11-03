# 数据方工具集：一份契约，三种实现绑定

本项目包含真实数据库操作、独立安装包、MCP服务、HTTP API服务和进程内函数工厂。三个工具同属「数据表目录与读取」这一个工具集，列出表、读取字段和参数绑定查询记录，使用同一层级。MCP与API服务不启动网关，也不读取网关注册文件；原生绑定使用网关实例提供的数据源。

## 先看交付物

- `src/table_data_provider/operations.py`：提供方拥有的三项数据操作，复用数据库公共库。
- `server.py`：独立MCP服务，入口 `table-data-provider`。
- `api.py`：独立HTTP JSON服务，入口 `table-data-api`。
- `native.py`：原生函数绑定工厂，不再套一层MCP。
- `export_contract.py`：从实现导出统一契约及提供方、来源、限制等元数据。
- `verify_registered.py`：只使用标准MCP客户端验证注册后的实际查询。

安装需要公共数据库库（随data-gateway分发）及本服务的依赖，服务实现并不要求启动网关。已有项目环境可离线构建并安装：

```sh
uv build --offline --wheel examples/table-data-provider --out-dir runtime/releases/table-data-provider
uv pip install --offline --no-deps --python .venv/bin/python runtime/releases/table-data-provider/table_data_provider-1.1.0-py3-none-any.whl
```

## 可运行的完整环境

```sh
.venv/bin/python examples/table-data-provider/run_contract_lab.py
```

脚本只生成合成数据，启动独立MCP18009、独立API18019、网关18007和工作台18793。网关默认通过契约预注册11个默认工具集，并配置合成实例数据源以供原生方式使用。数据方的三个`catalog_`工具没有预注册，必须导入契约才出现。端口占用时拒绝启动，Ctrl-C关闭本脚本的进程；现用18001/18003/18005不受影响。

状态目录默认 `runtime/contract-lab`，可通过 `--state` 指定。MCP调用凭据与网关管理凭据分别生成；两个上游服务也各有自己的凭据。数据方进程不接收网关凭据。浏览器只填写认证变量引用，不接触令牌值。

## 导出数据方契约

例如MCP方式：

```sh
.venv/bin/python examples/table-data-provider/export_contract.py --config runtime/contract-lab/provider/native.json --execution mcp --url http://127.0.0.1:18009/mcp --auth-env TABLE_MCP_AUTH --output runtime/contract-lab/team-mcp.json
```

API方式使用 `--execution http --url http://127.0.0.1:18019 --auth-env TABLE_API_AUTH`。原生方式使用 `--execution local`；它不需要远程连接，工厂从实例数据上下文取得后端。

三种文件具有同一个稳定registration_id，公开工具及输入输出保持一致。它们是同一注册的不同装配方式；切换方式属于更新，不会叠加安装三份同名工具。生成器默认不覆盖现有文件，后续修改建议从工作台导出当前契约继续维护。

## 工作台导入、更新、导出与回退

在目标网关的工作台首页导入。首页分成「运行中的工具集」和「未发布的工具集」。填写 MCP 地址即可，不要求对方提供工具集划分；新导入的工具集先出现在未发布。开通后立即进入运行中，不必重启网关。停用则回到未发布。

持续维护同一份文件即可。新增工具会加入；修改工具更新自身定义；完整文件删除成员时，必须确认移除。版本变更保留修订，回退也走预览和校验。单工具导出使用partial范围，不会误删同注册的其他工具。

目录中每个工具集都能导出，包括随软件预注册的默认集合。默认实现模块同样受契约校验，实例修改保存在修订区，不改写软件源码。开关属于实例策略，与提供方定义分别保存。

工具调用示例：先 `catalog_list_tables({})`，再 `catalog_describe_table({"table":"main.SYN_GRID"})`，最后 `catalog_read_rows({"table":"main.SYN_LOAD","filters":{"GRID_ID":"SYN-1"},"limit":4})`。这些示例表只用于生成的合成库，不能带到达梦中猜表名。

## 分开部署数据方服务

MCP服务：

契约实验室的合成库可以直接启动：

```sh
make -C examples/table-data-provider mcp
```

默认地址是 `http://127.0.0.1:18009/mcp`，配置是 `runtime/contract-lab/provider/native.json`。本机回环不强制令牌；对外监听时设置 `TABLE_PROVIDER_TOKEN`。换配置或端口时覆盖 `CONFIG`、`HOST`、`PORT`。

独立部署时：

```sh
.venv/bin/table-data-provider --config /数据方私有目录/provider.json --host 127.0.0.1 --port 18009
```

HTTP服务：

```sh
.venv/bin/table-data-api --config /数据方私有目录/provider.json --host 127.0.0.1 --port 18019
```

provider.json只需database配置。driver可为dameng或sqlite，连接和凭据由数据方维护。远程监听必须设置TABLE_PROVIDER_TOKEN；网关实例单独配置完整Bearer头的环境变量，并在契约connections.headers_env引用。

HTTP契约绑定的是固定POST路径，原始JSON参数进入操作，返回对象按输出schema校验。不要求数据方使用Python；其它语言可以实现同样的HTTP契约。已有总线接口不符合该格式时，由数据方封装适配服务或原生函数，网关不要求生产总线改接口。

原生模式要求实现包已在网关运行环境部署，并配置实例数据源。工厂只初始化和绑定处理函数，不应在导入时提交业务任务或修改数据。契约导入不会安装Python包，也不能跨机器调用进程内函数。

## 作为电科院 MCP 的接入范例

数据方要遵守的交接面见[数据方 MCP 交接](../../docs/integration/数据方MCP交接.md)。

工具集导入会把 `catalog_*` 原样登记为网关工具。电科院不需要先把原生工具改成网关名称。同一服务另外发布 `native_records`：输入是 `code`，输出是 `{code, columns, rows, next_offset}`，不是网关的 Result。

网关侧适配在 `src/table_data_provider/binding.py`。它把已有的 `query_source_records` 映到 `native_records`，并保存核对过的 schema 指纹。指纹变更后启动会拒绝绑定，不会自动接受新契约。文本搜索和指定排序不在这个切片里，调用会被拒绝，不会悄悄丢掉。

实例配置见 `gateway-binding.example.json`。`external_mcp` 只写地址、认证变量名和适配模块。认证值放在 `TABLE_MCP_AUTH`，内容是完整的 `Bearer` 头，不写进配置，也不使用网关自己的令牌。网关进程启动时连接并核对指纹，进程退出时关闭连接。网关不打开数据方的数据库。

真实电科院接入沿用这一份形状：换成对方地址、对方认证变量，并按对方字段重写 `to_native` / `to_gateway` 后重新保存指纹。仓库里不填写真实地址或凭据。运行网关时把本示例源码放到 `PYTHONPATH`，适配模块才能被导入。

## 验证与边界

```sh
.venv/bin/python examples/table-data-provider/verify_registered.py --connection runtime/contract-lab/connection.json --output runtime/contract-lab/client-verification.json
```

普通验证核对表目录、字段与过滤分页；可选的`--require-live-change`用于专项检查注册后新增的合成记录，普通验证不要求额外写入。

本轮使用真实进程、真实回环HTTP和合成数据库验证三种绑定的记录一致、同文件更新、确认移除、修订回退、默认集合导出、禁用旧名调用和重启恢复。达梦实连、真实电科院/华东服务以及完整智能体报告任务仍需在对应环境验收。
