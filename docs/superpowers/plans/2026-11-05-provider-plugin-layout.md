# 总线 provider 插件目录迁移

边界：按用户确认，provider依赖网关运行，独立MCP仍在services/。本轮离线迁移总线核心，保留部署与现有连接；不建设独立总线MCP。

1. 在providers/epri-service-bus/tests增加迁移回归：网关旧导入与插件对象相同；原生调用与旧契约保持；包构建包含插件。先观察失败。
2. 将measurement、measurement_api、service_manifest及service_bus/operations实现迁到插件src/epri_service_bus；依赖使用显式data_gateway导入。旧路径仅重导出，契约绑定入口保持。
3. 主项目wheel/sdist包含插件，Docker构建复制插件源码，发布指纹包含插件代码；不新增独立运行入口或伪独立包。
4. 插件Makefile提供help/install/test/check/build，build打包包含插件的网关分发。README说明宿主依赖和迁移范围。
5. 运行插件、总线发现/量测/扫描、共存和契约回归，离线构建并检查wheel/sdist。从安装包核对import，更新状态。不执行内网检查或部署。

尚未包括：数据库provider迁移、全部上下文解耦、provider级授权过滤、批量分片增强。不得把本轮目录迁移说成这些能力已完成。

执行结果：步骤1–5完成。迁移测试先失败后通过；47项定向测试及wheel/sdist加载检查通过，无内网访问或部署。边界与剩余事项保持上述范围。
