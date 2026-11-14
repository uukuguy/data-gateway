# BI 语义与探索：对服务总线调查的可迁移设计

调研范围：Microsoft Power BI/Fabric 和 Tableau 官方资料；以下表格的“证据”是产品文档事实，“迁移”及优先级是针对本项目的设计推论，均非已实现能力。当前 provider 只访问服务总线，目录 MCP 另行授权；海量在线数据必须有界切片，不做全历史扫描或后台建库。现有 `Investigation` 支持有限数据集、确定性分析和显式推进任务；`analytics` 的相似度是有限窗口 RMS，不含总体聚类、预测或趋势模型。

| 实践 / 优先级 | 官方证据 | 建议迁移（推论） | 不照搬 / 失败模式 |
|---|---|---|---|
| 语义口径 P0 | Power BI 建议为度量提供定义、单位、排除项、日期依据和明确关系；粒度及聚合须适配。价格类指标不适合求和。[模型准备](https://learn.microsoft.com/en-us/power-bi/create-reports/copilot-evaluate-data)、[星型模型](https://learn.microsoft.com/en-us/power-bi/guidance/star-schema/) | 切片携带指标、单位证据、粒度、时间/时区、对象身份、来源及允许聚合；未知作为 unknown。比较前检查口径。 | 不把目录关系直接当电气关系或可加关系；不假设未确认单位、时间尺度、源机构一致。 |
| 层级及钻取 P0 | Tableau 支持自定义层级的上下钻；选中特定成员的非均匀下钻会过滤数据。[层级](https://help.tableau.com/current/pro/desktop/en-us/qs_hierarchies.htm)、[成员钻取](https://help.tableau.com/current/pro/desktop/en-gb/buildmanual_multidimensional_drilldown.htm)。Power BI 钻取页需匹配字段和过滤上下文。[钻取故障](https://learn.microsoft.com/en-us/power-bi/create-reports/desktop-drill-through-buttons) | 保存父切片的过滤上下文及目录关系证据；客户端选择对象或时间后生成有界子切片，返回可追溯父子引用与实际覆盖。 | 不把 UI 交互或目录枚举当成服务总线原生能力；过滤丢失、层级不完整和非互斥成员应显式报缺口。 |
| 自动发现与解释 P1 | Power BI 异常功能对时间序列显示预期范围，并按关联解释强度排序；要求至少四点且存在图表及数据源限制。[异常检测](https://learn.microsoft.com/en-us/power-bi/visuals/power-bi-visualization-anomaly-detection)。关键影响因素在观测不足或类别稀疏时可能无法发现结果。[影响因素限制](https://learn.microsoft.com/en-us/power-bi/visuals/power-bi-visualization-influencers) | 有界计算返回候选、定义、基线、支持数、反例和不足状态；客户端选择下一项区分性观察及留出验证。 | 不复制其模型或把关联、得分称因果；空发现与数据不足、源拒绝、计算失败区分。当前阈值事件不是自适应预期范围。 |
| 多分辨率与抽样 P0 | Power BI 报告洞察中的趋势处理包括平滑、插值与时间序列抽样。[报告洞察](https://learn.microsoft.com/en-us/power-bi/create-reports/insights) Tableau 支持为大提取创建较小样本。[提取](https://help.tableau.com/current/pro/desktop/en-us/extracting_data.htm) | 显式描述切片和分辨率、采样方法及总体/样本覆盖；保留稀有层预算；汇总后按证据请求细粒度切片。 | 不静默插值或声称样本代表总体；对源返回的聚合特征保持原语义，不假设网关按任意窗口重算。 |
| 语义层组合 P1 | Microsoft 指出不同语义层叠加及推断关系可能产生错误聚合。[语义模型兼容性](https://learn.microsoft.com/en-us/power-bi/connect-data/semantic-models-third-party) | 将目录声明、量测定义与数据来源标为独立证据，验证兼容性再计算。 | 不做隐式跨源合并或将未确认的层级加总视为事实。 |

## 面向 MCP 的契约草案（均为提议）

1. **范围/切片计划与覆盖账本，P0。** 输入：明确或未知的总体描述、来自获授权目录的对象引用、指标及单位证据、`[start,end)`、时区、分层维度、分辨率、最大对象数/请求/行数/时间。输出：不可变 `scope_ref`、切片定义及其父引用、计划成本、估计和未知项、目录证据、抽样规则、未覆盖层；拒绝超预算、歧义身份、不可用授权或不兼容口径。现有 `prepare_measurement_query` 可作为有界取数基础，但不能自行发现或证明总体。
2. **多分辨率概览与钻取，P0。** 输入：已取得的 `dataset_refs`、明确分桶及聚合规则、目标时间或成员、质量门槛。输出：每桶有效/预期数量、摘要、缺口、源及参数、指向下一切片的约束；下钻沿用过滤条件并返回实际覆盖。禁止未声明插值；单位未知、冲突、源特征与普通序列混用或网格未知时返回限制而非虚假精度。概览必须建立在已获取的有界数据上，不能暗示服务端扫描全集。
3. **探索覆盖、复用与候选变化，P1。** 输入：范围引用、已有切片及结果、规则或有界多对象比较参数、留出切片、预算。输出：已探索/未探索层、采样与失败、可复用引用、候选变化/反例、方法版本、质量和不可比原因；不得将零结果与执行失败混同。多对象模式需要定义同口径、最小支持数、基线与时间对齐；无足够证据时返回不足，结果是关联线索。不能将当前有限 RMS 匹配包装成全局模式发现。

服务端适合执行确定性、可复查且有资源边界的验证、分桶、统计、比较和引用管理；客户端负责研究目标、视角、候选组合、反例、留出验证、扩展预算和停止判断。任务延续现有显式 `prepare/start/advance/read/cancel`，不启动无人值守后台扫描或自动源重试。检查点绑定版本、环境指纹、输入与质量；语义或环境变化时先验证引用，避免静默复用。
