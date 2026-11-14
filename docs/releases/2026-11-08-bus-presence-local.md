# 总线存在与连通性分层

发行0.1.0-20261108-bus-presence-53b6ec16c21a。

Provider status分别返回已配置服务、service_catalog及connectivity；未建目录的discovered_service_count为null，不能解释为无服务。当前status不探源，connectivity为not_checked。服务中文名由provider的接口标签提供；总线显示模型服务总线，原source_id保留。网页即使目录未建成仍显示已配置服务及中文名称。

失败刷新不清空已知目录；测试覆盖无目录时数量未知且配置保留、失败刷新保留旧目录，并验证没有额外探源。服务目录6项、同步11项、页面状态1项通过，内联JavaScript语法检查通过。

本机部署验收以JOURNAL及runtime/validation/bus-presence-20261108为准。未更新66/63，不主动同步真实目录。
