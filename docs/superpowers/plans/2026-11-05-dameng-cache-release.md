# 达梦预处理缓存与内网发布

目标：将当前工作区版本发布到内网，先验证缓存构建，再切换正式服务。
用户已批准：时间戳自动核对与定时兜底；工作台提供状态及操作；品牌和数据服务返回能力总览。

- [x] 检查正式镜像、配置卷、实例身份和回滚入口。
- [x] 增加达梦精确计数和自然月分组；构建时间、失效时间与缓存版本随结果保存。
- [x] 索引时间戳每60秒核对；变化则重建；一小时兜底；不承诺源事务一致性。
- [x] 工作台缓存页、后台检查/重建和单表重建；保留工具集远程写限制。
- [x] 两处首页导航改为可键盘操作的链接。
- [x] 内网候选缓存构建、整表/月桶命中与源端独立计数核验；业务内容留内网。
- [x] 切换网关及工作台，保留身份、认证、配置、旧镜像和回滚环境文件。
- [x] MCP、健康、工作台浏览器操作、远程权限与首页导航验收。
- [x] 保存部署回执；更新状态和日志；不提交源码、不关闭P07。

实现入口：database/aggregate_cache.py、aggregate_management.py、server.py、task_ui.py、assets/aggregate-cache.html、assets/workbench.html。
验证入口：test_aggregate_cache.py、test_dameng_aggregate_cache.py、test_aggregate_management.py、test_exploration_query.py。

发布结果：a8a5d8b7。整表/月桶与源COUNT一致；初始缓存已构建，剩余大表继续后台处理，不表示全量构建完成。
