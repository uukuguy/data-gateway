# Autonomous Validation Client Implementation Plan

> Execute in the current authorized workspace. No delegation required.

**Goal:** 用户问题和可修改任务要求驱动真实模型，独立经MCP发现、取数、分析与生成。

**Architecture:** 任务配置与预设；兼容工具调用的模型适配；MCP/结果引用/计算循环；通用文档渲染与要求检查；CLI及轻量本机入口。保留原始网关和既定重放，避免固定专题规划。

- [x] 保存设计和P04边界；测试预设覆盖、快照及提示词/skill草稿导出。
- [x] 测试模型循环：MCP发现、实际工具调用、引用计算、报告提交、错误反馈及轮数限制；实现模型适配和运行器。
- [x] 实现独立入口、单文件HTML/Markdown渲染及输入要求检查；保证不暴露模型密钥。
- [x] 使用真实已配置模型及合成MCP运行两类不同要求，检查实际发现/查询、内容和格式，无需人工逐步操作。
- [x] 完成回归、构建、文档与状态检查点，分别报告真实模型、模型桩、源数据和capstone验收状态。
