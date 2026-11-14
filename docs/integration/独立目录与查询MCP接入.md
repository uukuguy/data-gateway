# 电科院三入口接入说明

> 以下端点和工具发布状态为历史部署记录；当前源码工具集以 [服务总线指南](Capstone服务总线调查工具与长程执行指南.md) 为准。

2026-11-05，三区研发部署并验证。目录与结构化查询服务版本 `0.1.1`；原数据网关三环境一致更新为 `0.1.0-20261105-0e074f29`。

## 连接什么

| 名称 | 地址 | 当前能力 |
|---|---|---|
| 电科院内网服务总线 | http://192.168.72.66:18001/mcp | 原网关 provider `epri-service-bus`，开通 `epri_measurement` 2个总线工具；原生发现4服务52方法 |
| 电科院目录 MCP | http://192.168.72.66:18021/mcp | 11工具：对象、关系、区域、指标/单位和表语义 |
| 电科院结构化查询 MCP | http://192.168.72.66:18023/mcp | 5工具：说明、表发现、表结构、查询预检与执行 |

总线工作台：http://192.168.72.66:18787。

这里的总线就是原数据网关已有的“电科院内网服务总线”provider，不是独立研发的 `epri-mcp`。复用原18001入口与18787工作台，原达梦 provider 同时保留。已修正总线可用性依赖实例级数据库后端的错误判断；多余18025/18811容器已移除，旧状态卷仅留作备份。

总线工具连接232:2030，原生发现和量测调用不访问数据库。仅开通 `epri_measurement` 两工具，另外5个旧总线工具集未开通。网关进程仍为达梦 provider 持有数据库凭据，不能据此宣称进程级隔离。

**工具选择边界：** 原18001端点实际发布57工具（5平台、50达梦、2总线）。总包的 `requested_tool_scope` 标出本次所需总线工具集，属于接入意图，连接JSON本身不强制过滤或授权隔离。Capstone应在任务可用工具中选择这两个总线工具；不能把发现57工具说成已完成“仅总线”访问控制。需要严格隔离时，应实现网关按provider授权的过滤能力，无须再造网关实例。

## 交付文件如何使用

连接总包：`runtime/connections/epri-intranet-three-services.json`。包含三份 `connection`、能力计数及 Capstone 受管资源安装请求。总包是交接格式 **`epri-capstone-connection-bundle/1`**，不是 Capstone 网关注册表替换文件，也不是当前UI的一键三服务导入格式。

三个可单独使用的连接文件：

- `runtime/connections/epri-intranet-service-bus.json`
- `runtime/connections/epri-directory-mcp.json`
- `runtime/connections/epri-query-mcp.json`

单文件均采用 Capstone 已支持的 `{name,transport,url,headers}` 格式，`transport=streamable-http`；已用三区 Capstone 的连接解析器验证。文件含访问令牌，权限600，不应作为任务附件、提示词或公开文档。

要在同一任务同时使用三者，Capstone 应分别登记三个 **受管远程 MCP 资源**，在同一任务中授权这些资源。现有“网关连接列表”只选一个网关，增加三个列表项不等于同时启用三个服务。

对接步骤：

1. 后台为三个资源各保存 Authorization 请求头，使用总包中对应 `secret_refs` 名称做资源级绑定。绑定应限定工作区、资源ID、源URL和 `mcp_remote` 类型；令牌值来自对应 connection，不进入任务上下文。
2. 将每项 `managed_resource_install` 作为受管资源安装请求。`source.revision` 是本次真实发现的契约指纹；若服务契约之后变动，重新发现并审阅新版本。
3. 在同一任务中授权三个资源。通过 Capstone 的资源工具发现/调用；其稳定工具标识包含资源身份，目录与查询同名工具不会相互覆盖。
4. 完成一次实际用户任务再记录应用验收。本次已验证真实 Capstone MCP适配器发现和调用，没有替用户工作区执行安装/启用；连接先交用户。

## 一条已经验证的组合路径

1. 目录 `find_business_objects` 找到明确电网对象，保留完整 `object_ref`。
2. 目录 `list_object_metrics` 查该对象的指标编码与单位定义；`get_business_object` 查看源字段和关系。
3. 总线 `discover_measurement_services` 获取实际 service/method/constraints；`query_measurement_history` 使用原始对象ID和指标编码查询短窗口。
4. 查询服务 `prepare_data_query`/`execute_data_query` 对同一目录对象做精确键核对，或执行已授权的关联聚合。

三区实测：目录对象与查询结果身份一致；2021年历史短窗口返回8条总线记录；关联聚合成功。总线返回 `partial` 的原因是 `source_unit_not_provided`，不是请求失败。目录有单位定义不自动等于这批量测单位已核准。业务载荷、对象ID和原始结果保留在三区证据目录，本地报告仅含摘要。

目录和查询的 `source_instance=epri-intranet` 表示同一来源环境；两个服务有各自实例ID。原生总线用源ID和endpoint记录出处，不假定三个入口有共同事务快照，也不视为三个独立证据来源。

## 独立性与只读边界

两服务单独项目、wheel、镜像、进程、令牌和连接配置。独立镜像不含网关包；互相停止对方服务后，剩下的服务均完成真实数据库读取。不导出设备目录，不启动全表预处理缓存构建。

目录只暴露固定目录能力；查询只接受受控DSL，不接受原生SQL。两者只访问配置允许的表，SQL值绑定参数。每次达梦连接设置 `SET TRANSACTION READ ONLY`，设置失败就拒绝查询；连接关闭前回滚。该语法来自[达梦事务文档](https://eco.dameng.com/document/dm/zh-cn/pm/management-affairs.html)，三区实际读取验证通过。

现用数据库账号本身仍有写入/管理权限；没有擅自修改账号或授权。当前保护是允许表、生成式SELECT和数据库只读事务三层，不能把账号本身称为只读账号。生产使用应另配最小权限账号。

默认单SQL20秒、整个调用60秒、最多1000行/2MB。原生驱动取消已测试：1秒配置约2.286秒返回数据库超时；不是客户端放弃后任查询继续。大表任意扫描仍可能超时，应使用索引条件和时间分片。

## 运维

三区目录：`/opt/epri-mcp/20261105`。Compose 项目 `epri-independent`。

```sh
cd /opt/epri-mcp/20261105
/usr/local/bin/docker-compose -p epri-independent ps
/usr/local/bin/docker-compose -p epri-independent logs --tail=50 catalog query
```

配置在 `config/`，各自凭据在 `secrets/catalog`、`secrets/query`，仅服务UID10001可读。总线复用原网关认证，令牌不在独立MCP Compose中配置。总线只增加192.168.40.232/32经192.168.72.254/eno4的持久路由，没有改默认路由。

`/health`只检查进程状态；真实源可用性需调用工具。目录结构缓存默认300秒，可用搜索的 `refresh=true` 刷新；读取时间不等于源最近修改时间。查询服务没有既有网关聚合缓存，不能将两者的缓存命中能力混为一谈。

## 验收证据

- [脱敏组合摘要](../validation/provider-coexistence-2026-11-05/acceptance-summary.json)
- 独立amd64容器：目录9项、查询9项，共18项测试通过。
- MCP握手、工具Schema、认证拒绝、源身份一致、预检指纹、越模式拒绝、关联聚合和区域分页通过。
- 三区Capstone `managed_resource_mcp` 实际发现并调用三入口，73个工具取得互不冲突的资源工具ID（原网关57、目录11、查询5）；这不是73个总线工具；3份连接和安装请求解析通过。
- 用户工作区安装、任务授权和完整智能体研究任务尚未执行，不能把适配器验证称为应用任务验收。
