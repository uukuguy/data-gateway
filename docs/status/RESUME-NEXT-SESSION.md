# Live Session Checkpoint

> Updated: 2026-10-22 15:14。**Session remains active — not a final handoff.**

## 当前复测

- 用户确认研发网已连接；TCP 192.168.40.232:2030已实测连通。
- 通过真实MCP执行summer-statistics-epri场景；新进程使用隔离内存缓存，未复用旧持久化结果。
- 结果passed_with_gaps，data_path_validated=true；75个一分钟统计点，重复子项缓存命中[true,true,false]。
- 样本语义和单位未核准，保留partial；全国电量、事件、快照、文档仍未接入。
- 证据：docs/validation/epri-retest-2026-10-22/；不覆盖旧证据。
- 本次扩展：七天10080点、跨月2880点，原始一分钟序列与统计及SQLite重启/refresh/bypass共24项检查通过；设备样例no_records。
- 证据：docs/validation/epri-online-acceptance-2026-10-22/report.md；首轮采样不一致误报已保留。
- 立即下一步：数据侧提供已核准业务对象、指标、单位与有数窗口；随后扩展业务窗口和capstone接入验收。
- 以下为先前交接背景；其中旧运行与提交状态以Git和实际进程核对为准。

## 当前状态

- 项目：Python 数据网关，通过标准 MCP 提供语义数据与通用统计。
- Project route: managed；工作清单：docs/WORKLIST.md。
- P02 complete；P04 active；P01 元数据暂缓；正式应用链路由 capstone 负责。
- 研发网已连接；真实历史样本短窗口已复测，合成分析与真实源证据继续区分。

## 本次交付

1. 自主验证客户端
   - 用户问题、预设及临时要求驱动真实模型自主发现 MCP、取数、计算和生成报告。
   - 支持 HTML、Markdown、章节、字数和图表要求检查。
   - 支持保存预设、导出任务及提示词/Skill 草稿；不自动安装技能。
   - 入口：src/data_gateway/client.py、task_ui.py。
   - 模型循环：agent_runner.py；引用计算与渲染：agent_documents.py。

2. 工作台进度
   - 显示阶段、耗时、模型轮次、工具调用、数据请求及近期执行记录。
   - 显示缺口、重试和终态；轮询断线自动重连，不估算百分比。
   - 文件：src/data_gateway/assets/task-ui.html。

3. 再次启动修复
   - 每次启动先清空记录、计数、耗时、阶段样式及结果链接，再校验输入。
   - 新旧启动序号隔离，取消旧轮询定时器并忽略迟到回应。
   - 浏览器回归：scripts/browser/check_task_restart.js。
   - 已复现并修复“输入解析失败后保留旧记录”的路径。
   - 正常连续真实模型任务的用户体验仍可继续观察。

## 验证与证据

- 边界整理时完整回归：104项通过。
- 随后包含取消处理的运行器专项：5项通过。
- 最近重启修复：浏览器回归及工作台接口测试通过。
- 离线 wheel/sdist 构建、git diff --check 通过。
- 覆盖扫描：44问句，10 candidate / 23 partial / 11 missing。

真实模型自主运行：

- docs/validation/autonomous-report/report.html：11轮、31次工具调用、2图表。
- docs/validation/autonomous-brief-limited/report.md：7轮、300字符约束。
- docs/validation/autonomous-web/：网页端到端记录。
- 详细局限：docs/validation/自主客户端验收.md。

引用和格式校验不等于逐句业务审稿。首份HTML有证据不足的推断，原始产物已保留，通用提示词已收紧，未以人工改稿替代评估。

## 运行与工作区

- 工作台：http://127.0.0.1:8787
- 交接检查时进程：PID 92008；新会话先确认存活情况。
- 当前模型：deepseek-flash；凭据从服务端环境读取，不写入交接。
- 实现基线已提交：5e52ffd；设计、证据、报告与状态随本次文档提交入库。未推送远端。
- tests/ 已纳入版本管理；缓存、原始data/、tmp/、dist/及环境文件继续忽略。
- 旧 dist/handoff-2026-10-22 交接压缩包未包含后续客户端改动，不应作为最新交付包；dist 下项目 wheel 已重新构建。

## 下一步

1. 检查工作台与 Git 状态，使用有效要求连续启动两次分析，确认第二次记录从零开始；不要把模拟浏览器回应当作真实模型运行。
2. 保持工作区清洁，在后续明确边界提交代码、测试与状态，不再积累未入库实现。
3. 核对实际业务映射和可得时间；先验证已核准短窗口，再扩展长窗口性能。capstone 自身接入及正式业务验收继续独立进行。

## 常用命令

```bash
.venv/bin/python -m unittest discover -s tests -q
python3 scripts/scan_coverage.py --check
uv build --offline --cache-dir /tmp/data-gateway-uv-cache

# 工作台未运行时启动
.venv/bin/python -m data_gateway.client \
  --gateway-config tmp/agent-fixture/gateway.json serve --port 8787
```

## 保持的边界

- 网关不承担迎峰度夏专题编排；不加入天气分析。
- 合成数据不代表真实全国用电事实。
- replay_agent_session.py 是确定性重放，不是模型自主分析。
- 缺数据按契约返回，不补造、不把失败当作零。

## Git边界整理补充

用户要求明确边界清理Git状态。已将实现/测试与文档/证据分笔入库；不自动推送，P04状态不因提交而关闭。
