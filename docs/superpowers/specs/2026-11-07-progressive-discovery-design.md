# 渐进发现 v1 设计

依据双方已同意的评审及 Capstone 五项补充推进，无需重复审批。旧标准接口保留。

握手 experimental[data-gateway/progressive-discovery] 声明 version=1、实例、授权视图身份、publication_revision、三个入口输入Schema/容量，不载业务清单。入口使用标准 resources/read，URI gateway://discovery/v1/{catalog,contracts,check}/<base64url UTF8 JSON>。避免 SDK 严格方法联合类型拒绝自定义请求，不增加业务模型工具菜单。输入JSON最多16KiB。

不可变的每请求发布投影只含当前授权已发布工具和平台工具。publication_revision覆盖可见目录条目、工具版本、授权视图与实例；工具版本覆盖精确契约、效果、绑定身份；summary_revision仅摘要。SHA256采用sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False UTF8；数组保序。fingerprint_version=canonical-json-sha256/1。不包含业务在线状态。授权视图哈希当前provider及独立服务许可，不含令牌；实例纳入缓存键。

catalog默认toolsets视图，每页20最多50，128KiB正文；可切tools并按toolset_id过滤。cursor编码offset、revision、view和filter，发布变化返回publication_changed。缺省版本首次可读，后页必须绑定。只支持当前快照，无搜索/旧快照。

contracts最多8项，各1..4唯一sections（usage/input_schema/output_schema/complete），512KiB完整JSON正文。每项tool_key、tool_contract_revision；请求整体publication_revision。每项返回ok或error及机器reason；超限整批error，不截Schema。output_schema_state声明declared/absent，未获取状态由客户端缓存missing表达，不能把missing当absent。

统一响应status=ok/partial/error，protocol_version=1，publication_revision/access_view_id；错误含code,message,retryable,executed=false。批量成功项明确section_fingerprints；不存在或未授权统一tool_not_available。

派发tools/call _meta[data-gateway/progressive-discovery]={version:'1',access_view_id,expected_publication_revision,expected_tool_contract_revision}。选新路径必须带全字段；旧调用无meta兼容。派发前同步获得快照、授权检查并绑定同一runtime实例；无await间隙，不在源等待期间持锁。失效CallToolResult isError=true,structuredContent含executed=false；不执行提供方。平台调用也校验版本。

Python适配样例用公开send_request发送CallToolRequest并手动按选中精确input/output Schema校验，不碰SDK私有缓存；避免call_tool成功后隐式list_tools。未取声明的outputSchema时先补所选输出契约，不加载其它工具。resources/read不会隐式tools/list。完整真实链路统计initialize/resources/read/tools/call，零tools/list；选一个零源业务工具执行、测试选中输出缺失、旧版本拒绝、源连接失效期间元数据可用。

指南取消固定discover和usage前置，任务选中服务才初始化；摘要/缓存足够时直取缺失精确分段。验收记录仅正文JSON字节，非网络流量或模型token。只部署本机，63/66待内网恢复。
