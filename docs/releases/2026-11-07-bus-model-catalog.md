# 生产模型调用与快捷目录验收

本机联调已更新到`20261107-bus-model-catalog`。网关实例连接信息不变，原provider上下线/工具集开关、身份与凭据保留；工作台HTTP200，bus六组登记34工具，含4个新增模型/目录工具。用户当前bus下线选择保留，因此外部已发布工具数仍57，不能把登记34误读为已发布34。63/66运行网关未切换。

源码发行摘要：`400bdb6f6bf6d77732592bbac019379093dadc62130ebe11a3a76aed41f4bfe5`。通过已安装发行模块归属检查和17项模型测试，并经固定配置控制器预检、状态备份、原子切换与发布清单核对。

## 实网探索

执行位置为192.168.72.63，生产模型端点192.168.40.32:20880。复用旧provider DubboDiagnosticTransport，不再调用用户已排除的232四个研发量测服务。

| 服务 | 表 | 源报告数量 |
| --- | --- | ---: |
| ConModel | SG_CON_SUBSTATION_B | 3680 |
| ConModel | SG_CON_PWRGRID_B | 1989 |
| ConModel | SG_CON_PLANT_B | 122495 |
| OrgModel | SG_ORG_DCC_B | 1982 |
| GenerateDevModel | SG_DEV_GENERATOR_B | 113688 |
| TransformDevModel | SG_DEV_PWRTRANSFM_B | 18698 |
| TransformDevModel | SG_DEV_TRANSFMWD_B | 39800 |
| TransformDevModel | SG_DEV_BUSBAR_B | 24820 |
| TransformDevModel | SG_DEV_BREAKER_B | 79159 |
| TransmitDevModel | SG_DEV_ACLINE_B | 7078 |
| TransmitDevModel | SG_DEV_ACLINEEND_B | 13920 |

数量为源分页响应中的count，未下载全部记录。候选provider适配器对每表执行第一页、第二页与生产返回ID精确回读，11/11通过。设备父关联字段取得；发电机到电厂、主变到厂站、绕组到主变、母线/断路器到厂站、线路端点到线路的样本已匹配。主变也可能属于电厂，ST_ID不能只向变电站查找。线路首末站样本暂未匹配，不据此宣称拓扑完整。

新文档.doc内嵌的Java示例提供getData、getObject、getObjectList的实际字段，三类设备共9次返回200。先前getObject缺参记录是错误请求的排查历史，不是业务接口不可用。getObjectList针对对象属性表组合读取，并非系统字段字典目录。

## 实现与隔离

- 旧量测保留measurement配置，可显式标source_environment=test；生产模型另用service_bus_models，来源标记和指纹隔离，不自动换源。
- 生产模型访问只允许配置的服务/表/字段，结构化eq过滤、固定排序、有界分页；保留原编码与显示值，不暴露任意SQL/filter。
- 本地SQLite目录分来源持久化；搜索不访问总线，刷新显式推进有限页、保存进度，失败保旧；完整新一代完成后替换旧目录。
- 索引保留source_codes以供关联，展示读取时间、源报告数量与完整性；读取时间不是表最近修改时间。
- 新模型配置未提供或无效时，不阻断原量测工具；工具就绪状态独立计算。

## 验证

33项provider测试、119项bus测试、16项原量测测试、6项默认契约测试通过。测试量测单独配置分别通过源码和已安装发行的71次MCP调用，属于受控合成传输回归，不是新的真实源验收。

63候选中目录两页共4对象续取、离线传输工厂下进程重启检索通过；正式MCP候选完成模型发现、查询、目录刷新、目录检索及重启检索5次调用。目录检索没有源调用。只构建有界样本索引，尚未全量建立各表目录。

本机固定配置新增独立生产模型源，旧232连接明确标为test。配置切换返回policy_preserved=true；57个外部工具与预检一致，工作台已登记4新工具。未自动上线用户下线的bus provider。

## 仍需核准的数据侧缺口

配电SG_DEV_DPWRTRANSFM_B/SG_DEV_DBREAKER_B、直流SG_DEV_DCLINE_B及文档出现的SG_DEV_DCGROUNDLINE_B返回401表名有误，实际开放表尚未取得；向这两服务读取已在变电服务验证的主变表也被拒绝，不能把它们注册为已核准入口。

ConModel读取SG_META_TABLE/SG_META_OBJECT/SG_META_PROPERTY均401，尚无完整元数据字典。当前表/字段入口由文件配置核准，不冒充全部目录自动发现。

生产模型成功不证明生产量测入口已可用；原四量测服务由用户确认为研发测试。DataAccess历史探测也未建立有效业务契约。本轮不将分析算法回归、模型记录或目录索引作为生产时序数据证据。

操作及Capstone组合指引见[模型数据与本地目录](../integration/服务总线模型数据与本地目录.md)，配置见[模型源示例](../../config/providers/epri-service-bus.production-models.example.json)。脱敏证据总表为runtime/validation/production-bus-exploration-20261107/summary.json；业务ID/名称及完整返回只保留内网状态卷。
