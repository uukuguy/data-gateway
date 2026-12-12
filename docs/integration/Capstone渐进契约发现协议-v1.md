# Capstone 渐进契约发现协议 v1

2026-11-07。网关已实现，本机版本`20261107-progressive-discovery-final`；[验收记录](../releases/2026-11-07-progressive-discovery-v1.md)及[实际握手样例](progressive-discovery-v1.handshake.example.json)。当前仅本机联调发布；Capstone 适配器仍需接入本协议。旧 tools/list、discover_gateway 和 describe_gateway_contract 保持兼容，不要求旧客户端切换。

## 接入时机与传输

只在任务选中本服务后建立会话。initialize 的 capabilities.experimental["data-gateway/progressive-discovery"] 声明 version="1"、identity、access_view_id、publication_revision、fingerprint_version、三个 entries 和 limits。握手不包含业务工具目录或业务 Schema；通用 MCP instructions 保留简短使用边界。

三个入口使用标准 MCP resources/read，不使用 SDK 无法识别的自定义请求类型，不新增模型菜单工具。入口 URI 由握手的 entries[操作].uri_template 提供；将请求对象编码为 UTF-8 JSON，再用无填充 base64url 替换 `{request}`。当前模板为 `gateway://discovery/v1/<操作>/{request}`。不要拼业务工具名或假定当前数量。

客户端使用 read_resource(uri)，从 contents[0].text 取得 JSON。输入契约在握手内完整给出；初始化后无需 tools/list 或全量 describe。没有扩展或版本不支持时明确降级到原路径一次，不重复探测两套协议。

## 目录、选择与缓存

初次请求 `catalog` 默认使用 `view="toolsets"`，按需切换到 `view="tools"`。两种视图均可按握手中 `entries.catalog.input_schema` 声明的字段筛选。可选的 `provider_id`、`toolset_id`、`operation_role` 和 `discovery_role` 用精确值匹配，多项条件必须同时成立。角色值包括版本。省略条件可浏览完整授权目录。无匹配时返回空列表，调用方不能据此判断未授权服务是否存在。

默认每页 20 项，最多 50 项，响应正文上限 128 KiB。返回 `total`、`truncated`、`next_cursor`。续页将 `next_cursor` 传入 `cursor`，保持原有视图、筛选条件和 `publication_revision`。变更条件需从第一页开始。发布变化返回 `publication_changed`，服务端只保留当前快照。

先查来源说明，再按已选提供方查找预检操作的请求示例分别如下。

```json
{"view":"tools","discovery_role":"source-description/1","publication_revision":"<握手版本>"}
```

```json
{"view":"tools","provider_id":"<目录返回的提供方ID>","operation_role":"query-preflight/1","publication_revision":"<握手版本>"}
```

工具集视图按提供方和工具集分组。`tool_count` 只计匹配的已发布工具。`operation_roles` 最多列 16 种角色，`operation_roles_truncated=true` 时可继续精确筛选。`entry_tools` 最多列两个符合推荐条件的入口，可以为空。`purpose_samples` 仅供了解用途。筛选仅影响结果项及入口，顶层 `providers` 仍描述当前授权范围。角色声明不能替代输入契约、调用权限或来源核对。

工具项包含 name/id/provider_id/registration_id/toolset_id/tool_key，capability 摘要、效果声明、tool_contract_revision、summary_revision、section_fingerprints 和 output_schema_state。tool_key 是网关生成的组合身份键，客户端原样回传；不假定不同provider的短tool_id唯一。效果未声明为unknown，不能推断可执行权限。

目录不含精确Schema。摘要足够时直接取精确input_schema；只有用途或组合不清楚才补usage，需要解析结果再取output_schema。已有当前授权视图的目录和同版本契约缓存时复用，无须固定先调用discover_gateway。

缓存键至少包括 identity.instance_id、access_view_id、tool_key、tool_contract_revision、section及其指纹。access_view_id是许可范围的隔离标识，不是凭据、身份认证或授权令牌；不同实例必须隔离。更新发布后重新核对工具绑定，即使某些正文可复用也不能继续使用旧发布绑定。

## 批量精确契约

contracts 一次最多8工具，每项1–4个不重复 sections：usage/input_schema/output_schema/complete；UTF-8 JSON响应正文最多512KiB。所有入口请求JSON最多16KiB。精确Schema不截断，超限明确拒绝，客户端缩小本次批量。

```json
{
  "publication_revision":"<握手版本>",
  "requests":[
    {"tool_key":"<目录原样值>","tool_contract_revision":"<该工具版本>","sections":["input_schema","output_schema"]},
    {"tool_key":"<另一个目录原样值>","tool_contract_revision":"<对应版本>","sections":["usage","input_schema"]}
  ]
}
```

每项status=ok或error；成功项保留身份、工具版本、output_schema_state、sections正文及section_fingerprints。客户端校验选中条目身份、版本、指纹和精确Schema后才执行。

output_schema_state=declared表示服务声明了输出Schema；客户端未取正文时自身状态仍为missing，不能当成没有Schema。absent表示服务明确未声明，output_schema分段正文为null；不反复请求，也不伪造输出约束。Python参考适配器执行前补齐所选工具的声明输出Schema，保证本地校验，不读取其它工具。

整批status=partial时逐项处理，未授权与不存在统一tool_not_available，避免泄露不可见目录。

## 版本和派发

- 旧contract_revision仍是旧接口的整个发布集合指纹，旧expected_revision语义不变。
- publication_revision是当前授权视图的一致目录快照，覆盖可见工具契约、摘要、效果及实例/授权范围。
- tool_contract_revision是单工具精确契约、效果与执行绑定身份的指纹。
- summary_revision只表示摘要，不能代替契约或发布版本。

SHA-256规范化版本为canonical-json-sha256/1：Python json.dumps(sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False)，UTF-8字节；数组保序。这不是声称兼容RFC8785。分段指纹针对分段正文，transport包装不参与；版本算法与扩展版本固定。

check入口请求publication_revision，返回changed及当前版本。不返回正文unchanged，不做搜索。目录/批量请求版本失效必须刷新，不混合快照。

实际tools/call继续使用目录中的name，版本绑定放请求_meta，不是arguments：

```json
{
  "name":"<目录name>",
  "arguments":{},
  "_meta":{
    "data-gateway/progressive-discovery":{
      "version":"1",
      "access_view_id":"<握手值>",
      "expected_publication_revision":"<握手版本>",
      "expected_tool_contract_revision":"<目录工具版本>"
    }
  }
}
```

网关在授权和实际派发边界核对并绑定同一runtime，异步源访问不持有全局发布锁。失效返回CallToolResult.isError=true，structuredContent.status=error、executed=false、error.code；不调用提供方。旧客户端无此_meta仍走旧路径，不能把旧路径称为具有原子版本保证。

## 机器错误

资源成功或失败均返回protocol_version、status、publication_revision、access_view_id、source_accessed=false。整批错误形如：

```json
{"protocol_version":"1","status":"error","publication_revision":"<当前版本>","access_view_id":"<当前视图>","source_accessed":false,"error":{"code":"publication_changed","message":"Refresh the current authorized catalog","retryable":false,"executed":false}}
```

批量部分失败为status=partial，items中的失败项带status=error及同结构error。主要code：invalid_request、capacity_exceeded、invalid_cursor、publication_changed、tool_not_available、tool_contract_changed、authorization_view_changed、invalid_version_binding、unknown_operation。retryable=false表示不要原样自动重放，按code先更新目录、缩减批量或修正请求；不是永久不可恢复。

## Python SDK 隐式全量读取

当前Python MCP SDK的ClientSession.call_tool()在缺少工具输出缓存时会自动list_tools()，即使发现阶段已走轻量目录。因此**不要用它实现新路径的首次执行**。

参考代码：[progressive_mcp_client.py](../../scripts/progressive_mcp_client.py)。它使用公开session.send_request(ClientRequest(CallToolRequest(...)), CallToolResult)，自行校验已经按需取得的精确input/output Schema及分段指纹，不修改SDK私有缓存，不关闭契约校验。不支持扩展时由上层明确选择标准适配器。

参考用法：任务选中服务后，initialize → ProgressiveClient(session, initialized) → catalog按需展开 → load所选分段或call时补齐缺失精确Schema → call。load同版本已缓存分段不会发请求。Capstone可以移植该逻辑，不必安装网关作为客户端依赖；样例现已自包含协议编码/指纹逻辑，不导入data_gateway服务端包；使用公开mcp、pydantic、jsonschema、referencing依赖。独立导入与服务端编码一致性有回归检查。

### 参考客户端按角色发现

`find_tools` 至少需要一个筛选条件。它在同一授权视图和发布版本中读取全部匹配页，最多请求 128 页。遇到重复工具、分页不完整、版本切换或筛选条件不符时丢弃本次结果。握手未声明所需筛选字段时返回 `catalog_filter_unsupported`，不会自动请求整份目录。

```python
entries = await client.find_tools(discovery_role="source-description/1")
path = await client.read_path(
    selected_provider_id,
    ["table-search/1", "table-description/1", "query-preflight/1", "query-execution/1"],
)
```

`selected_provider_id` 由调用方按任务和已确认的目标选择，不能直接取匹配列表首项。`read_path` 返回来源说明入口和其后按顺序指定的业务工具。它逐级检查同一提供方的配套工具、只读注解和角色唯一性，按批量上限约束路径长度，批量获取所选工具的精确输入和已声明的输出契约。路径不唯一、关联字段截断或契约缺失时停止。两个方法只读取网关元数据。后续业务调用仍需核对来源、环境、服务身份和输入参数。

### 查询字段失效后的表结构复核

当原生预检或查询拒绝了请求，且 `error.scope.executed=false` 时，原生 `next_action.tool` 可能与网关发布名不同。网关保留原始错误，在 MCP 结果的 `_meta["data-gateway/recovery-tool"]` 中可选返回 `name` 和 `operation_role`。该提示仅适用于 `table-description/1`，不会自动发起查询或重试。

网关要求目标与原请求属于同一提供方、连接和环境。目标须在当前授权范围内唯一发布，声明只读、无破坏性且不访问开放世界。建议的表名必须精确匹配原请求的主表或关联表，且目标契约须接受原请求携带的身份和版本约束。建议使用完整表名。目标下线、匹配不唯一、授权变化或参数不兼容时不返回提示。上游自填的同名元数据不会直接传给客户端。

调用方应在已核对的路径中匹配提示的角色与发布名，核对出错字段及所属表，从原请求取回表名和约束，使用原授权视图与契约版本读取表说明。缺少提示或角色不符时重新发现。禁止把原生工具名直接当作发布名，禁止将错误中的参数整包合入请求。重新确认字段含义后再预检。若来源版本变化，应放弃本轮证据。

## 故障与验收边界

目录、契约、版本检查只用本地已发布元数据；source_reachability初始unknown。源可达性、契约发布和业务目录缓存新鲜度互不替代。连接/发送/接收故障继续返回既有诊断，保留request_id，不使元数据失效，不自动切到测试源。

本机验收必须包括发现→取得所选契约→首次业务调用的真实HTTP SDK链路，统计实际方法，tools/list=0；测试缓存复用、多工具单批量、部分失败、旧发布/错误授权视图executed=false、总线连接超时期间及之后元数据可读。协议层故障/缺失Schema测试与真实源故障证据分别记录。Capstone适配器接入和模型对照实验由双方后续联合验收，不把网关参考客户端通过当成Capstone已部署。
