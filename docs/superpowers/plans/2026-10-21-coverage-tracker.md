# 业务问句覆盖扫描 Implementation Plan

**Goal:** 固定44组业务问句、服务映射和研发网证据，按命令即时重算结果和推进顺序。

**Architecture:** JSON维护需求及人工语义映射；Python标准库脚本校验、扫描资料指纹、读取既有联调结果并生成Markdown与JSON。合同覆盖和环境可得性分开，源材料变化提示复核，不自动冒充完成语义分析。

**Tech Stack:** Python标准库、unittest、JSON、Markdown。

## Global Constraints

- 不访问远端，不修改同事代码，不编写网关实现。
- 研发网样本缺失不降低服务能力覆盖。
- 不根据文档或一条样本声称业务指标已完整可用。
- 对相同输入生成稳定输出；--check用于检查结果漂移及源材料复核状态。

## Task 1 数据与回归

Files: config/coverage/summer.json、tests/test_scan_coverage.py。

- [x] 固化问句ID、章节、原文位置、输入需求、服务映射、缺口及优先级。
- [x] 写测试验证研发网空结果不影响服务覆盖、缺服务不进入优先推进、源变化与生成结果漂移能被发现。
- [x] 运行 python3 -m unittest discover -s tests -v，确认缺少扫描实现导致失败。

## Task 2 扫描与生成

Files: scripts/scan_coverage.py、docs/coverage/迎峰度夏覆盖扫描.md、docs/coverage/summer.json。

- [x] 实现 evaluate(catalog, root)、render_markdown(result)、main(argv)；直接生成运行结果。
- [x] 校验ID、服务引用、覆盖枚举及证据，记录本地缺失资料和源内容变化。
- [x] 按服务能力排序推进业务；研发网可得性单列，不阻断离线开发。
- [x] 重跑测试及 python3 scripts/scan_coverage.py --check。

## Task 3 使用和状态

Files: docs/coverage/README.md、docs/status/*、docs/WORKLIST.md、既有覆盖分析。

- [x] 说明更新输入、重跑命令、人工语义复核边界和两种覆盖轴。
- [x] 将原44条扫描表替换为生成结果链接，避免双份事实源漂移；保留架构分析和来源说明。
- [x] 记录验证结果和下一步业务优先级；不宣称网关已实现。

本任务按用户当前授权在本会话内执行，不另行等待执行方式选择。
