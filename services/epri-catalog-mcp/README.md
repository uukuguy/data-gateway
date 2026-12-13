# 电科院目录 MCP

独立目录服务，直接按需只读查询达梦；不依赖数据网关或另一个 MCP，不导出全量设备目录。

同一网关接入多个同类服务时，在各自的 JSON 配置中设置唯一的 `provider_id`（默认 `epri-catalog`，1 至 64 个英文字母、数字、下划线或连字符）。注册时填写相同的提供方标识，预览确认工具分组后再上线。每个实例还需独立的 `instance_id`，共享同一数据源的实例保留相同的 `source_id`。已注册服务应保持标识稳定。

`data_environment` 由本服务配置，可选 `live_production`、`historical_copy`、`historical`、`synthetic`、`recorded_sample` 或 `unknown`。缺省为 `unknown`。请按实际数据来源设置，不根据驱动、地址、实例名或来源 ID 推断。先读取 `describe_service`，核对后续结果的 `provenance.data_environment`、`source_instance` 和 `service_instance`。来源声明不证明时效或覆盖，切换环境后须重新验证。

有明确环境要求时，在每次业务调用的顶层传 `expected_data_environment`，包括预检、执行及续页。先检查当前工具的输入契约，缺少该字段时不要假设服务支持执行前校验。两个独立 MCP 在访问数据源前按本服务配置精确匹配。未声明返回 `data_environment_unknown`，不匹配返回 `data_environment_mismatch`，两者均不返回业务数据。此时重新发现可用来源，不得去掉约束重试。默认配置允许省略约束或传 `null`。`describe_service` 无需参数。该校验只核对配置声明，不证明数据时效和实际覆盖。

需要防止直调漏传约束时，可在各服务的 JSON 配置中独立设置 `require_read_constraints` 为布尔值 `true`，默认为 `false`。启用前须明确配置 `instance_id`、`source_id` 和已知的 `data_environment`。先确认客户端对所有业务调用均传递约束，再按实例启用。该策略独立于查询预检引用及版本检查。切换策略后须重启对应服务，并在工作台预览和应用工具契约刷新。客户端重新发现当前授权目录并核对来源。

服务说明中的 `data.require_read_constraints` 为真时，除无参 `describe_service` 外，所有工具均要求传入下述三项约束。MCP 输入契约将三项列为必填，环境须为已知枚举值，两个指纹均须为 64 位小写十六进制字符串。缺参、空值或格式错误会被客户端或网关提前拒绝。若跳过协议校验直接调用服务方法，缺参或空值会在访问数据源前返回 `read_constraints_required`，`error.scope.missing` 只列缺失参数名。应按原任务核对目标，不能直接接受意外变化的新身份。这些声明不授予访问权限。

智能体先读取当前服务的 `describe_service`。已声明环境时，`data.read_constraints` 给出下次业务请求可复用的三个顶层参数。先将其与任务要求、来源证据和已有接入基准核对，确认字段恰为下述三项，再逐项复制到本服务的请求中。不要把整个对象嵌入请求，也不要覆盖原有约束。环境未知时该值为 `null`。缺少约束或发现冲突时，依赖身份校验的自动流程应停止。切换服务时重新获取并核对。

若需固定来源，在每次业务请求顶层同时传入 `expected_source_sha256`、`expected_service_sha256` 和环境要求。使用已核对的对应提供方回执中的 `source_sha256` 与 `service_sha256`。两者分别对 `source_instance` 和 `service_instance` 按 Python 的 `hashlib.sha256(json.dumps(value, ensure_ascii=True).encode("utf-8")).hexdigest()` 计算，字符串引号参与计算。跨服务时分别核对服务身份，即便来源相同也不要沿用另一个服务的指纹。

服务在访问数据源前核对传入的各项约束。收到 `source_instance_mismatch` 或 `service_instance_mismatch` 时停止并核对原基准，勿去掉约束重试。默认模式下未传的字段不参与核对。身份取自服务配置，若更换了实际数据库却复用相同标识，身份检查无法识别。仍须核对数据版本和覆盖范围。

## 对象引用与身份核对

将 `find_business_objects` 返回的完整 `object_ref` 原样传给详情、反向关联及量测定义工具。`object_id` 是字符串，文本保留大小写和前导零，整数按十进制无损表示。不要把引用转成浮点数或根据显示名称重建。原始键保留在 `source_evidence` 中。

如果源 ID 为空、全空白、超过 256 个字符或不是字符串或整数，返回 `object_identity_invalid`。若数据库的数值转换或排序规则命中与请求不完全相同的标识，返回 `object_identity_mismatch`，不返回该页候选。详情中的关联遇到此类问题时保留已核对的源对象，仅报告 `relation_identity_invalid` 或 `relation_identity_mismatch` 缺口。量测发现遇到重复对象 ID 时返回 `object_identity_ambiguous`，需要先核实来源标识的唯一性。

## 发现对象和关系的结构缺口

`discover_business_objects` 只读取授权元数据。`queryable` 表示对象身份字段 `identity_fields` 可读。每条 `direct_relations` 的 `source_field` 和 `target_field` 分别声明源表引用字段和目标对象查找字段，后者与按对象标识查询使用同一列。字段级 `gateway_relations` 也返回相同的目标字段。这些映射来自已注册业务规则，数据库是否声明了相同的外键需另行核对。每条关系独立给出 `source_field_present`、`unavailable_target_types` 及 `schema_status`。

| 状态 | 含义 |
| --- | --- |
| `source_unavailable` | 源对象不可查，查看对象的 `reason`。未能检查字段时 `source_field_present` 为 null。 |
| `relation_field_missing` | 身份可查，当前结构缺少该关联字段。 |
| `targets_unavailable` | 所有候选目标类型均不可查。 |
| `targets_incomplete` | 只有部分目标类型可查，无法排除其他目标。 |
| `schema_ready` | 关联字段和所有候选目标的身份结构可用。 |

关系声明保留原有类型和字段标识。结构发现始终返回 `relationship_verified=false`。核对具体关系需按授权查回对象和目标证据。

## 安装与启动

```sh
make help
make install-dameng
make run CONFIG=/etc/epri/catalog.json HOST=0.0.0.0
```

复制 `config.example.json` 为部署配置。数据库凭据文件包含 `server`、`port`、`user`、`password`；令牌文件只包含至少24字符的随机令牌。两个文件仅允许服务用户读取，不纳入代码或镜像。使用独立、获授权的只读数据库账号；接口只生成 SELECT 不意味着已有账号本身只有 SELECT 权限。

`source_id` 是数据来源环境，`instance_id` 是服务实例身份，分别设置。`allowed_tables` 是明确模式名加表名/通配符；无白名单不能启动。目录对表结构的可见性不授予另一个查询服务访问权限。`allowed_hosts` 列出实际 HTTP Host，认证不能代替 Host 校验。

## SQLite 来源版本

先从 `describe_service` 的 `data.source_revision_mode` 判断是否支持跨调用版本核验。`sqlite-v1` 表示文件版本摘要，`unavailable` 表示无法核验。若任务要求版本一致且声明缺失或无法核验，在读取记录前停止。

达梦的 `discover_business_objects` 每次重新加载授权表清单和已映射表的列结构，避免在元数据缓存有效期内沿用旧映射。此操作不读取业务记录。两次发现结果一致也不能证明中间没有变更，或两个服务共享事务快照。

同一来源的连续读取可在首次成功后，把 `data.source_revision` 作为后续请求的顶层 `expected_source_revision`。仅在工具契约声明时传入。版本变化返回 `source_revision_mismatch`，应放弃本轮结果并从首次读取重新开始。达梦暂不提供可比的数据版本，带约束时返回 `source_revision_unavailable`，不得自动去掉约束重试。文件版本不能保证事务快照，也不能替代身份校验或查询预检。

读取 SQLite 的目录工具在成功响应的 `data.source_revision` 中给出 `sqlite-v1:` 前缀的摘要。服务说明、静态区域发现和解析不提供此字段。读取期间发现文件属性变化时会丢弃结果，返回 `source_changed` 或区域专用的 `region_source_changed`。

仅对同机、同一来源标识和同一组实际 SQLite 文件，可与独立结构化查询服务的相同字段比较。摘要考虑元数据文件、数据文件及非空 WAL 的文件标识、大小与修改时间。变化时重新取整组证据。检查点可能导致重新取数，文件属性相同的内容变化也可能无法识别。该标记不能证明事务一致性，也不替代区域分页的 `expected_scope_ref`。达梦不提供此文件版本。

## 能力与边界

11个工具：服务说明、对象类型发现、对象搜索/详情/反向关系、区域发现/解析/成员、对象指标、表目录搜索/描述。通过 `tools/list` 获取实时输入和输出 Schema；`data-gateway://toolsets` 提供5类工具划分。

对象发现、表搜索与字段关系共用实例的 `catalog_schema`。切换环境后，先重新发现对象类型，再用返回的完整表名核对表结构。只有授权目录中唯一匹配的物理表才会附带注册对象标签，其他模式的同名表不继承这些标签。注册关系仅声明映射规则，需另查 `direct_relations[].schema_status` 和实际关联结果。

目录搜索先看 `metadata_search_complete`，详情先看 `metadata_complete`。当值为 false 时，`metadata_gaps` 按元数据表列出原因，包括无稳定分页顺序、达到扫描上限、不可读或无可见列。此时即使 `next_offset` 为空，也只能说明已返回所有已发现的匹配项。可用已知的完整表名调用 `describe_data_table` 缩小范围。根据 `total_is_exact` 和 `matched_column_count_is_exact` 判断计数是否精确。表或字段的 `definitions_complete=false` 时，单条有效声明不足以确定唯一含义。

结果信封为 `status/data/error/provenance`。`status=error` 时读取 `error.reason/message/scope`，不能把错误当空目录。`provenance.read_at` 是读取时间，不是源修改时间或事务快照时间。

对象详情只读取身份、名称和明确目录关系字段。关键词搜索只查公开投影字段。指标保留源 ID、定义、单位和废弃标志，不提供事实量测、不推断缩放或可加性。对象/指标存在不代表总线在指定窗口有数。

`list_object_metrics` 要求定义表具备 `OBJ_ID`、`MEAS_ID` 和当前映射所需的筛选字段。缺列时返回 `metric_schema_not_supported`，编码为空或无法复用时返回 `metric_identity_invalid`。数据库比较命中但返回编码与筛选条件不一致时返回 `metric_identity_mismatch`。这些情况均不返回部分结果，请核对当前授权目录、对象映射和原始编码后重新查询。缺少 `MEAS_TYPE`、单位字典结构不完整或字典编码无法唯一核实时，保留定义，返回 `unit=null` 和 `unit_not_confirmed`，不可据此换算。

区域引用绑定服务实例与数据环境。升级或切换环境后须从第一页重新获取引用。列表按 `next_offset` 分页，检查 `stable_ordering`。区域成员使用有界电网层级解析（最多50000个电网目录节点），不扫描百万设备表；分页使用 `expected_scope_ref` 检测成员改变。总调用预算60秒、单SQL20秒、返回最多2MB。元数据缓存默认300秒，仅结构元数据，不构建设备镜像；表搜索 `refresh=true` 可刷新结构。

## 测试与打包

```sh
make install                 # SQLite/合成测试无需达梦驱动
make test
make build
make image                  # 默认 linux/amd64，依赖下载需要网络
# 已缓存依赖时：make install UV_FLAGS=--offline
# 使用现有解释器：make test PYTHON=/absolute/path/to/python
```

`Dockerfile.offline` 用于已有纯 Python 基础镜像和 Linux amd64 依赖文件的离线构建；构建上下文包含 `site-packages/` 和本项目 `wheels/`。不从网关镜像继承应用层。首版来源和必要修改见 `COPYING-SOURCES.json`；后续驱动修复须同时核查查询项目中的独立副本。

每个达梦连接在查询前执行 `SET TRANSACTION READ ONLY`，设置失败即关闭连接并拒绝查询，退出时回滚。参见[达梦只读事务说明](https://eco.dameng.com/document/dm/zh-cn/pm/management-affairs.html)。这约束服务当前事务，不改变数据库账号本身的权限。

Makefile 默认只显示帮助，不启动服务、不连接内网。`run` 必须显式指定 CONFIG；`test` 使用临时 SQLite 和合成夹具，不读取部署凭据。可用 `make -C 项目目录 ...` 从其他目录调用。
