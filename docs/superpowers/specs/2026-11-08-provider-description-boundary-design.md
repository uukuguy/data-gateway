# Provider 自描述边界

用户已确认：网关公共自描述稳定且不依赖 provider；客户端读取公共说明加当前可见 provider 的说明。bus、达梦数据库及以后新增 provider 均遵守。

采用注册声明组合，而非网关按 provider ID 分支或拼接全部业务指导。Provider 源目录保存 self_description.json，默认注册契约携带 metadata.self_description。网关只负责校验、授权过滤、组合和版本更新。未知说明保持缺失；业务工具层级和主扩展关系显式声明。旧注册可读，不自动补造说明。

标准发现及渐进目录返回 provider 声明。握手仅声明公共发现与版本规则。说明变化必须使契约及渐进发布版本失效。默认注册与 provider 源声明由测试核对。业务工具 Schema 和查询权限不变。

验证包括零、单、多 provider、隐藏后的移除、未知 provider 不继承业务语义、说明变化及注册一致性。不部署、不查询真实源。
