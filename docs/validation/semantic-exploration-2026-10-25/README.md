# 语义探索与工作台验证（2026-10-25）

数据库模式51项MCP工具；完整SQLite真实HTTP验证通过。新增接口包括语义目录/描述、查询预检/执行、样本剖析、关联验证、反向关系、逐日覆盖报告/持久化索引、多指标时间对齐。HTTP结果见[report.json](report.json)。最终回归265项通过（26.123秒），见[测试日志](tests.log)；之后字段大小写处理的4项针对回归也通过。

[浏览器验收](browser.json)覆盖：实际51工具发现、气象站语义目录、NEAR_STATION关系证据、预检→执行、截断partial提示、案例保存/载入复跑、无效JSON、历史结果、证据ZIP下载。四页在375/768/1440宽度均无页面横向溢出，零脚本异常。

页面截图：[总览](workbench-overview.png)、[语义目录](workbench-catalog.png)、[结果](workbench-result.png)、[手机布局](workbench-mobile.png)。截图为真实SQLite调用，不是模拟数据。

## 复验

- `make business-services-validate`
- `uv run python -m unittest discover -s tests -q`
- `make workbench-database`（默认localhost:18787，使用完整SQLite）
- 浏览器脚本：scripts/browser/check_semantic_workbench.js，通过playwright-cli run-code执行。

浏览器经工作台服务端使用标准MCP stdio，独立HTTP MCP另由验证脚本覆盖。两者都不等同于真实capstone自主验收。远端达梦、新离线包和旧18000服务均未复验/升级。

补充[浏览器下钻验证](browser-drilldown.json)：修复URL片段变化未切页后，#tools直达→北京电网对象→指标引用传递通过。正式本地实例使用runtime/workbench目录，首页与案例API均HTTP 200。
