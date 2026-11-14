# 执行计划

1. 新production_exploration.py负责纯规划、锁定账本、覆盖统计，复用Store及analytics._clean；先测规划、分支/预算、失败与重复保护。
2. Investigation与Production fetch绑定可选exploration_ref，新增两工具及严格预算Schema；不复用旧测试规划入口。source错误沿用failure_guidance并携带plan/已有数据/剩余额度。
3. 更新九组登记的usage/capability、availability、响应导航及数量契约测试；生成器仅刷新，不变用户开关。更新Capstone主指南当前参数和预算范围。
4. 聚焦回归与真实生产MCP小窗口；部署本机和两远端，同源码、保留策略/凭据/目录；记录证据和剩余单窗口/records转换工作。
