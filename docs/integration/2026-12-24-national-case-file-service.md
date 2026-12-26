# 国调 CASE 管理与文件服务接入评估

2026-12-24 ｜ 网关侧设计，尚未联机验证或上线

优先申请 CASE 的搜索、详情、下载权限。通用文件服务按已授权目录独立接入。首个验证目标是取得同一地区、版本可匹配的一套历史模型和状态估计断面，并确定能否支持 AH5、AH16 的复核。若仅有一个自包含的 CASE，先核实其内部结构，不强制拆成两份文件。

## 依据与接口差异

- [CASE 管理接口手册](../大数据平台case管理接口手册.doc) 第 3 节描述 Java、代理和 C++ 接口。代理示例用方法名、三个井号和 JSON 拼接。
- [CASE 管理服务使用手册](../大数据平台CASE管理服务使用手册.docx) 给出代理服务名 dcloud.bigdata.pub.CaseService、域 sg、版本 1.0.0。内部直连示例用 dcloud.bigdata.pub.casemanage。代理示例的 methodName JSON 仅供参考，不能视为与前一手册同时有效的协议。
- 使用手册内嵌 com.epri.case:case-service-dubbo-interface:2.0.1，已用 javap 静态读取签名，未执行附件。JAR 的版本与服务版本需分别确认。附件 SHA-256 为 883fbe5e97a0ffb3e8bd51a80db030c3eb3a574f497f2d766077e1e1d5ba066d。
- [调控云文件服务接口文档](../南瑞信通国分调控云技术开发文档集/调控云文件服务接口文档_v1.0.docx) 与[服务总线开发手册](../服务总线开发手册-v3.3.pdf)描述 dcloud.common.File。历史注册记录不能证明当前账号权限。

|问题|证据及处理|
|---|---|
|搜索|CaseSearchParam 有 Long start/end 和 String app、word、type、tags、tai。手册要求 app、type，类型示例为模型、断面。网关额外限制毫秒时间窗。无分页字段，客户端分页只能切分已取得的结果。须确认筛选时间字段、区间端点、最大返回条数及截断行为。|
|详情|CaseDetail 有 id、name、fileName、type、description、app、username、tai、expiry、create、update、tags、password。仅输出授权字段，禁止记录或转发 password。接口包没有手册列出的 data、fileSize。适配层须允许缺失，搜索响应如带文件内容也不得送入模型上下文。|
|下载|download(String) 返回 RpcResult<byte[]>。手册签名写 fileName，参数表写 fileId，字节码仅证明参数为字符串。用服务方样例确认键、代理标量编码及字节序列化。不得失败后自动换键重试。|
|危险误标|手册第三项标题写查询实例，实际是 delete。只允许 search、detail、download。禁止 upload、delete、setTag 和任意方法透传。|
|版本与时间|create 是文件本身时间，update 是上传时间，均不能直接替代断面业务时刻。详情没有明确的模型版本关联键。保留原时间戳，另从文件头或配套清单核验业务时刻、时区、网架版本和覆盖范围。|

## 网关接入路径

1. 沿用国调现有 SDK 和 DCloudOutProxy。核对实际部署路径中的 [NationalBusReadBridge](../../providers/epri-national-dispatch-bus/java/NationalBusReadBridge.java) 与独立访问服务 [SourceInvoker](../../services/national-bus-access/java/service/src/com/sgai/busaccess/service/SourceInvoker.java)。前者目前只准入指定模型和量测操作，后者已有 sg 域代理调用。按实际链路增加固定操作、请求编码、响应校验及授权，不把新请求伪装成模型 SQL。无需客户端加载厂商 JAR。
2. 优先让服务方确认 search### 加 JSON 的报文。仅在确认后配置一种协议。分别校验代理成功标志、业务 code=200 和返回类型。先用已知 app、态、类型、极窄时间窗做一次搜索。禁止全库扫描和协议轮询。
3. CASE 下载按整文件响应设计。与服务方确认单文件上限、代理报文上限、SDK 内存和超时预算。若无可靠大小边界，先用已知小样本，不能把网关向客户端的分块误认为总线支持续传。通用文件服务另需 appId、授权根 folderId。其 listFile 支持目录分页，getFileInfo 可取大小等信息，downloadFile 支持偏移及长度。核实实际代理报文后使用。无映射证据时禁止把 CASE id 直接当通用文件 ID。
4. 两类文件操作共享独立的低并发保护，建议初始在途 1，跨会话按源和对象合并，计入每个实际出站操作，出现超时或繁忙暂停，无自动重试。遵守[回源协议](2026-12-23-gateway-source-access-v1.md)。下载落受控临时文件，核对大小和摘要后原子入库，限制解压总量、路径与文件类型。按实例、授权范围、源指纹、对象 ID、更新时间和内容摘要管理缓存。源文件保留期限与下载授权单独核实。不得把原始二进制、敏感字段或代理响应写入普通日志。
5. 将原始文件、解析结果、计算包分层保存。无映射时仍可提供授权的文件目录和取件服务。模型与断面匹配需核对业务时间、模型版本、设备原码、单位、端点方向和未映射率。禁止用最近上传文件替代指定历史时刻。保留原始测量、状态估计和网关推导值的独立身份。

## 客户端能力与发布条件

以下新工具名为建议。现有算例接口保持兼容。

|阶段|客户端能力|交付条件|
|---|---|---|
|目录|search_national_case_files 按应用、模型或断面、时窗检索；get_national_case_file 获取详情、来源与可用性|CASE 查询权限。地区、版本和时刻过滤仅在字段可核实时开放|
|文件|stage_national_case_file 受控缓存，read_national_case_file 按授权引用分块下载。另给通用目录配置只读浏览工具|下载权限、字节编码和限额通过验证。文件下载不等于已有可计算模型|
|结构化数据|查询母线、线路、主变、开关、机组、负荷、换流站及对应状态；比较版本和断面差异|仅开放样本实际包含且已验证的字段。缺项逐类报告。原文件格式尚未知|
|算例|复用 list_national_grid_cases、get_national_grid_case、read_national_grid_case，提供历史时刻、质量、模型映射、参考潮流及计算包|通过解析、映射、收敛、偏差和适用范围校核。pandapower 优先，PyPSA 按可验证字段扩展。优化调度另需成本、可调范围等|
|对比分析|Capstone 用同一网架比较五时刻潮流、网损、电压和拓扑变化，定位模型与量测偏差|记录各时刻实际版本及拓扑变化。热限未核实不判过载，安全校核另需事故集和控制边界|

## 首次联调验收

请总线侧提供注册名和只读授权、可用 app 与 tai、一个已知小 CASE 的请求响应样例，以及配套模型和断面的格式说明。若另走文件目录，需补 appId、目录 ID 和跨服务映射。先验证单个文件取回、缓存复读零回源和内容解析，再决定是否申请批量历史归档。

优先核对 2026-12-18 12:38 北京时间安徽范围。若无精确匹配，列出实际可用时刻，不替换原参考值。重点检查古泉换流注入、历史开关初态、分母、三绕组变比、无功补偿及热限。用 AH5 同端同刻 P/Q 与电压交叉核对，区分状态估计与原始量测。首个样本通过后扩至 06:03、08:28、14:14、18:47。仅凭文件来源不自动提升质量等级。

## 三区试用实测结果（替代文首未联机状态）

2026-12-24 在现用 national-bus-sdk-bridge 容器中，使用相同的 JDK 8、SDK 和出口代理配置启动临时只读进程，未重启常驻服务。调用方域 bj-cepri，目标域 sg。两项均在代理鉴权阶段返回 is_success=false、4005:No Auth，无业务正文。

|服务|单次请求|结果|
|---|---|---|
|dcloud.bigdata.pub.CaseService|search，状态估计、断面，北京时间 2026-12-18 12:38 这一分钟|4005:No Auth|
|dcloud.common.File|listFileByPath，开发手册示例目录 /test|4005:No Auth|

已停止探测。结果仅说明当前代理身份对以上目标未获准入，不能判断文件是否存在、请求体协议是否正确或平台是否有数据。请总线管理员核对现有调用方到目标域的服务授权和准确注册名，CASE 需 search、detail、download，通用文件需目录、详情和下载。授权后用已知样例复验。未发起量测、下载或写操作。

## 补测使用手册内嵌接口包及具名订阅

已提取 case-service-dubbo-interface-2.0.1.jar。使用三区现有 SDK、临时 Java 8 进程加载该包，按使用手册尝试具名订阅。SDK 初始化返回 200。dcloud.bigdata.pub.casemanage、dcloud.bigdata.pub.CaseService、dcloud.common.File 在当前 SDK 所连注册中心均返回 NoNodeException，对应 /dubbo/<服务名>/providers 节点不存在。未进入 CASE 业务检索，未下载文件。与出口代理的 4005 是不同阶段的结果，不能外推到 Capstone 的其他实例。未改常驻 SDK 或 Capstone。待对照 Capstone 的成功调用实例、目标服务、域、方法和脱敏返回码。
