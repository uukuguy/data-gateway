# Live Session Checkpoint

> Updated: 2026-10-22 16:08。**Session remains active — not a final handoff.**

## 当前补充

- 用户指出发现入口难用、需求占位目录易误解；已改自动加载、中文搜索/建议、类型/状态筛选及可点选条目，明示1项配置来源/31项待接入需求。
- MCP目录新增catalog_origin、entry_role及upstream_catalog_discovered=false；未映射查询明确source_request_attempted=false，不代表上游无数据。
- 用户将解决映射元数据；docs/编码业务指向核查.md保存已知对象类别与低置信候选，不将推测写成正式映射。
- DataAccess只读ls本次返回方法签名，仍缺参数语义与元数据契约；没有调用其数据查询方法。
- 本轮110项回归及目录浏览器验证通过。

## 当前交付

- 实现提交d3adbc3；验收证据与状态提交1312c73，均未推送。提交后的日志和本检查点留在工作区。
- 后台独立进程：MCP PID45687，工作台PID72478；运行信息tmp/workbench-services.json，日志tmp/mcp-service.log及tmp/workbench-service.log。恢复时重新确认，不假定PID持续有效。

- 用户授权持续构建整个网关与人工验证工作台，不再逐步等待确认。
- Project route: managed；docs/WORKLIST.md为唯一工作清单。P02 complete；P04技术工作台切片完成，正式业务映射/capstone/目标环境验收仍active；P01元数据暂缓。
- 真实研发网192.168.40.232:2030已连接；未知指标及单位保留partial。2021整夏132480点约7.7秒；2026-08-01窗口无记录。
- 工作台http://127.0.0.1:8787，独立MCP http://127.0.0.1:8000/mcp；当前工作台经同一HTTP服务。
- 支持人工发现、schema验证与调用、结果质量摘要、原始回应、请求/证据下载、历史、人工验收；模型支持缓存策略、进度、停止、刷新恢复及连续启动。
- 109项回归、44问句扫描、构建与真实浏览器验证通过；三次真实模型生成HTML/Markdown，最后一次HTTP/bypass。
- 独立审查代理受工具模型配置错误影响未启动，已执行本地审查及回归，不称独立审查通过。

## 入口与证据

- docs/MCP工作台人工验收.md：完整操作说明。
- docs/validation/online-workbench-2026-10-22/report.md：真实模型、整夏数据、人工浏览器与回归证据。
- 共享HTTP模型报告：tmp/workbench-runs/c06a10a5faed47d49ba382b00a0e9ec0/report.html；长期证据副本在上述validation目录。
- 运行历史：tmp/workbench-runs；源缓存：config/.cache/statistics.sqlite3。凭据只在启动环境。

## 下一步

1. 用户可直接打开工作台人工验证；如果进程已停止，按操作说明启动。当前服务仅监听本机。
2. 对有真实业务依据的字典执行既有CSV导入，核准对象、指标、单位及有数窗口，再进行业务验收；不猜测编码。
3. capstone经标准MCP接入并保存自身发现、拆解与运行记录；目标服务器部署和多对象并发验收尚未完成。

## 常用命令

```sh
uv run --locked data-gateway --config config/gateway.epri.json --transport streamable-http --port 8000
DATA_GATEWAY_MCP_URL=http://127.0.0.1:8000/mcp ./scripts/start_workbench.sh --runs-dir tmp/workbench-runs
# 单独启动无需先运行HTTP网关：
./scripts/start_workbench.sh
.venv/bin/python -m unittest discover -s tests -q
python3 scripts/scan_coverage.py --check
uv build --offline --cache-dir /tmp/data-gateway-uv-cache
```

## 保持的边界

- 网关不承担迎峰度夏专题编排，不添加天气分析。
- 真实样本不代表全国业务；合成与真实证据始终区分。
- 15分钟展示序列不能与一分钟统计直接比较点数；发现已区分两个字段。
- 历史状态与证据不等于业务核准；人工自动化操作测试不等于用户签字验收。
