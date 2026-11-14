# 国调SQL分级预算与后台执行

66已发布。原39区域、8指标、2021-01聚合SQL隔离实测26.68秒成功返回，证明旧固定25秒桥接上限会提前截断可完成的查询。现按查询计划的表族与聚合语义分级，不靠用户任意SQL推断。

| 查询类型 | 单次源等待上限（秒） | 累计源执行预算（秒） |
|---|---:|---:|
| 元数据目录 | 10 | 60 |
| 普通模型明细 | 30 | 300 |
| 历史明细 | 60 | 900 |
| 普通聚合 | 60 | 900 |
| 历史大表聚合 | 120 | 3600 |

连接配置query_policy可调整，单次硬上限120秒、累计硬上限7200秒，仍受max_source_calls约束。计划保存execution_policy；超时或预算耗尽必须明确报告，不自动缩短业务范围、改采样或重试。

同步advance仍最多30秒/8页；剩余预算不足以容纳下一页时暂停，保留已提交页。长查询用advance_national_query(background=true)立即返回，get_national_query只查本地进度、read_national_result只读已存结果。每provider进程一项结构化后台任务。桥接拥有独立长查询/交互SDK通道，长聚合不占交互通道锁。进程中断保留未知结果并保守记账，要求显式重试，不宣称远端SQL已取消。

## 验证

98项国调测试通过（含分级、截止时间、慢分页、后台启动去重、累计预算、重启未知调用与活动锁保护）。无网络预检通过；在无活动客户端attempt与源任务时发布，14个国调工具保持，内网下线。新增background参数及预算指导属于契约更新，public发布时间相应更新；active.json保持。

正式66持久任务69c213f5fb834d498d3022d41aa0ef2e复用原39区域/8指标/2021-01条件，后台启动0.002秒，2源调用，53.09秒完成，reported_count=stored_rows=234，无错误。执行期间字段目录直查0.77秒成功且source_accessed=true。完整跨度的月份矩阵并未因此自动完成。

部署备份/候选目录：/opt/data-gateway/releases/national-query-policy-20261110。SQLite增加累计耗时字段，部署前备份在66状态卷validation/national-query-policy-20261110/records.before.sqlite3。最新完整Compose列表仍为 /opt/data-gateway/releases/unified-bus-directory-20261109/compose-files.json。三个容器healthy。

年度一次去重月份聚合的独立诊断在117.82秒source_timeout；没有自动重试，也没有发布该函数。不能把它解释为函数不支持或无数据。原2021-01成功结果保留，完整矩阵仍未完成。时间字段目录声明CREATE_TIME类型T；这不单独证明有效分钟覆盖、时区或宽表分钟槽位等价契约。
