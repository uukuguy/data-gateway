# 本机渐进发现 v1 验收

2026-11-07。本机运行 `runtime/integration/releases/20261107-progressive-discovery-final`，源码SHA256 `56f154936a43672a33c18e73061c84e66762b6b3ee8c7eaa7d8ba4e9e237548c`。MCP仍为 http://127.0.0.1:18001/mcp，工作台18787，身份/凭据/provider策略保留；45公开工具（5平台、40bus），bus九组47登记，测试7关闭。未部署63/66；两处仍为此前能力发现版。

## 已实现

- initialize声明data-gateway/progressive-discovery v1、实例/授权视图/发布版本、三个精确输入契约及容量。采用标准resources/read资源入口，非自定义JSON-RPC方法，不新增模型菜单工具；真实SDK往返已验证。
- 轻量工具集/工具目录、按工具集过滤、快照绑定分页；只支持当前快照。Schema不进入目录。
- 最多8工具的精确批量分段，部分失败逐项表达，容量超限拒绝而不截Schema；明确declared/absent输出Schema。
- 独立publication_revision/tool_contract_revision/summary_revision；保留旧contract_revision语义。授权视图隔离和规范化分段指纹。
- tools/call请求_meta在实际派发前核对版本，失效executed=false。标准客户端无此_meta保留旧路径。
- Python公开send_request参考适配器，自行校验选中精确Schema，不操作SDK私有缓存。指南取消固定discover/usage前置顺序。

## 真实本机HTTP链路

脚本：runtime/validation/production-bus-exploration-20261107/validate_progressive_client.py，结果progressive-client.{json,log}。

完整验收包含initialize一次、resources/read十四次、tools/call六次，tools/list为零。十四次资源读取含完整分页遍历、对照/错误测试及故障期检查，不是声称普通任务需要这些调用。首次业务调用选中discover_production_measurements，读取所选输入/输出契约后成功执行；第二次调用只发tools/call，不重复契约请求。两工具usage+input_schema在一次批量取得。

握手新扩展序列化JSON正文2021字节。本次完整45工具目录就绪约625.2毫秒；该计时包含初始化与分页遍历，不是首次业务执行耗时、实际网络流量或模型速度，不做单次性能改善推断。对照方法数和正文大小比单次时延更可靠。

批量中的合法项成功，隐藏/不存在项tool_not_available，整体partial；旧发布版本与错误授权视图的调用均isError=true且executed=false。未绕过参数/输出Schema校验。

最后访问真实生产配置端点，发生connect超时、request_sent=false。等待期间目录与版本检查仍可用；失败后publication_revision不变。没有新鲜生产取数成功证据，fresh_production_fetch_verified=false。不访问研发测试源或替换生产源。

## 回归和边界

35项版本/授权/旧契约回归通过，11项真实SDK/传输回归通过，13项bus契约/指引回归通过；这些集合有交集，不相加充当独立用例数。新增渐进发现模块共9项测试，包含真实stdio首次执行零tools/list、无输出Schema不重复探测、隐藏工具变化隔离、快照不可变、分页绑定、容量及派发前拒绝。安装包检查、配置预检、重载通过，bus契约生成检查无漂移。

回归中发现并修复本地直接调用没有request_context时的兼容问题；最终上述回归均通过。send/receive真实故障未新增验收，沿用既有传输诊断单元测试。目录发布变化/游标一致性由协议测试验证，未为此改动用户本机开关。Capstone自身适配器接入、模型token及多轮对照仍需联合验收。

实际协议：[Capstone渐进契约发现协议-v1](../integration/Capstone渐进契约发现协议-v1.md)。握手样例：[本机实际声明](../integration/progressive-discovery-v1.handshake.example.json)。参考适配器：[progressive_mcp_client.py](../../scripts/progressive_mcp_client.py)。参考代码依赖仓库内编码辅助函数，供移植而非要求Capstone安装网关。
