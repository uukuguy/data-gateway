# 用户电力 Skill 核查与复用

2026-10-25。检查data/power-system全部Python脚本、SKILL.md及business_meta.json的相关定义，并对照本地SQLite元数据及历史源COUNT记录。未连接远端，未执行用户数据库查询脚本，未修改用户Skill，未输出连接凭据。

## 最直接的模型线索

1. SG_DEV_ACLINE_P定义线路R/X/B，ID明确引用SG_DEV_ACLINE_B.ID；历史runtime/dameng/primary-rowcounts.json记录149942行。当前SQLite注册目录和两份本地导出清单均没有该表。应将“缺线路参数”细化为“已找到参数表和历史有数证据，当前快照未导入；当前源内容仍待核查”。此前仅查线路基本表不充分。
2. R/X备注为Ω；B虽名为电纳，备注为μF；还有设计/实测字段。补导后必须核对参数适用版本、全线路/单位长度、设计/实测选择及字段实际含义，不能把μF直接当S。原始属性在当前SG_META_PROPERTY也存在，并非只有用户Skill知道。
3. SG_DEV_DIS_B是隔离开关基本信息表，SQLite已有3164346行；SG_DEV_GROUNDDIS_B是接地刀闸，已有2398738行。当前模型适配只读断路器，尚未覆盖这两类。隔离开关应核对设备ID→拓扑→节点；接地刀闸必须保留接地语义，不能当普通母线连接。
4. RUNNING_STATE=1003在当前SG_DIC_STATE核对为“在运”，不是合闸位置。NORMAL_STATE未提供可直接核准的实际时点状态，实时母线归并仍缺依据。

## 可复用业务逻辑

- 区域归属：电网父子树→电厂CONNECTIVE_PG_ID→发电机ST_ID。与网关当前源引用方向一致。达梦CONNECT BY可作为优化候选，须保持循环/歧义检查和跨驱动一致性。
- 数据源解析：脚本指出DATASOURCE_ID与SG_ORG_DCC_B.ID关联，简称字段NAME_ABBREVIATION可改善来源选择。当前快照缺该表，纳入已有业务字段白名单补导，不整表复制机构凭据。
- H1按年、V00—V59按分钟展开，可作为发电机量测适配与验收用例；指标编码、样本间隔、单位和缺测仍以实际源契约核对。
- 对象→表→字段及NOTES三层元数据适合辅助智能体发现。网关已有语义目录，可吸收字段/关联线索，不必把自然语言专题规划塞进网关。

## 不能直接照搬的部分

- 元数据来自SG_DATACENTERBAK，当前网关使用SG_DATACENTER。用户JSON将发电机MVA_RATE备注写为MW，当前源SG_META_PROPERTY写MVA，且有单独RATED_POWER（MW）；容量公式必须分版本/字段核准。绕组MVA_RATE为MVA，两份资料一致。
- 机组利用小时用MVA_RATE×POWER_RATE，区域SQL却用SUM(MVA_RATE)，口径不一致；运行机组数实际没有RUNNING_STATE过滤，不能按列别名认定在运数量。
- COALESCE(V00+…+V59,0)会在任一点NULL时把整小时算成0。独立SQLite表达式复核：COALESCE(1+NULL+3,0)=0。网关应保留有效点数与缺测，不直接换成补零。
- 按NAME分组可能合并同名机组；模糊查询ROWNUM<=1会静默选第一个对象。应按准确ID及来源区分，歧义交调用方选择。
- 纯函数探针确认“查询机组无功功率”被identify_intent误判为generator_active_power，因为先匹配通用“功率”；“利用率”也直接映射利用小时。该模板不是完整业务理解。
- 00002001在SG_SYS_MEAS_B中是MEAS_ID，MEAS_TYPE另为2001；SQL所用历史列编码需实值核对，不能混淆字典层级或假设所有对象均相同。
- SQL拼接及仅前缀校验不能直接作为MCP执行边界；execute_query函数本身未强制校验，fetchall也没有源端行数预算。复用业务关系，沿用网关已有参数化、有界查询机制。

## 下一步

P06优先补齐已在库的隔离开关适配和接地边界表达；研发网恢复后优先核查并补导SG_DEV_ACLINE_P，验证ID覆盖、单位、版本及参数有效性。随后推进状态核对/母线归并和电气参数转换。当前14份v4产物仍是已有适配范围下的拓扑交付证据，不因本次发现自动升级完整性。
