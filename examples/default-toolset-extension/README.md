# 已安装工具集转为扩展注册

内置工具集和扩展工具集使用同一份注册契约。本示例把随软件安装的 `table_access` 发布到一个没有默认安装项的实例上。工具身份、输入输出、注解和元数据保持不变，只切换执行绑定。

三种绑定：

- `local`：网关进程调用已安装的 `implementation.py`。实例自己配置数据源。
- `mcp`：独立进程暴露同一工具集，网关按契约转接。
- `http`：独立进程提供固定 POST JSON 路径，网关按契约转接。

提供方进程持有数据库。MCP 和 HTTP 方式下，外层网关只保存服务地址和认证变量名，不打开数据库。

导出契约：

```sh
.venv/bin/python examples/default-toolset-extension/export_contract.py --execution local --output /tmp/table-access-local.json
.venv/bin/python examples/default-toolset-extension/export_contract.py --execution mcp --url http://127.0.0.1:18009/mcp --output /tmp/table-access-mcp.json
.venv/bin/python examples/default-toolset-extension/export_contract.py --execution http --url http://127.0.0.1:18019 --output /tmp/table-access-http.json
```

提供方配置只选择这一份已安装契约和它自己的数据库，然后启动：

```sh
.venv/bin/python examples/default-toolset-extension/serve.py --config provider.json --mode mcp --port 18009
.venv/bin/python examples/default-toolset-extension/serve.py --config provider.json --mode http --port 18019
```

远程监听必须设置 `DEFAULT_TOOLSET_TOKEN`。网关契约用 `headers_env` 引用自己的环境变量，不写入令牌。

空实例通过工具集管理导入上述文件。导入后调用 `list_source_tables`，结果与直接加载原安装契约相同。关闭工具集后，调用被拒绝。

不要把本示例启动到 18001、18003 或 18005。那些实例保持不动。

验证：

```sh
.venv/bin/python -m unittest tests.test_default_toolset_extension
```
