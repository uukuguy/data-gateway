# 工作台provider与工具集显示修正

本机已部署 `0.1.0-20261106-provider-visibility-d3085246016d`，工作台地址不变：http://127.0.0.1:18787/ 。

修复管理目录按连接配置过滤的错误：所有已注册provider下的全部工具集始终显示，开通/停用、上线/下线均不隐藏。bus现在显示六组28工具，下线时全部灰底；分别标明已登记、已发布及连接未配置。

开通与上线反馈按实际发布状态生成，不再错误承诺“刷新即可调用”。进入验证改为按缺失定义加载，修复已开通但provider下线时没有表单，以及单工具验证入口的未定义变量。

provider上下线及工具集开通/停用保持两层独立选择。工作台完整展示不扩大外部客户端发布范围；本机仍57个对外工具，原配置、身份、凭据和provider开关未改，无全量缓存重建，未部署内网。

验证：常用Make入口10组150项通过，安装包MCP48次调用通过。隔离候选浏览器完成六卡片可见/全灰、工具集停用与开通保留、provider上下线保留、实际零发布反馈及下线工具表单验证，无页面JS异常；正式本机浏览器只读复核bus六卡片。脚本语法及定向diff检查通过。

wheel SHA256：`d3085246016d47d3d42b8073d407219564fe27c6820057a73cb530da4235c726`。证据runtime/validation/provider-visibility-20261106/，截图output/playwright/provider-visibility-main.png。恢复点保存在runtime/integration/service/update-backups/20261106-provider-visibility-d3085246016d/。

语义依据：[工作台管理目录与发布状态](../architecture/工作台管理目录与发布状态.md)。
