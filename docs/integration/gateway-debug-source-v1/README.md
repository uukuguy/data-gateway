# data-gateway 调试源码读取 v1

当运行安装包可声明 `source_sha256` 且调用凭据具有源码读取授权时，MCP `initialize` 在 `capabilities.experimental["data-gateway/debug-source"]` 声明 `gateway-debug-source/1`。通过同一认证连接使用 `resources/read`。能力声明给出契约地址 `gateway://debug-source/v1/contract`，其文本内容为 [正式 JSON Schema](../../../src/data_gateway/debug-source-contract.json)。

## 读取和校验

1. 从当前握手读取完整的 64 位小写十六进制摘要。请求 `gateway://debug-source/v1/{source_sha256}/manifest`。清单给出 `archive_format`、`archive_bytes`、`archive_sha256`、`chunk_bytes`、`chunk_count`。单包上限 32 MiB，单块最多 128 KiB 解码字节。
2. 依次请求 `gateway://debug-source/v1/{source_sha256}/{index}`，索引为从 0 开始的十进制整数。校验每块的 `source_sha256`、`archive_sha256`、`index`、`offset`，严格解码标准 Base64。除末块外，块长度等于 `chunk_bytes`。最后索引为 `chunk_count - 1`，且仅末块的 `eof` 为真。中断可重取同一块。
3. 按索引拼接后，校验整包字节数与 SHA-256。ZIP 使用无压缩存储，内部 `release.json` 的 `source_sha256` 与握手一致，`files_sha256` 映射路径到逐文件 SHA-256。入库前拒绝绝对路径、路径穿越、符号链接、重名及清单外条目，逐文件验证并原子发布。ZIP 条目只有清单列出的文件和清单自身。
4. 当前网关提供一个部署包。若读取 A 时连接换到 B，读取 A 返回 `version_missing`。接收端保留未入库状态，重新握手后选择版本。已验证的 A 可以保留供回滚和历史调查复用。

本地安装包的 `source_sha256` 由构建流程按 `src`、`providers` 的顺序处理，每组内按路径排序，向 SHA-256 顺次写入相对路径 UTF-8、NUL 和原始文件字节。离线容器对构建快照中排序后的路径逐项写入相对路径 UTF-8、NUL、原始文件字节、NUL。两者均以真实握手为准。此摘要标识完整构建来源，ZIP 只携带获准共享的网关和 provider 源码子集，接收端以归档摘要及逐文件摘要验证传输。源码子集从发布清单中的 `src/data_gateway/` 和 `providers/*/src/` 挑选代码和界面文件。现场配置、凭据、日志、数据库和业务记录均排除在外。

## 授权和异常

在服务端访问授权文件中，为 Capstone 后端的**同一连接凭据**显式设置 `debug_source_read: true`。示例条目为 `{"providers":["grid-default"],"debug_source_read":true}`。原有调查主体字段及 provider 权限沿用已配置值。普通实例令牌、管理令牌和仅有调查权限的凭据均不自动获得源码权限。

| 返回 | 含义 |
| --- | --- |
| HTTP 401 | MCP 凭据未通过认证 |
| `access_denied` | 调用者已进入 MCP，但缺少源码读取授权 |
| `version_missing` | 请求摘要与当前部署不符 |
| `temporarily_unavailable` | 当前部署声明该摘要，但源码包缺失、无法读取或校验失败 |
| `invalid_request` | 摘要、块索引格式或索引范围无效 |

后四类为正常 MCP 资源外层中的 JSON 文本，使用 `status: "error"` 和 `error.code`；无法匹配资源模板的 URI 仍由 MCP 返回协议错误。源码授权逐请求检查，撤权后后续块读取也会被拒绝。此能力与调查绑定 v1 的授权互相独立。

离线 Compose 可在受保护配置目录中放置 `access.json`，并在现场 `.env` 设置 `DATA_GATEWAY_ACCESS_FILE=/etc/data-gateway/access.json`。仅向运行网关的 UID 10001 和现场运维授予文件读取权限。源码 ZIP 随网关程序或镜像自动部署。Capstone 只需通过既有 MCP 连接刷新并按需缓存。

[A/B 合成样例](fixtures/exchanges.json)提供同一实例和端点下的握手、清单、块数据及错误回执。两个 ZIP 都可独立验证。按 A → B → A 使用，B 初次补齐，回滚时复用 A。

[真实 A/B 清单和结果](real-ab-manifests.json)来自本机安装发布与 arm64 离线镜像。测试客户端在同一 HTTP 端点与实例 ID 下持续运行，工具目录修订和软件版本一致。客户端验证整包和逐文件校验，升级后重读 A 得到 `version_missing`，B 下载成功，回滚后直接命中客户端已验证的 A。Capstone 容器内已验证授权握手及清单读取，Capstone 自动缓存与浏览器会话仍需联验。

回滚至早于源码读取 v1 的网关时，请一并恢复该版本的授权文件。旧版授权解析器不识别 `debug_source_read`；两个均支持 v1 的发布之间可复用同一份授权配置。
