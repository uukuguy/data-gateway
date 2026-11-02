# 可选分层拓扑视图验收

真实HTTP MCP验证：华北区域总览405厂站、1003条站间源线路，6页完整读取，全部边端点存在且ID无重复。厂站展开、设备详情、默认不分层均通过；另验证选中厂站voltage_min_kv=0，332节点及10条显式关系正常返回。

节点/边独立分页，明确总量和next_*偏移，不将首屏当成完整图。分层是可选展示分组，electrical_equivalence_performed=false，不替代或修改数值模型。显示父子关系通过parent_id表达；未核准的连接不造线。

证据：report.json与station-all-voltage.json。复现：`uv run --extra models python scripts/validate_topology_views.py`。同宿主独立客户端验证，不冒称另一实体机或capstone自主消费完成。
