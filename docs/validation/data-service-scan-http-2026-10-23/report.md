# 数据服务事实扫描

扫描时间：2026-10-23T08:35:37.558920+00:00；状态：passed_with_gaps。

提供者方法数：52；MCP方法数：52；对齐：True。

## 同步动作

```json
{
  "enabled": true,
  "status": "synchronized",
  "mode": "scanned_manifest",
  "path": "/Users/sujiangwen/sandbox/LLM/speechless.ai/SGAI/data-gateway/.cache/epri-service-discovery.json",
  "service_count": 4,
  "method_count": 52
}
```

## 方法差异

```json
{
  "aligned": true,
  "provider_methods": 52,
  "mcp_methods": 52,
  "missing_in_mcp": [],
  "extra_in_mcp": [],
  "contract_gaps": [],
  "business_data_verified": false
}
```

## 元数据对齐

```json
{
  "aligned": true,
  "missing_in_mcp": [],
  "extra_in_mcp": [],
  "differences": [],
  "scope": "仅配置接入的元数据；不声明完整平台目录"
}
```

## 样本调用

| 样本 | 返回状态 | 源访问 | 返回记录 |
|---|---|---|---|
| grid-raw | partial | succeeded | 4 |
| grid-features | partial | succeeded | 1 |
| grid-frequency | partial | succeeded | 60 |

## 局限与错误

服务方法对齐、元数据目录覆盖与样本数据可得性为独立事实；一次扫描不证明所有键或时段有数据。

元数据表及字段见facts.json的metadata，未接入表不推断为源平台无数据。样本记录不等于有效业务指标数。

原始MCP请求/回应：mcp-trace.jsonl；完整独立源观察、schema、差异与样本：facts.json。
