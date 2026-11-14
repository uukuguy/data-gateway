# 本机联调 Provider 自描述部署

部署时间：2026-11-08 18:08。

发行：0.1.0-20261108-provider-description-3a17e6d150b0。
源码指纹：3a17e6d150b01823b2252580538b77237ff1886f04ae2e1d5de69277ee5e7d55。
冻结目录：runtime/integration/releases/20261108-provider-description。

网关18001与工作台18787已切换同一发行。MCP实际初始化、tools/list与discover_gateway验收通过，仍47公开工具；当前可见provider仅bus，返回provider-description/1声明，公共握手与规则不含总线流程。达梦声明随包交付，未改变启停策略。

实例身份、管理凭据、读取凭据、数据源与启动配置及工具策略均通过部署前后比对。工作台HTTP 200，两进程运行目录已核对。安装后release_check通过。

证据：runtime/validation/provider-description-20261108/before.json、after.json及verify.py；不含令牌。部署由scripts/instance_config.py reload执行，备份保存在实例update-backups/config-1794132463415342000。

未请求真实业务数据；66与63未部署。完整业务源、Capstone任务及全量回归不在本次验收范围。此前注册目录两项76工具断言仍待处理，当前101登记工具。
