# Capstone 网关工具命名兼容修补

网关将服务注册为普通提供方后，完整调用标识使用 provider 的名字空间，例如 `epri-catalog__find_business_objects`。这是合法的 MCP 工具名；客户端应按发现结果使用，不要求提供方改名或引入另一套名字空间。

实测 Capstone 旧接入层的 `_TOOL_NAME` 使用 `[a-z][a-z0-9_]{0,49}`，遇到连字符便拒绝整个工具目录。相邻工作区已将此校验改为 `[A-Za-z0-9_.-]{1,128}`，与 MCP 工具名规则相符；空名、超长、空白、斜线、控制字符和非 ASCII 名称仍拒绝。工具名保持原样，业务参数不做名字空间替换。

改动位置：

- `capstone/packages/capstone-agent/src/capstone_agent/data_gateway_mcp.py`
- `capstone/packages/capstone-agent/tests/test_data_gateway_mcp.py`

同一源码文件原本已有 publication 检查接受附加字段的未提交修补，本次保留。网关的 `check_gateway_contract` 含服务目录版本等附加信息，客户端不应因此拒绝已有的实例和契约时间字段。

验证：新增合法名字空间、点号、大小写和 128 字符名称的注册与原名调用测试，新增/保留非法名称拒绝；该接入测试文件共 72 项通过。在 Capstone 包依赖环境运行真实接入代码，通过单一主网关连接发现 73 工具，并完成目录、结构化查询各 1 行读取。

当前只完成源码修补与验证；未提交、未发布 Capstone 镜像，三套 dev 运行版本未改，也未修改全局网关注册。交接补丁位于数据网关私有证据目录 `runtime/validation/mcp-provider-registration-20261106/capstone-adapter-compatibility.patch`，包含上述已有 publication 兼容和本次工具名修补。Capstone 运行版本应纳入这两项改动后再刷新能力；不能把源码验证当成运行实例已更新。

用户先审核的主入口连接文件位于 `runtime/connections/provider-toolsets-20261106/`。每份是 Capstone 网关注册项，包含 `id`、`label`、`connection`；`connection` 只有名称、传输方式、URL 和网关读取认证。无需目录或查询专用连接。

协议依据：[MCP Tool Names](https://modelcontextprotocol.io/specification/2025-11-25/server/tools#tool-names)。
