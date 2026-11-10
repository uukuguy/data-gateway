# Gateway Monitor Implementation Plan

**Goal:** 工作台提供可追溯、实时、有界且不取业务数据的运行监视，并防止已确认的异常小页扫描。
**Architecture:** Native调用成本护栏；网关只读进程/任务快照；工作台增量日志索引与时序汇总；复用布局的HTML/SVG曲线及筛选详情。
**Tech Stack:** Python3.12、SQLite、Starlette、现有原生HTML/CSS/JS，不引入CDN。

## Global Constraints

仅66国调上线；保留UUID/策略/所有挂载；数据不离66，仅脱敏摘要。先红后绿；监视不调用业务工具，不把Unknown当0，不在活动任务中改契约。1秒/5秒/分钟/小时/天/月均可选，月按自然月。

- [ ] Task1: 测试并修复小页高成本后台计划暂停/同条件重规划建议、SQL时间列拒绝裸毫秒及精确错误、业务导航。保留已存数据与原范围。
- [ ] Task2: 新monitor_store.py，增量轮转索引/去重/白名单、过滤/时间桶、源与工具/失败语义、长期汇总与保留界限测试；用原两次run黄金统计验收。
- [ ] Task3: 新runtime_monitor.py与只读管理快照；诊断活动计数和安全业务状态；provider monitor_state；任务/CPU/RSS采集不触源验证。
- [ ] Task4: 新monitor_routes.py，工作台采集器与API/页面入口；严格参数、后台1秒采集、历史采样、鉴权与不可达测试。
- [ ] Task5: 新monitor.html及monitor.js，共享布局；四类SVG实时图表、时间粒度/刷新/筛选/分页/详情/诊断跳转，JS与交互测试。
- [ ] Task6: 候选预检、必要审查、66部署与健康/身份/契约检查；浏览器多尺寸验证、51/36及126/1188、只读不取源；更新状态与发布证据。
