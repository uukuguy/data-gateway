#!/usr/bin/env python3
"""Exercise MCP as an external client; export test artifacts for capstone."""
import argparse
import asyncio
from datetime import datetime, timezone
from html import escape
import json
import math
from pathlib import Path
import time

from jsonschema import validate, ValidationError


from data_gateway.client import connect


def series_svg(response, metadata, statistics):
    points = (response.get('data') or {}).get('points', [])
    valid = [p for p in points if p.get('valid') and p.get('value') is not None]
    title = escape(f"{metadata.get('indicator', '未知指标')} / {metadata.get('origin', 'unknown')}")
    unit = escape(metadata.get('unit') or '单位未确认')
    body = [f'<text x="65" y="30" font-size="18">{title}（{unit}）</text>']
    if valid:
        stamps = [datetime.fromisoformat(p['time']).timestamp() for p in valid]
        lo, hi = min(p['value'] for p in valid), max(p['value'] for p in valid)
        span = hi - lo or 1
        xspan = max(stamps[-1] - stamps[0], 1)
        path, previous = [], None
        step = (response.get('calculation') or {}).get('input_step_minutes', 1) * 60
        for point in points:
            if not point.get('valid') or point.get('value') is None:
                previous = None
                continue
            stamp = datetime.fromisoformat(point['time']).timestamp()
            x, y = 65 + 750 * (stamp - stamps[0]) / xspan, 250 - 190 * (point['value'] - lo) / span
            command = 'M' if previous is None or stamp - previous > step * 1.01 else 'L'
            path.append(f'{command}{x:.2f},{y:.2f}')
            previous = stamp
        body += ['<path d="M65,55 V250 H820" fill="none" stroke="#777"/>',
                 f'<path d="{" ".join(path)}" fill="none" stroke="#087f8c" stroke-width="2"/>',
                 f'<text x="5" y="65">{hi:.3f}</text><text x="5" y="250">{lo:.3f}</text>',
                 f'<text x="65" y="275">{escape(valid[0]["time"])}</text>',
                 f'<text x="815" y="275" text-anchor="end">{escape(valid[-1]["time"])}</text>']
    else:
        body.append('<text x="65" y="160">无有效点；请查看状态和缺口</text>')
    raw_step = (response.get('calculation') or {}).get('input_step_minutes', '?')
    stat_step = (statistics.get('calculation') or {}).get('input_step_minutes', '?')
    body.append(f'<text x="65" y="308" font-size="12">展示步长：{raw_step}分钟；统计输入：{stat_step}分钟；仅用于网关联调验证</text>')
    return '<svg xmlns="http://www.w3.org/2000/svg" width="880" height="330" viewBox="0 0 880 330"><rect width="880" height="330" fill="white"/><g font-family="sans-serif" fill="#222">' + ''.join(body) + '</g></svg>\n'


async def collect(scenario, config, url):
    calls, schemas = [], []
    async with connect(config, url) as session:
        listing = await session.list_tools()
        schemas = [tool.model_dump(mode='json', exclude_none=True) for tool in listing.tools]
        tools = {tool.name: tool for tool in listing.tools}
        window = {key: scenario[key] for key in ('data_ref', 'start_time', 'end_time')}
        object_name = scenario['object_name']
        plan = [
            ('discovery', 'find_operation_data', {'query': scenario['data_ref']}),
            ('series', 'get_operation_series', window),
            ('daily_max', 'get_operation_statistics', {'queries': [{**window, 'resolution': 'day', 'statistics': ['max']}]}),
            ('statistics', 'get_operation_statistics', {'queries': [{**window, 'statistics': ['min', 'max', 'mean', 'count']}]}),
            ('records', 'query_operation_records', {'object_name': object_name, 'record_type': scenario.get('record_type', 'fault'),
                'start_time': scenario['start_time'], 'end_time': scenario['end_time']}),
            ('snapshot', 'get_network_snapshot', {'object_name': object_name, 'at_time': scenario['start_time']}),
            ('documents', 'search_operation_documents', {'query': scenario.get('document_query', '电网'), 'object_name': object_name})]
        if scenario.get('statistics_queries'):
            arguments = {'queries': scenario['statistics_queries']}
            plan += [('analysis_batch', 'get_operation_statistics', arguments),
                     ('analysis_batch_repeated', 'get_operation_statistics', arguments)]
        for name, tool, arguments in plan:
            started = time.monotonic()
            entry = {'id': name, 'tool': tool, 'arguments': arguments, 'input_schema_valid': False, 'output_schema_valid': False}
            try:
                definition = tools[tool]
                validate(arguments, definition.inputSchema)
                entry['input_schema_valid'] = True
                returned = await asyncio.wait_for(session.call_tool(tool, arguments), timeout=30)
                entry['mcp_is_error'] = returned.isError
                response = returned.structuredContent
                if response is None:
                    raise ValueError('Tool did not return structuredContent')
                entry['response'] = response
                if definition.outputSchema is None:
                    raise ValueError('Tool did not publish outputSchema')
                validate(response, definition.outputSchema)
                entry['output_schema_valid'] = True
            except (ValidationError, ValueError, KeyError, TimeoutError) as error:
                entry['failure'] = f'{type(error).__name__}: {str(error)[:250]}'
                entry.setdefault('response', {'status': 'error', 'data': None, 'gaps': [{'reason': 'validation_failed'}]})
            entry['elapsed_ms'] = round((time.monotonic() - started) * 1000, 2)
            calls.append(entry)
    return calls, schemas


def first_statistic(response):
    return (response.get('data') or [{}])[0].get('result', {})


def summarize(scenario, calls, failure):
    responses = {c['id']: c['response'] for c in calls}
    metadata = next((d for d in responses.get('discovery', {}).get('data') or [] if d.get('data_ref') == scenario['data_ref']), {})
    series = responses.get('series', {})
    statistics = first_statistic(responses.get('statistics', {}))
    stats = statistics.get('data')
    values = [p['value'] for p in (series.get('data') or {}).get('points', []) if p.get('valid') and p.get('value') is not None]
    checks = {'input_schemas': bool(calls) and all(c['input_schema_valid'] for c in calls),
              'output_schemas': bool(calls) and all(c['output_schema_valid'] for c in calls),
              'statistics_within_series_range': None}
    if values and stats and stats.get('max') is not None and stats.get('min') is not None:
        # Stats can use a finer source table than the display series.
        checks['statistics_within_series_range'] = (stats['max']['value'] >= max(values) and stats['min']['value'] <= min(values)
                                                      and stats['count'] >= len(values))
        series_calc, stats_calc = series.get('calculation') or {}, statistics.get('calculation') or {}
        if len(values) == stats['count'] and series_calc.get('input_step_minutes') == stats_calc.get('input_step_minutes'):
            checks['mean_matches_series'] = math.isclose(stats['mean'], math.fsum(values) / len(values), rel_tol=1e-9, abs_tol=1e-9)
    failed = bool(failure) or any(c.get('failure') or c.get('mcp_is_error') or c['response']['status'] == 'error' for c in calls) or any(v is False for v in checks.values())
    status = 'failed' if failed else 'passed_with_gaps' if any(c['response']['status'] != 'ok' for c in calls) else 'passed'
    facts = {'artifact_version': 1, 'purpose': 'gateway_validation_for_capstone', 'generated_at': datetime.now(timezone.utc).isoformat(),
             'scenario': {k: v for k, v in scenario.items() if k != 'gateway_config'}, 'pipeline_status': status,
             'data_path_validated': bool(values and stats and stats.get('count') and not failed),
             'semantics_confirmed': metadata.get('semantics_confirmed', False), 'unit': metadata.get('unit'),
             'origins': sorted({metadata['origin']} if metadata.get('origin') else set()),
             'statistics': stats, 'checks': checks, 'tool_statuses': {name: r['status'] for name, r in responses.items()},
             'evidence_file': 'evidence.json', 'failure': failure,
             'batch_statistics': responses.get('analysis_batch', {}).get('data'),
             'batch_cache_hits': [(r['result'].get('calculation') or {}).get('cache_hit', False)
                                  for r in responses.get('analysis_batch_repeated', {}).get('data') or []]}
    return facts, metadata, responses


def render_report(facts, calls):
    scenario = facts['scenario']
    lines = ['# 数据网关 MCP 联调验证', '', scenario['label'], '',
             f"状态：**{facts['pipeline_status']}**；有样本的数据链路已验证：{facts['data_path_validated']}。", '',
             '本报告仅为网关测试产物。正式专题计算、智能体编排与报告由 **capstone** 项目负责。', '',
             f"数据引用：`{scenario['data_ref']}`；窗口：{scenario['start_time']} 至 {scenario['end_time']}（右端不包含）。", '',
             f"来源：{', '.join(facts['origins']) or 'unknown'}；元数据已确认：{facts['semantics_confirmed']}；单位：{facts['unit'] or '未知'}。", '',
             '## 工具与契约检查', '', '| 调用 | 工具 | 状态 | 输入/输出schema | 网关请求标识 |', '|---|---|---|---|---|']
    for call in calls:
        response = call['response']
        request_id = response.get('provenance', {}).get('request_id', '无')
        lines.append(f"| {call['id']} | {call['tool']} | {response['status']} | {call['input_schema_valid']}/{call['output_schema_valid']} | {request_id} |")
    lines += ['', '## 技术指标统计', '', '以下值使用源量测名称和单位；未知语义不改写为真实负荷或电量结论。', '',
              '```json', json.dumps(facts['statistics'], ensure_ascii=False, indent=2), '```', '',
              '![源数据展示序列](series.svg)', '', '## 批量统计与缓存复用', '',
              '重复批次各子查询cache_hit：' + json.dumps(facts['batch_cache_hits']) + '。', '',
              '缺数据子项不缓存；真实批次返回详见evidence.json的analysis_batch。', '',
              '## 缺口与执行错误', '']
    for call in calls:
        response = call['response']
        details = [(call['id'], response)]
        if call['tool'] == 'get_operation_statistics':
            details += [(call['id'] + '/' + str(i), row['result']) for i, row in enumerate(response.get('data') or [])]
        for name, item in details:
            for gap in item.get('gaps', []):
                lines.append(f"- {name}: {gap['reason']} — {gap.get('message', '')}")
        if call.get('failure'):
            lines.append(f"- {call['id']}: {call['failure']}")
    if facts['failure']:
        lines.append('- 客户端执行失败：' + facts['failure'])
    lines += ['', '## capstone 对接文件', '',
              '- [结构化测试事实](facts.json)：状态、统计和一致性检查，非正式专题事实模型。',
              '- [原始MCP请求与响应](evidence.json)：可重放arguments及来源request_id。',
              '- [实际工具schema](mcp-tools.json)：客户端初始化后发现的六个工具。', '',
              'passed表示验证驱动完成且检查通过；passed_with_gaps表示契约有效但存在部分/无数据。两者均不等于正式业务验收。', '']
    return '\n'.join(lines)


async def run(args):
    scenario_path = args.scenario.resolve()
    scenario = json.loads(scenario_path.read_text(encoding='utf-8'))
    config = args.gateway_config.resolve() if args.gateway_config else (scenario_path.parent / scenario.get('gateway_config', '')).resolve()
    calls, schemas, failure = [], [], None
    try:
        calls, schemas = await collect(scenario, config, args.mcp_url)
    except Exception as error:
        failure = f'{type(error).__name__}: MCP connection/execution did not complete'
    facts, metadata, responses = summarize(scenario, calls, failure)
    args.output_dir.mkdir(parents=True, exist_ok=True)
    artifacts = {'facts.json': facts, 'evidence.json': {'scenario': facts['scenario'], 'calls': calls}, 'mcp-tools.json': schemas}
    for name, value in artifacts.items():
        (args.output_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    (args.output_dir / 'series.svg').write_text(series_svg(responses.get('series', {}), metadata, first_statistic(responses.get('statistics', {}))), encoding='utf-8')
    (args.output_dir / 'report.md').write_text(render_report(facts, calls), encoding='utf-8')
    print(json.dumps({'pipeline_status': facts['pipeline_status'], 'data_path_validated': facts['data_path_validated'],
                      'output_dir': str(args.output_dir.resolve())}, ensure_ascii=False))
    return 1 if facts['pipeline_status'] == 'failed' else 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--scenario', type=Path, default=Path('examples/validation/synthetic.json'))
    parser.add_argument('--output-dir', type=Path, default=Path('tmp/validation'))
    parser.add_argument('--gateway-config', type=Path, help='Override the stdio gateway configuration for testing')
    parser.add_argument('--mcp-url', help='Use an existing Streamable HTTP MCP instead of launching stdio')
    return asyncio.run(run(parser.parse_args()))


if __name__ == '__main__':
    raise SystemExit(main())
