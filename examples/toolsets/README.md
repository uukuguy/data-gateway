# 不依赖数据环境的工具集

从仓库根目录运行：

```sh
PYTHONPATH="$PWD/examples/toolsets:$PWD/src" .venv/bin/python -m data_gateway --config examples/toolsets/gateway.json --transport stdio
```

这是一个独立进程，不修改现有实例。发布 4 个平台接口和 `echo_text`。调用参数为 `{"value":"接入验证"}`，结果为 `{"value":"接入验证"}`。

`text-demo.json` 是完整注册定义；`demo_tools.py` 只提供执行函数。将实现安装成 Python 模块后，实例配置引用定义文件即可。网关核心无需增加名称或分类。

把 `toolset_sources` 改为 `[]`，得到不加载任何数据工具集的空网关。默认工具集则通过 `python:data_gateway.grid_toolsets:load` 加载，可以和本例放在同一个列表中；数据环境约束分别校验。

注册约定及 MCP、服务总线接入方法见 [统一注册说明](../../docs/integration/toolset-registration.md)。
