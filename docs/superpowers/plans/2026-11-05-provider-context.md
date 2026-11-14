# Provider上下文与目录辅助层

按当前已授权离线研发范围完成：

- 增加原生总线专属NativeBusContext，只接受总线配置、限额、工具选择及环境身份；不携带DB配置，不构造数据库facade。
- 原生工具契约按execution target匹配，兼容工具改名。注册发布重建执行上下文时保留host管理的总线资源，按各上下文分别更新可见工具映射。
- 原生自描述不声称提供CSV目录或统计，准确编码来自另行授权的目录服务。
- CSV source_access/source_metadata归总线；business/semantic_catalog/region_members/regions归数据库domain。旧模块保持别名身份。
- 红绿测试验证无需达梦凭据、禁止数据库构造仍可发现/取合成量测、重命名热发布复用连接与更新指引。wheel中实际初始化原生MCP目录验证通过。

边界：仅原生发现/量测使用专属上下文。旧CSV、预绑定工具与数据库工具仍有兼容facade及辅助层依赖，不宣称全provider上下文解耦完成。没有访问内网或部署。
