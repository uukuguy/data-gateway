# 渐进式契约发现：网关侧评审

后续实现见[渐进发现v1实际协议](Capstone渐进契约发现协议-v1.md)。下文保留评审时建议；最终采用标准resources/read资源入口，未采用自定义请求方法。

2026-11-07。对应 Capstone 的 `2026-11-07-gateway-progressive-disclosure-proposal.md`。以下为网关侧建议协议及实现边界，尚未实现、部署或完成双方协议确认；当前本机仍为 `20261107-offline-client-final`。

## 评审结论

接受轻量目录协商、选中工具批量契约、发布一致性、执行前版本校验这一批目标。当前能力摘要和单工具分段可以复用，但无法消除标准 tools/list 的全量 Schema 传输。保持标准 MCP 路径，新客户端显式选择版本化扩展；不修改标准工具 Schema，不把摘要当作执行契约。

核对代码：server.py 的 initialize experimental 目前只有 data-gateway/identity；RegisteredToolManager.list_tools 发布完整输入输出 Schema；describe_gateway_contract 支持单工具四种 section；RegisteredToolManager.call_tool 尚无契约版本前置校验。此前离线验收覆盖元数据通路不受源连接超时影响，未覆盖新的扩展协议。

需要修正一个版本语义：现有 contract_revision 是 RegisteredContracts 对整个可见发布集合计算的指纹，并非独立工具版本。旧字段继续保留原语义；扩展显式引入 publication_revision 和 tool_contract_revision，不能悄悄改变旧字段含义。

## 建议首批协议

扩展名称建议 `data-gateway/progressive-discovery`，版本 `1`。握手声明身份、当前授权视图的 publication_revision、三类入口及其精确输入 Schema、各入口容量上限和指纹规则。客户端无需先调用 tools/list 获取这些入口。服务声明支持不等于客户端已经选择；业务工具仍经现有 tools/call 调用。

入口暂定为 MCP 自定义请求方法，避免为发现扩展新增模型菜单工具：

| 方法 | 用途 | 建议首批上限 |
|---|---|---|
| data-gateway/catalog | 按工具集/工具取得轻量目录，支持指定工具集 | 每页20项，最多50项，JSON正文128KiB |
| data-gateway/contracts | 按目录返回的稳定身份，取得所选工具的一个或多个分段 | 最多8工具，每项最多4分段，JSON正文512KiB |
| data-gateway/check-publication | 已知发布版本的条件核对 | 只返回身份、当前版本及changed/unchanged |

上述方法名与数值是建议，不是当前可调用接口。上线前必须由测试确认边界和错误格式，再向 Capstone 提供真实握手样例。首批可以不做搜索、契约正文 unchanged 和旧快照保留；目录分页、版本绑定及明确容量边界必须具备。

目录不包含完整 Schema、全量枚举和长篇示例。复用提供方声明的 capability，加稳定身份、效果声明和分段指纹。平台工具也需要摘要，不能只覆盖业务提供方。效果未知明确为 unknown，不把只读注解当成授权；执行仍做授权与精确参数校验。缺失 outputSchema 保持缺失，不伪造输出契约。

批量请求绑定 publication_revision，每项标明工具身份、tool_contract_revision 和 sections。每项返回身份、版本、分段指纹和状态；缺失、无权访问、版本不符分别表达，且不可泄露当前授权视图外的工具。精确 Schema 不截断，超过预算明确拒绝。不得把单项失败包装成整批契约成功。

## 一致性和派发

publication_revision 代表当前凭据可见的一致发布快照，不能对未授权工具生成可观察的差异；权限变化同样需要重新绑定。工具身份应使用目录返回的身份组合或不透明键，不能假定跨 provider 的 tool_id 唯一。

分页 cursor 绑定发布版本、授权视图和过滤条件。首批只支持当前快照，发布变化返回 publication_changed，客户端重新取得目录；不无声拼接新旧页。构建目录和批量响应时必须使用同一个不可变快照。

建议在 tools/call 请求的 _meta 中携带扩展版本、expected_publication_revision、expected_tool_contract_revision。这些不是业务 arguments，不能混入提供方输入 Schema。明确选择扩展的调用需要在实际授权、绑定及派发边界核对；版本失效返回 executed=false，不能先调用后检查。检查通过后使用已经绑定的同一工具实例，异步等待源响应期间不持有全局发布锁。

指纹建议使用 SHA-256 和版本化规范化规则：对象键排序、UTF-8、无多余空白、拒绝非有限数字、数组顺序保留；单工具指纹覆盖精确 Schema、用途/组合契约、效果及绑定身份，摘要另外计算。具体字段集合须随协议文档固定，不能照搬当前全局 revision 的序列化方式却称为新协议。

## 客户端使用和故障

摘要足够就直接取 input_schema；不要求固定执行 usage→input_schema。解析结果需要时再取 output_schema，一次批量读取当前实际需要的分段。正文缓存以实例、授权视图、工具身份和分段指纹隔离，不能只按可调用名称缓存。

新入口完全读取本地发布元数据，不探测总线、不刷新业务目录。源端可达性初始 unknown，与契约已发布、业务缓存新鲜度分别表达。沿用已有 connect/send/receive 诊断和持久尝试记录；源失败不改变元数据版本，也不自动回退到测试源。

## 实施和验收顺序

1. 固定扩展协议和版本语义，添加离线协议测试；先验证当前 MCP SDK 对自定义请求与请求 _meta 的保留和派发能力。
2. 实现不可变授权快照、握手声明、轻量分页目录和有界批量分段，复用现有 capability/contract_section。
3. 实现 _meta 版本绑定，在最终派发前拒绝旧版本；保留标准路径和旧字段。
4. 更新本机联调，提供实际入口 Schema、握手与批量样例及错误响应，再由 Capstone 接入。
5. 用真实 MCP 客户端验证零 tools/list 的新路径、分页途中发布变化、授权变化、旧版本 executed=false、同版本缓存以及总线故障期间元数据响应。send/receive 先用受控传输故障验证，并与真实网络故障证据区分。

分别记录调用数、JSON正文、可测的实际传输字节和时延。网关无法单独证明模型输入 token 或模型进入任务的速度；这部分由 Capstone 联合测量。不会用本轮几十毫秒调用或单次样例承诺整体性能提升。
