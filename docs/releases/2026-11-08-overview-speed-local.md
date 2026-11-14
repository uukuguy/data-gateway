# 本机总览读取优化

发行：0.1.0-20261108-overview-speed-ccc69f0dbd22；冻结目录runtime/integration/releases/20261108-overview-speed。

根因：页面返回重新加载，发现和管理目录串行，管理generation每次验证全部注册契约。现按runtime身份及policy指纹缓存generation，发布生成新runtime或策略变化即失效；前端并行读取发现和管理目录，不缓存旧启停状态。

修复前发现0.464秒、目录1.420秒。上线后发现0.385–0.416秒，目录首次1.460秒、后续0.010–0.011秒。首次冷加载仍需构建版本。数据为本机HTTP实测，不含浏览器绘制时间。

缓存失效及注册管理5项测试通过，内联JS语法检查通过。实际MCP47公开工具、自描述、身份凭据配置策略比对通过，工作台200且返回新代码。无生产源数据请求；66/63未更新。

证据：runtime/validation/overview-speed-20261108/{before,after,timings}.json。
