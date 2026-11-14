# 本机历史副本与整季分析支持

2026-11-08。本机联调部署 `20261108-season-analysis-support`，源码 SHA256 `60b00b652174c1ba211edca77f242ca8247f56ab64f967b731643e5a7df3038a`。MCP18001/工作台18787保持原入口。配置切换回执：46公开工具（5平台、41bus）；bus九组48登记，测试组7工具关闭。实例身份、凭据及provider策略保留。63/66未部署本轮。

## 行为变化

- 每个总线源单独声明 data_environment；本机由用户确认是历史副本，配置为historical_copy。origin/source_environment的production仅表述真实业务来源，不表述实时生产，不套用数据库local-business-copy标签。
- 原准备工具新增split_long_range=true，同年最多366天生成不重叠七天以内query_refs；不执行源查询。默认单查询七天保护不变。先prepare，再规划预算或检查点聚合。
- 新增convert_bus_records_to_measurements：对已保存原始源端records明确字段/槽位/身份/时间/单位映射，生成dataset_ref供质量、统计及检查点特征使用。拒绝来源变化、重复/越预算/错误映射；保留缺页、截断、缺测和单位依据，不补零、不重新取源。
- 检查点聚合保存极值时间和原对象；特征结果保留环境与单位依据。修正align输出kind和事件提窗后续使用说明。
- 92天单对象单指标准备为14个查询引用；源聚合进一步拆为92个日片、132480分钟槽。14不是源请求预算，不同指标须分别规划。

## 验证

- provider unittest：108项通过。
- 网关聚焦 unittest：142项通过；records转换新增五项含真实绑定包装、月界、分页/截断、身份/重复及特征元数据传递检查。
- 生成契约--check无差异。
- 实际HTTP MCP：发现46工具；新转换schema、长时段输入/输出schema、七天单次上限和366天显式范围、两类发现的historical_copy/production分离均验证。
- 源环境标注改变指纹；为同一明确源复制已有对象目录到新指纹，保留旧目录。实际本地目录查询验证可读且source_accessed=false；未迁移业务时序制品。
- 工作台HTTP200，配置切换policy_preserved=true，并由部署程序核对身份及凭据保持一致。
- 证据：runtime/validation/season-analysis-support-20261108/verification.json及verify.py。

本轮无真实业务源取数；不声称新增年份、指标覆盖、2026实况或完整报告已获验收。实现与限制见[能力核查与长时段分析](../integration/迎峰度夏工具能力核查与长时段分析.md)。Grok须重新连接并刷新工具契约，使用新会话复核规划。
