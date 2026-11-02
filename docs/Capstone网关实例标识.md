# Capstone识别网关部署实例

新版本握手initialize返回实例身份扩展：

```json
{
  "serverInfo": {"name": "电网运行数据网关", "version": "网关应用版本"},
  "capabilities": {
    "experimental": {
      "data-gateway/identity": {
        "schema_version": 1,
        "instance_id": "持久化UUID",
        "instance_name": "合成验证",
        "environment": {"id": "synthetic_validation", "label": "合成验证"},
        "data_source": {"label": "合成数据源"},
        "data_environment": "synthetic"
      }
    }
  }
}
```

读取路径：`initialize.result.capabilities.experimental["data-gateway/identity"].instance_id`。这是项目扩展，不是MCP标准内置字段。SDK解析initialize结果后从capabilities.experimental读取。`discover_gateway`的Result中`data.instance`提供相同对象，供未保留握手结果的客户端取得。

## 正式契约：继续使用 v1

`schema_version` 保持 1。握手 `capabilities.experimental["data-gateway/identity"]` 与 `discover_gateway` 返回的 `data.instance` 是同一对象。

v1 必要字段：`schema_version`、`instance_id`、`instance_name`、`offline`、`environment.id`、`environment.label`、`data_source.label`。缺任一字段，按原契约可以拒绝整份实例标识。

`data_environment` 是同一版本上的附加字段，表示该实例选定的数据边界，例如 `historical` 或 `synthetic`。它不替代 `data_source`，也不改变 `schema_version`。旧客户端可以忽略它。

instance_id表示逻辑部署实例，不是会话、数据来源、版本或认证身份。连接重建、重启、升级和地址变更应保持该ID；不同独立部署必须不同。实例ID不能替代认证，也不能单独作为数据缓存键；数据源、授权、数据修订仍须分别绑定。

网关默认在`DATA_GATEWAY_STATE_DIR/instance-id.json`首次创建UUID，持久保存；未指定状态目录时为`runtime/gateway/instance-id.json`。同一状态目录仅属于一个逻辑部署，多个独立实例须分开目录。可以用`DATA_GATEWAY_IDENTITY_PATH`指定持久文件位置，或由部署系统配置`DATA_GATEWAY_INSTANCE_ID`（合法UUID）。优先级：显式ID → 显式文件 → 状态目录默认文件。

升级保留身份文件；克隆为另一独立部署须配置新身份，不复制原ID。身份文件损坏启动失败，不静默生成新ID。多副本若属于同一逻辑部署使用相同显式ID；副本进程追踪另行处理。

合成验证实例使用`runtime/connections/synthetic-local.instance.json`，与每次生成的fixture/state目录分开。现有服务尚未升级时可能不返回该扩展，Capstone应标记“实例身份未提供”，不根据名称、版本或URL假造实例ID。

`serverInfo.version`已改为data-gateway应用包版本；以前的1.30.0来自MCP SDK默认值。版本、源码指纹和实例ID是不同信息，不能互相替代。本次不修改工具名称或输入输出Schema。

展示时直接使用`instance_name`，其值与工作台`/api/config.environment.label`来自同一函数；数据源标签`data_source.label`与工作台能力总览中的后端名称一致。不要解析名称识别实例，仍按UUID匹配。环境名称可变，改名不改变ID。

实例名统一为四字：本机研发、本机联调、合成验证、内网联调、离线验证。离线状态通过`offline`单独返回，工作台显示独立“离线”标签；数据源名称仍在`data_source.label`中，不拼入实例名。

## 当前Capstone联调入口（已验收）

本机联调`http://127.0.0.1:18001/mcp`，容器入口`http://host.docker.internal:18001/mcp`，已发布最小实例标识补丁`20261028-instance-identity`。

- instance_name：本机联调
- instance_id：3db5bb96-2c27-4d97-8584-346bc4a18656
- data_source.label：SQLite 数据库后端
- 原地址、认证、SQLite配置及55项工具Schema保持不变。

从capstone-api-1容器实际初始化、55工具发现及身份读取通过。Capstone重新建立MCP连接即可从握手获得字段，也可立即调用discover_gateway读取。

本机研发 `http://127.0.0.1:18003/mcp` 已按上述 v1 必要字段恢复，并附加 `data_environment`。2026-10-30 重启后的握手为：实例 `9afa2e62-3914-47a9-aa71-c6e13be743d9`，名称“本机研发”，`data_source.label` 为“SQLite 数据库后端”，`data_environment` 为 `historical`。需重新连接后才替换旧会话里的身份。
