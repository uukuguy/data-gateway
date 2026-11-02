#!/usr/bin/env python3
"""Generate human reference from successful live MCP acceptance evidence."""
import argparse
import json
from pathlib import Path


def export(evidence, output):
    report=json.loads((evidence/'report.json').read_text())
    if report['status']!='passed':
        raise ValueError('Only passed live acceptance evidence may be exported')
    guide=json.loads((evidence/'guide.json').read_text())
    contracts=json.loads((evidence/'contracts.json').read_text())
    lines=['# 数据网关 MCP 自发现参考（自动生成）','',
        '智能体无需读取本文。连接后通过 `discover_gateway` 发现本连接工具，再以 `describe_gateway_contract` 按需查询工具、概念或 schema。',
        '等价资源：`gateway://guide`、`gateway://contracts/{tool_name}`、`gateway://schemas/{schema_ref}`。',
        '',f"契约版本：`{guide['contract_version']}`；契约修订：`{guide['contract_revision']}`。修订标识描述接口与语义，不是源数据或模型版本。",'',
        '## 执行错误与纠正','',
        '工具执行错误返回 `isError=true` 及结构化 Result。读取 `gaps[].reason/message/scope` 和 `provenance.request_id`；`provenance.agent_guidance.recovery` 描述重试条件，`recovery_actions` 提供可调用的契约查询。未知错误不承诺安全重试。MCP 协议或输入 schema 校验错误仍可能只有 isError 文本。',
        '部分数据与不可用状态保留各自语义；缺数据不能解释为零。下一步建议可选，不代替客户端推理。','',
        '## 当前发布工具','', '| 工具 | 语义概念 |','|---|---|']
    for name,c in sorted(contracts.items()):
        lines.append(f"| `{name}` | {', '.join(c['concepts'])} |")
    lines += ['', '## 机器可读定义', '',
        '同目录验收证据保存 tools.json、contracts.json 和 guide.json，均来自真实 MCP 响应。输出 schema 首先约束 Result 外壳；源表字段由描述工具解析，电气模型载荷有版本化 schema。',
        '验收覆盖确定性客户端的发现与组合调用，不证明任意大模型的推理质量；也不证明远端达梦在线。','']
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_text('\n'.join(lines))


if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--evidence',type=Path,required=True);p.add_argument('--output',type=Path,required=True)
    a=p.parse_args();export(a.evidence,a.output)
