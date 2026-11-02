# 基础表访问：原生函数与外部 MCP 的同一套工具

本例从已有数据表访问工具中选取三个工具：`list_source_tables`、`describe_source_table`、`query_source_records`。实现和输入输出沿用现有网关；工具集ID为 `basic_tables`，不安装其它电网工具集。

示例有两种装配方式：本地网关直接注册已有处理函数；独立数据服务持有数据库，外层网关只通过MCP连接它。后者的网关配置中没有数据库路径或数据库凭据。

## 生成完全合成的数据

从仓库根目录运行，输出目录必须尚不存在：

```sh
.venv/bin/python examples/basic-tables/prepare.py --output runtime/examples/basic-tables
```

生成三套虚构电网目录、一天15分钟间隔的288条负荷记录，以及以下文件：

- `native.json`：直接注册本地处理函数的网关配置，也是独立数据服务配置。
- `mcp-tools.json`：完整外部工具注册定义。
- `external.json`：仅连接外部MCP的网关配置。
- `synthetic.db`：仅包含脚本生成数据的数据库。

## 方式一：原生处理函数注册

```sh
.venv/bin/python -m data_gateway --config runtime/examples/basic-tables/native.json --host 127.0.0.1 --port 18011
```

该网关有4个平台接口和3个数据工具。Python加载入口为 `data_gateway.basic_table_toolset:load`，无需修改平台代码。

## 方式二：独立MCP服务后再注册

先在一个终端启动数据提供方：

```sh
.venv/bin/python -m data_gateway.basic_table_toolset --config runtime/examples/basic-tables/native.json --port 18009
```

该独立服务只提供3个数据工具。再在另一个终端启动外层网关：

```sh
.venv/bin/python -m data_gateway --config runtime/examples/basic-tables/external.json --host 127.0.0.1 --port 18011
```

两种方式都使用18011用于比较，应分别运行，不要同时占用此端口。18009和18011都不是现用本地联调端口；启动前仍应检查是否被其它程序占用。

调用顺序相同：先 `list_source_tables({})`，使用返回的表引用调用 `describe_source_table`，再 `query_source_records`。本例可查询 `main.SYN_GRID`，或查询 `main.SYN_LOAD` 并以 `{"GRID_ID":"SYN-1"}` 过滤。所有字段都来自发现结果；没有通用SQL工具。

外部定义可以从提供方实现导出，也可以用 `toolset_import` 从运行服务发现后生成；平台的加载、契约查询和开关与其它工具集相同。不要同时加载默认全集和本例，否则同名工具会被正确判定为冲突。

## 用于达梦

三个工具使用现有数据库适配层，不使用本例表名写死查询。内网部署时把提供方配置中的数据库连接改为该环境的达梦配置，声明实际数据环境，并修改外层连接为同一环境。重新发现并验证表引用后调用，不能把合成库的 `main` schema 和示例表名带到达梦。

远程监听独立服务需要设置专用 `BASIC_TABLE_PROVIDER_TOKEN`；外层连接使用 `headers_env` 显式引用保存完整 `Bearer …` 头值的环境变量。网关自己的认证令牌与提供方凭据独立。库内数据只在提供方访问，外层网关不持有其数据库连接。

本轮实际验证使用合成库和真实本机HTTP MCP：两种方式的输入输出schema、表目录、字段结构和记录结果一致。达梦实连仍需在内网验证，不能用本轮结果代替。

## 从工作台完成真实接入

运行以下命令会启动三个独立进程：数据方 MCP 服务、初始没有数据工具的网关、网关工作台。脚本生成专用合成库，不读取已有业务库，也不修改现用联调实例：

```sh
.venv/bin/python examples/basic-tables/run_workbench_demo.py
```

打开 `http://127.0.0.1:18793/toolsets`：

1. MCP地址填 `http://127.0.0.1:18009/mcp`，认证环境变量名填 `BASIC_TABLE_AUTH`，点击“连接并发现工具”。
2. 检查三个原生工具的说明和公开名称，填写工具集名称、提供方、用途；可新建工具集，也可填写已有ID追加成员。
3. 点击“校验并注册发布”。网关重新核对上游契约，检查名称、环境及定义，成功后保存注册并切换运行目录。
4. 点击“进入工具验证”，选择 `query_source_records`，表引用填写 `main.SYN_GRID`，执行后可看到三个合成电网记录。也可先列目录再查询表结构。

数据方进程独立持有数据库；网关的基础配置是 `toolset_sources: []`，没有数据库配置。注册是在浏览器操作后才生效，不是启动时预装。当前实例的注册文件保存在状态目录 `toolset-management`，重启同一实例会恢复。MCP客户端需要刷新工具目录后使用新接口。

脚本的默认状态目录为 `runtime/examples/workbench-registration`。可用 `--state` 选择另一个隔离目录；重复运行同一目录会保留已注册工具。三个端口有任一个已被占用就拒绝启动，按 Ctrl-C 关闭三个演示进程。凭据在每次启动时独立生成，浏览器只填写环境变量引用。
