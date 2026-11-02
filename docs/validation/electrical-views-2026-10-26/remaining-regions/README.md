# 补充区域与工作台验收

- report.json：华中、东北、西北、西南通过本地MCP HTTP结构验收；各区域station.json为实测样例。
- scope-directory.json：源名称问题、国网成员和组合目录验证；仅目录，不等于组合电气模型已验收。
- delivery.json：20261026-06发布和双工作台静态资源核验；24项目录/业务单元测试、实际目录JS交互验证。不含浏览器视觉检查、真实潮流计算或在线达梦验收。
- 工作台交互脚本：runtime/electrical-validation/check-scope-picker.cjs；输入为HTTP获取的scope-picker-pages.json（运行产物）。

设计见docs/superpowers/specs/2026-10-26-multilevel-grid-model-design.md。新组合模型及overview尚未实现。
