# 默认网络服务验收（2026-10-25）

271项回归通过（24.758秒），含新网络启动器令牌复用/文件权限/对外主机验证、工作台内部/外部URL配置测试。

[HTTP结果](report.json)：以真实局域网IP192.168.8.3访问18001/mcp，未认证401，认证后发现51工具；按北京电网发电指标查询5个真实采样点，首点6061.34 MW；经局域网工作台18787代理同一HTTP服务返回完全相同采样。无远端达梦请求，未从另一台实体主机验证。

[浏览器结果](browser.json)：实际HTTP模式显示对外MCP地址，非安全LAN HTTP页面复制回退也成功，375宽度无页面溢出，零脚本异常。[页面](workbench.png)。

两个服务均通过lsof确认监听所有接口（*:18001、*:18787），stdio只保留显式研发路径。认证头未写入验收报告或页面；连接文件runtime/network-gateway/connection.json为0600。

复验：uv run python scripts/validate_network_gateway.py。
