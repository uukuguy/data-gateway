# 北京省级电网网关验收与接入说明

2026-10-27。当前优先北京；下一批湖北、浙江，再天津、上海。其他中大型省网等待前批业务验证稳定。高层级优先华北、华东、华中、三华、国网经营区。

## 当前交付

本机固定联调发布 `20261027-03`：MCP `http://127.0.0.1:18001/mcp`，工作台 `http://127.0.0.1:18787`。认证保持原值，连接信息沿用 `runtime/connections`，不在文档复制令牌。当前 SQLite 配置发现55个工具。开发实例仍为18003/18789，与固定发布隔离。

北京业务查询和源结构查看链路已通过网关侧验收；不代表Capstone界面验收或真实潮流计算就绪。

- 独立北京源grid子树，`selection_profile=station`，0kV门槛，保留全部已映射交流电压层及跨界线路。不沿用华北330kV子视图冒充完整北京。
- 856个厂站目录组、169794个设备、257695个端口、95264个连接节点、257375条连接、9326条构成关系。
- 全部10个记录流通过MCP逐页读取、去重和总数核对；852次调用，最长7.30秒。源冷构建约380.65秒，异步任务持续返回阶段与源表进度。
- 固定联调19次结构验收调用全部通过，最长3.03秒；核对相同模型版本、热缓存、厂站下钻和对象定位。
- 北京105个电厂按目录主分类分页读取，去重后与汇总一致。15分钟窗口 `2025-06-01 00:00–00:15 +08:00` 的发电有功找到两个来源，分别统计，不混合；气象查询返回成功。固定联调13次业务调用通过，最长5.41秒。该窗口不能代表全年或全部指标覆盖。
- 北京、三华、国网在达梦配置下禁止所有源数据库session时仍读取既有视图，约0.005–0.014秒；原捕获来源仍为SQLite的`local-business-copy`。此项验证缓存复用，不是达梦联网验收。

## 应用接入

1. `find_business_objects(object_type="grid", name="北京电网")`，保留返回的完整`object_ref`。
2. `open_network_model_view(scope=<object_ref>, selection_profile="station")`。省级scope与model_ref二选一；首次返回preparing则按返回任务引用轮询，成功后重新open。当前冻结北京也可从发现结果取得`grid:source-grid:0101110000`及推荐open参数。
3. 先读默认v2的`summary_nodes`/`summary_edges`；以返回的`expand_target`、`parent_view_ref`、`expected_model_revision`逐层下钻。设备详情使用独立records流；按`next_cursor`读完所需流。
4. 业务查询结果用`locate_network_model_objects(view_ref, objects=[完整object_ref或source_ref], expected_model_revision)`批量定位，最多100项；按返回`read_action`读取局部结构。每项区分located、outside_current_view、source_mismatch、not_in_frozen_model；未在模型中不等于数据库不存在，不能按名称猜测身份。
5. 电源主分类统计按`summarize_region_resources`返回的`members_action`分页。`member_group_ref`和`expected_summary_ref`绑定同一目录内容；内容变化拒绝旧引用。11种可重叠子类型清单不是此统计的成员集合。
6. 三华、国网默认v2区域摘要。地区→省→厂站/设备按需展开；摘要边只是源线路端点声明，不能作为电气等值或潮流结果。

## 缓存与生命周期

同一环境内SQLite/达梦使用同一模型缓存目录，显式`cache_dataset_id=epri-grid`。捕获保留原来源、规则、范围与版本；切换驱动不重标来源。开发与固定联调是独立副本，复制131文件/15746012088字节并逐文件SHA-256验证。

源捕获默认512MiB，视图索引配置32GB；源捕获不静默淘汰，容量不足报错。未过期视图不因新构建被删除。每个模型的索引构建与局部物化使用独立锁，其他已缓存模型仍可读。

显式刷新以scope为单位，新任务不改变原view_ref；其他预构建scope不失效。源数据库跨表事务一致性未验证。预构建脚本默认华北、华东、华中、三华、国网；其他已有10范围产物保留。未来省网按已确认分批次推进。

## 已知源数据边界

- 8788条问题：7956个设备缺拓扑、775处重复节点槽位、52条线路端点不完整、5处跨站节点。保留在issues，未伪造连接；所有已发布connections的端口/节点引用均存在。
- 概览含814个有入选设备的厂站，42个空组不在概览显示但保留在groups，覆盖说明明确数量。
- 仅已映射交流设备，不支持直流完整结构；开关状态未知，不补运行工况。源关系完整可读不代表物理电网完备。
- 严格真实潮流仍缺源参数/状态/工况验证；P06、真实达梦刷新和Capstone自身业务/UI验收仍开放。

## 证据与复验

证据目录：`../validation/model-inspection-2026-10-27/`。

- `beijing-complete/report.json`：完整MCP分页、局部下钻、精确定位。
- `beijing-integration/report.json`、`beijing-business-integration/report.json`：固定发布结构/业务验收。
- `beijing-coverage.json`：源数量、电压码、问题分类与连接引用闭包。
- `beijing-backend-switch.json`、`cache-seed.json`、`integration-auth.json`：后端复用、独立缓存副本和认证保留。
- `beijing/report.json`：原ST_ID稀疏查询超时；改为有界主键窗口后成功。原失败证据保留。

复验脚本：`scripts/validate_beijing_model.py`（全量或`--smoke`）、`scripts/validate_beijing_business.py`、`scripts/validate_frozen_backend_switch.py`。页证据仅留样本及完整页SHA-256，计数/去重在客户端对完整响应验证。
