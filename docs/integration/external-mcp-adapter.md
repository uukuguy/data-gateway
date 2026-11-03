# 把一个外部 MCP 数据工具接入数据网关

本文给电科院数据团队和数据网关开发人员使用。目标是先接通一个有用的查询，再逐项增加能力。数据方要遵守的交接面和示范文件见[数据方 MCP 交接](数据方MCP交接.md)。

工具集导入可以只填一个 MCP 地址，新工具集默认不启用。把对方的原生工具接到已有业务入口，还要一份已核对的适配模块，并写入实例配置 `external_mcp`。网关进程启动时连接、核对保存的 schema 指纹，退出时关闭连接。可运行范例是 `examples/table-data-provider`：`native_records` 保持对方自己的字段，网关把它接到 `query_source_records`。电科院真实地址、认证和工具资料仍未接入，不能把范例里的合成服务当成电科院。

## 1. 双方先做什么

| 负责人 | 首次接入需要做的事 | 交付物 |
|---|---|---|
| 电科院数据团队 | 选一个已能查询的原生 MCP 工具，说明怎么连接、输入什么、输出什么 | 连接信息、工具说明、合成请求与响应样例 |
| 数据网关团队 | 判断这个工具适合支撑哪个业务入口，编写参数和结果转换，完成接入测试 | 适配代码、测试、部署配置 |
| Capstone 联调人员 | 用实际业务指令核对可发现性、查询结果与缺口表达 | 一项可复现的业务验收结果 |

电科院不需要先把全部工具改成网关的工具名称，也不需要提供内部达梦数据库的账号。双方通过 MCP 服务协作。

## 2. 电科院先提供这一张表

选择一个查询即可，例如“按省份和时间查询负荷”。不要一开始适配整个大数据平台。

| 项目 | 请填写的内容 |
|---|---|
| MCP 地址 | 内网 Streamable HTTP 地址及服务路径 |
| 认证方式 | 使用什么请求头、凭据如何申请与更新；凭据通过内网约定渠道交付 |
| 工具名称 | 实际 tools/list 返回的原生名称 |
| 输入 | 字段名称、类型、必填项及一个合成示例 |
| 输出 | 字段名称、类型及一个合成示例 |
| 业务定义 | 指标含义、单位、对象编码和区域归属、时区、时间窗边界 |
| 可见范围 | 哪些年份、哪些区域、什么粒度；哪些内容暂时没有 |
| 查询限制 | 单次最大时间范围、条数、分页办法、通常耗时 |
| 空数据和失败 | 无记录时怎么返回，没权限、超时、断连分别怎么识别 |
| 只读确认 | 该工具是否只查询数据，有没有写入或触发计算等副作用 |
| 变更联系人 | 谁负责工具字段或业务口径变更通知 |

外网协作材料只使用合成样例。真实数据和真实凭据留在内网。

## 3. 网关团队先决定“接到哪里”

拿到上述材料后，先做业务判断，而不是直接把原生工具发布出去。

- 能支撑已有业务工具：编写转换，接入该业务工具。例如原生记录查询可支撑 `query_source_records`。
- 能力与已有工具部分重合：先明确对象、单位和口径的差异；保留来源身份，不自动拼接或切换。
- 属于新的专有能力：另行设计有业务价值的网关工具。本轮组件尚未实现自动发布外部专有工具。

目前已跑通的独立接入路径是记录查询。时序入口已有提供方接缝，但不能因为接通记录查询，就声称指标发现、区域目录、潮流模型等都已可用。

## 4. 先运行仓库自带的接入示例测试

以下命令不需要研发服务器、达梦或真实凭据，在仓库根目录执行：

```sh
.venv/bin/python -m unittest discover -s tests -p test_mcp_provider_http.py
.venv/bin/python -m unittest discover -s tests -p test_external_only_provider.py
```

两项都应显示 `OK`。

第一项会临时启动一个本机随机端口的合成 MCP 服务，验证独立认证、任务标识传递和同一会话的两次调用，结束后关闭服务。第二项验证：没有本地数据库时，原来的 `query_source_records` 仍能由外部 MCP 提供数据，前端工具 Schema 不变。

可直接参考这两个文件：

- `tests/test_mcp_provider_http.py`：连接外部服务并调用。
- `tests/test_external_only_provider.py`：把适配器绑定到已有网关业务入口。

## 5. 真实工具的适配代码怎么写

下面仅示范一个原生工具：`native_records(code)`，返回结构化结果 `{"rows": [...]}`。实际接入必须按对方真实字段编写转换，不能直接套用这个假设。

```python
from data_gateway.contracts import result
from data_gateway.mcp_provider import MCPReadBinding
from data_gateway.mcp_provider_connection import connect_mcp_provider
from data_gateway.provider_contracts import OperationDefinition
from data_gateway.providers import ProviderDescriptor


def to_native(arguments):
    # 这里由网关团队确认：业务入口的 table 参数如何映射到原生查询。
    return {"code": arguments["table"]}


def to_gateway(native_result):
    # 这里只适用于已确认原生结构为 {"rows": [...]} 的工具。
    payload = native_result.structuredContent
    return result("ok", {"rows": payload["rows"]})


async def attach_and_use(gateway, endpoint, provider_headers, reviewed_fingerprint):
    async with connect_mcp_provider(
        endpoint, headers=provider_headers, timeout=30
    ) as connection:
        adapter = await connection.bind([
            MCPReadBinding(
                operation="records.query",
                native_tool="native_records",
                schema_fingerprint=reviewed_fingerprint,
                input_mapper=to_native,
                output_mapper=to_gateway,
            )
        ])
        gateway.providers.register(
            ProviderDescriptor(
                provider_id="epri.platform",
                label="电科院大数据平台",
                kind="external",
                channel="mcp",
                source_id="epri.platform",
            ),
            {
                name: OperationDefinition(handler, revision="1")
                for name, handler in adapter.operations().items()
            },
        )
        gateway.record_provider_id = "epri.platform"
```

这段映射就是适配模块要做的事。可执行的对应实现是 `table_data_provider.binding`，进程生命周期在 `install_external_mcp`：`server` 启动时进入，进程退出时关闭。实例配置只指向适配模块，不在 JSON 里重算指纹。不能调用完函数就退出连接，再继续使用其中注册的适配器。

上述参数由哪里来：

| 参数 | 来源 |
|---|---|
| gateway | 网关启动代码创建的 Gateway 对象 |
| endpoint | 电科院提供的内网 MCP 地址 |
| provider_headers | 为电科院服务单独申请的认证信息，不使用网关自己的令牌 |
| reviewed_fingerprint | 网关团队核对原生输入输出 Schema 后保存的指纹 |

如何取得指纹：在内网连接后，用 `connection.session.list_tools()` 找到指定工具，对该工具调用 `tool_schema_fingerprint(tool)`。核对字段及业务说明后，把这个值保存到适配器配置。正式启动时使用保存的值进行比较，不能每次自动计算新值并直接接受。

只读工具应在 MCP 声明中提供 `readOnlyHint=True`。若现有服务没有该声明，网关团队确认工具只读后，可在绑定中设置 `read_only_reviewed=True`；这项确认不替代服务端的访问权限控制。

## 6. 什么算首次接入完成

首次接入只验收选定的那项业务能力：

1. 内网握手和工具发现成功，认证错误能明确识别。
2. 已核对的请求能返回预期对象、单位、时间与数据；分页没有遗漏。
3. 无数据、没权限、断连、超时分别得到正确表达。
4. 日志能按任务和运行标识串起网关与原生调用，不保存参数和业务响应。
5. 上游工具变更后旧绑定失效，重新核对后才能启用。
6. Capstone 用一条实际业务指令完成端到端核对，记录可用范围和剩余缺口。

完成一项后再增加下一项操作。替换旧能力要明确选择新的提供方与版本，注册新工具不会自动替换旧绑定。

## 7. 当前还缺什么

- 电科院真实地址、认证、工具资料和内网实测。范例配置不能代替这些材料。
- 凭据轮换的运维策略尚未规定。注册传输在传输失败后会重连一次并重新核对契约；凭据变化会使用新连接。业务绑定使用进程启动时的连接，凭据变化需要重新启动网关进程。
- 外部专有工具的受控发布机制。范例里的 `native_records` 仍通过工具集导入后默认不启用；本轮业务切片走的是接到 `query_source_records`。

因此，数据团队现在可以先完成第2节的资料和一个合成调用样例；网关团队负责后续适配和装配，不能把这项工作推给数据团队自行猜测。
