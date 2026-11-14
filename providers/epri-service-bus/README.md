# 电科院服务总线 Provider

这是数据网关宿主加载的插件，不是独立 MCP，不提供独立启动入口。内网/生产身份仍由注册及连接配置区分。

Capstone接入与长程执行使用[当前正式指南](../../docs/integration/Capstone服务总线调查工具与长程执行指南.md)，其中按实际生产入口说明六组组合、引用类型、任务推进和恢复；旧测试入口默认停用，开发中的查询入口按实际发现启用。

## 命令

```sh
make help
make install UV_FLAGS=--offline  # 需要本机依赖缓存
make test
make investigation-check  # 合成总线的真实 MCP stdio 验收
make build UV_FLAGS=--offline   # 构建包含插件的网关 wheel/sdist
```

源码由主项目 pyproject.toml 一起打包，安装网关后可导入 epri_service_bus。无需另装第二个发行包。测试使用合成传输/临时库，不连接内网；build不创建或部署新实例。

## 实现归属

- `context.py`：仅保留不携带数据库资源的 `NativeBusContext`。
- `measurement.py`、`measurement_api.py`、`measurement_batch.py`：源协议、准确条件查询与分块。
- `service_manifest.py`：原生服务发现清单。
- `investigation.py`、`implementation.py`：当前六组生产/通用能力加一组测试，共41工具的执行与MCP绑定。
- `analytics.py`、`exploration.py`：有界分析、探索计划与覆盖。

旧CSV/预绑定总线工具集、实现和兼容绑定已经移除。网关其他示例仍使用的通用CSV、SQLite/合成数据集能力归宿主 `data_gateway`，不属于本provider，也不作为总线工具发布。当前provider使用准确源编码，不依赖CSV目录或数据库回退。

独立目录与查询 MCP 仍在services/。不在本项目保存真实数据、令牌或部署凭据。

原生批量入口 `query_measurement_batch` 由 `measurement_batch.py` 实现：自动对象/时间分片、预算内执行、plan_id + offset 无状态续取，失败不自动重试。源特征与秒级查询不拆时间。调用说明见 [服务总线批量查询](../../docs/integration/服务总线批量查询.md)。

## 调查和探索验收

当前服务总线调查提供 7 组、41 个工具（其中测试组7个默认停用），涵盖发现、获取、统计、事件、相似匹配和质量。探索范围及成本计划只检查已有查询定义，不访问源；取数、分析和任务推进使用显式调用。目录 MCP 独立授权，服务总线工具不回退数据库。

在仓库根目录运行 `make bus-investigation-check`，或在本目录运行 `make investigation-check`。两者运行 `scripts/validate_bus_investigation.py`，默认将结果写入 `runtime/validation/bus-investigation/<时间>/synthetic-mcp.json`；可分别用 `BUS_INVESTIGATION_OUTPUT` 或 `INVESTIGATION_OUTPUT` 覆盖。脚本通过真实 MCP stdio 调用合成总线传输，不连接真实服务；通过不代表内网连通或生产数据验收。调用与限制见 [Capstone 服务总线调查指南](../../docs/integration/Capstone服务总线调查工具与长程执行指南.md)。

设计与工具说明见 [服务总线 Provider 设计逻辑与组合使用指引](../../docs/integration/服务总线Provider设计逻辑与组合使用指引.md)。

## 生产模型与快捷目录

`measurement`保留原量测连接，新增`service_bus_models`保存独立模型源，互不替换、不自动回退。示例为[模型源配置](../../config/providers/epri-service-bus.production-models.example.json)，把该顶层字段合并进实例的固定网关配置后按现有配置发布流程应用。运行期间修改文件需要重新加载；不把示例文件自动当生产实例配置。

`model_sources.py`实现已核准的`getDataList`调用和持久化目录。`discover_bus_models`读取配置入口，`query_bus_model_records`按白名单分页读取，`search_bus_catalog`仅查本地索引，`refresh_bus_catalog`显式刷新一表的有限页并支持续取。目录分源保存，保留原编码`source_codes`及显示属性。新的刷新完成前保留旧完整目录，失败不改变其更新时间。完整性为分页过程完整，不是源端强一致快照，也不证明量测有数据。

未配置生产模型源时原量测调查工具继续工作；模型配置错误只影响对应模型工具的就绪状态与调用，不阻断量测工具。模型适配不依赖达梦或目录MCP。源目录已通过ConModel.getDataListBySQL读取SG_META_*，与手工业务表白名单分开。操作与验收边界见[生产模型和本地目录](../../docs/integration/服务总线模型数据与本地目录.md)。


## 默认生产模式

默认配置config/gateway.epri.json关闭旧研发量测，只启用生产模型及独立生产量测映射；研发通道须显式选择config/gateway.epri-test.json。生产取数由production_measurements.py实现，不经过旧测试传输，不回退或混源。三个独立工具为discover_production_measurements、prepare_production_measurement_query、fetch_production_measurements，结果引用复用已有分析能力。当前两张2020历史分表和待确认语义见[独立生产通道指引](../../docs/integration/生产量测按需读取与源隔离.md)。


“原量测测试源”独立工具集默认停用，不会因测试连接已配置就自动发布；默认生产6组34工具。目录增加metrics种类，976条源指标定义可本地按指标/适用对象查询，单位建议保留工程推断依据。
