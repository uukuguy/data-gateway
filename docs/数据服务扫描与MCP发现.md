# 数据服务扫描与MCP发现

当前首要验收：实际提供者有哪些查询，MCP是否完整声明并提供调用契约，应用能否据此构造请求。业务样本覆盖、元数据核准和方法发现分开评价。

## 独立配置扫描

从仓库根目录运行，不需要工作台或模型：

```sh
make scan-data-services
make scan-data-services-stdio
make check-data-services
make scan-data-services SCAN_CONFIG=path/to/scan.json
```

默认入口检查正在运行的HTTP MCP；stdio入口启动独立网关，不能代替对正在运行实例的检查。底层脚本仍可直接使用：`uv run --locked python scripts/scan_data_services.py --config config/scans/epri-http.json`。

**默认扫描会自动同步发现状态，然后验证。** 网关配置`measurement.discovery_manifest`指定服务发现目录；未扫描且目录不存在时，MCP返回0服务/0方法和unavailable。扫描直接读取提供者当前登记，原子更新目录，再通过MCP刷新已配置元数据快照并核对结果。运行中的网关在下次发现/原生调用时读取新目录，无需重启。研发配置使用`../.cache/epri-service-discovery.json`，它是可重建的运行目录，不是手工维护的业务映射。

首次部署新实现需更新网关进程一次；此后服务清单和已接入元数据变化由扫描同步。扫描须在网关主机或共享发现目录的环境执行；不是向任意远程主机分发代码/文件的部署工具。未配置discovery_manifest时仍使用实时源发现，不存在从0登记的阶段。

`make check-data-services`（脚本`--check-only`）只检查，不写目录、不刷新快照。缺失/空观察和源连接失败不覆盖上次有效服务目录；失败仍显式报告。未知方法/DTO会出现在目录中但标记不可调用，须补适配后重扫，不能通过猜测生成实现。扫描不改源数据、不补业务单位、不重启网关。

成功退出证明扫描时已同步且已检查范围一致，不保证完整平台主数据、所有方法的业务数据或所有时段覆盖。

扫描配置路径相对于仓库；配置内部路径相对于配置文件目录。

- gateway_config：网关部署配置，提供独立扫描源端地址与协议；同时供stdio启动被验网关。
- mcp_url：null时启动独立stdio MCP；指定URL时验证该实际运行的HTTP实例，能发现旧进程未加载新能力的问题。
- output_dir：当前事实与差异报告目录。
- probes：可选准确源键样本，含唯一id、service、method和request。空列表只检查方法与契约，不声称样本可得。
- schema_version：当前1；未知字段和重复样本ID拒绝。

输出facts.json、report.md、mcp-trace.jsonl。有效配置进入扫描后，每次运行替换当前事实和轨迹，包括失败，避免旧成功冒充本次结果。需保存历史时使用不同output_dir。

扫描先直接连接配置提供者，读取服务与类型签名并发布到配置目录；然后以独立标准MCP client读取tools/list和discover_measurement_services，逐方法对照缺失、多报、DTO、callable入口、参数/限制声明与实际工具schema；独立读取配置的CSV快照，通过MCP刷新后与返回的表名、行数、字段、检索键及哈希对齐。未知源方法或DTO作为缺口，不静默丢弃。

退出0表示方法/契约对齐且样本无执行错误，状态可能为passed_with_gaps（例如单位未知、空记录或未接入元数据）。退出1表示差异、源/MCP不可达或样本错误；配置无效也非零退出，但不会更新扫描产物。详细信息以facts.json为准。

此扫描只证明观测时的接口事实及指定样本，不验证所有方法都有业务数据，不把目录记录数当量测点数，不证明全时间范围覆盖。

## 应用侧使用

1. 首次接入先运行配置扫描完成服务目录同步；标准MCP初始化并tools/list，调用discover_measurement_services。
2. 获取services[].methods[]的service/method、request_class、object_kind、callable、parameters和constraints；request_schema及limits为公共契约。
3. 调用list_source_tables/query_source_metadata获得当前已接入源表、对象和指标字段。目录不全时，由数据侧提供准确编码；不根据名称/前缀猜编码、单位或应用范围。
4. 调用query_measurement_history(service,method,request)，无需预绑定data_ref或CSV登记。
5. 核对source_access、status、gaps与objects[].records，再由应用做业务组合。源特征值与网关统计分别解释。

request字段保留源名：ids[{sgDevId,sgStId?}]、measType、dataSourceId?、startTime、endTime、dataType、interval?、timeSpace?。编码使用字符串，时间必须带时区，网关对外[startTime,endTime)，发送源时右端减1毫秒。最长31天/50对象；源响应字节、扫描估算和输出记录限额均受配置约束，不静默截断。特征值不传interval/timeSpace；具体生熟类型/机构规则读取constraints。

原生调用不缓存、不重采样，按对象保留源原字段。源量测isNull=1表示有效，0表示缺测；有效零值不当缺测。源时间可能为epoch毫秒，单位未给出不猜。源特征create_time可能是源日/月桶标识，不能解释为按本次窗口重算的极值或积分。线路使用线端/线段编码，厂站为空。

元数据绑定的通用统计继续使用query_source_statistics/get_operation_statistics，享有按月缓存与质量计算。原生源特征查询不冒充该网关统计。

## 当前提供者

真实扫描发现四服务：ConMeasureHis 11方法、DevMeasureHis 17方法、CalculateConMeasHis 10方法、CalculateDevMeasHis 14方法，共52。包含已废弃PwrgridMeasure，发现中标注deprecated。process_request是总线输入通道，不当独立业务查询开放；未登记的MeasureHisDataMasking不宣称已接入。使用当前已验证Dubbo诊断传输；正式SDK仍需数据侧依赖。

当前四CSV不是完整平台对象/机构目录；单位、生产元数据库和业务口径核准仍待数据侧。它们不阻断已有准确源键的原生调用，也不因此伪称目录已完整。


## 从0服务到自动对齐的验证

```sh
uv run --locked python scripts/validate_service_discovery_sync.py
```

独立临时HTTP网关连接真实研发提供者：扫描前服务/方法为0/0，check-only仍保持0；默认扫描后同一网关进程和客户端会话发现4/52，原生量测调用返回数据，配置元数据核对通过。证明与重放结果见validation/zero-service-sync-2026-10-23/report.md。原始源配置、源目录和远端服务均未修改。
