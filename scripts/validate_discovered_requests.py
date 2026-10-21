#!/usr/bin/env python3
"""Validate discovery -> data request -> usable inputs through standard MCP.

This client exercises advertised capabilities; capstone owns natural-language
interpretation, selecting comparison windows and combining the returned inputs.
"""
import argparse
import asyncio
from datetime import datetime
import json
import math
from pathlib import Path

from jsonschema import validate, ValidationError

from validate_gateway import connect


def check_response(query, metadata, response):
    """Assess actual data independently of MCP/schema success and cache status."""
    checks = {}
    data = response.get('data')
    if not isinstance(data, dict):
        return {'data_present': False}
    summary = data if query['resolution'] == 'period' else data.get('summary', {})
    requested = query['statistics']

    def statistics_present(values, quality, start_time, end_time):
        if not isinstance(values, dict):
            return False
        for name in requested:
            if name not in values:
                return False
            value = values[name]
            if value is None and quality.get('valid_points') == 0 and name in {'min', 'max', 'mean', 'sum'}:
                continue
            if name in {'min', 'max'}:
                if not isinstance(value, dict) or type(value.get('value')) not in {int, float} or not math.isfinite(value['value']):
                    return False
                try:
                    stamp = datetime.fromisoformat(value['time'])
                    if not datetime.fromisoformat(start_time) <= stamp < datetime.fromisoformat(end_time):
                        return False
                except (ValueError, TypeError, KeyError):
                    return False
            elif type(value) not in {int, float} or not math.isfinite(value):
                return False
            if name in {'count', 'above_count', 'above_days'} and (type(value) is not int or value < 0):
                return False
        return True

    trace, calc = response.get('provenance') or {}, response.get('calculation') or {}
    checks['requested_fields_present'] = statistics_present(summary, calc, query['start_time'], query['end_time'])
    checks['identity_matches'] = all(trace.get(k) == metadata.get(k) for k in ('data_ref', 'object_name', 'indicator', 'unit', 'origin'))
    checks['window_matches'] = (datetime.fromisoformat(trace['start_time']) == datetime.fromisoformat(query['start_time']) and
                                 datetime.fromisoformat(trace['end_time']) == datetime.fromisoformat(query['end_time']))
    checks['statistics_match'] = set(calc.get('statistics', [])) == set(requested) and calc.get('resolution') == query['resolution']
    checks['input_granularity_matches'] = calc.get('input_step_minutes') == metadata['query_capabilities']['statistics']['input_step_minutes']
    checks['threshold_matches'] = calc.get('threshold') == query.get('threshold')
    checks['source_coverage_complete'] = calc.get('coverage') == 'complete' and calc.get('missing_points') == 0
    if query['resolution'] != 'period':
        points = data.get('points') or []
        cursor = datetime.fromisoformat(query['start_time'])
        ordered = bool(points)
        for point in points:
            left, right = datetime.fromisoformat(point['window_start']), datetime.fromisoformat(point['window_end'])
            ordered &= left == cursor and right > left
            cursor = right
        checks['group_windows_cover_request'] = ordered and cursor == datetime.fromisoformat(query['end_time'])
        checks['group_fields_present'] = all(statistics_present(p.get('statistics'), p.get('calculation') or {}, p['window_start'], p['window_end']) for p in points)
        checks['group_coverage_complete'] = bool(points) and all(p.get('status') == 'ok' for p in points)
    return checks


def assess(query, metadata, response):
    checks = check_response(query, metadata, response)
    status = response['status']
    issues = [key for key, value in checks.items() if not value]
    if status in {'error', 'unavailable'}:
        support = status
    elif issues:
        coverage_only = all('coverage' in issue for issue in issues)
        support = 'partial' if coverage_only and status == 'partial' else 'response_mismatch'
    elif not metadata.get('business_semantics_ready'):
        support = 'semantics_unconfirmed'
    elif status == 'partial':
        support = 'partial'
    elif metadata.get('origin') != 'source':
        support = 'synthetic_only' if metadata.get('origin') == 'synthetic' else 'sample_only'
    else:
        support = 'usable'
    return {'data_ref': query['data_ref'], 'object_name': metadata['object_name'], 'indicator': metadata['indicator'],
            'unit': metadata.get('unit'), 'origin': metadata.get('origin'),
            'business_semantics_ready': metadata.get('business_semantics_ready', False),
            'data_support': support, 'checks': checks, 'gaps': response.get('gaps', []),
            'request_id': (response.get('provenance') or {}).get('request_id')}


def prepare_requests(arguments, candidates, tools):
    """Check application requests against discovered per-indicator capabilities."""
    schema = tools['get_operation_statistics'].inputSchema
    if not isinstance(arguments, dict) or not isinstance(arguments.get('queries'), list):
        raise ValueError('Request file must contain standard MCP arguments with a queries list')
    validate({**arguments, 'queries': []}, schema)
    query_schema = schema['properties']['queries']['items']
    if '$ref' in query_schema:
        target = schema
        for part in query_schema['$ref'].removeprefix('#/').split('/'):
            target = target[part.replace('~1', '/').replace('~0', '~')]
        query_schema = target
    defaults = {name: spec['default'] for name, spec in query_schema['properties'].items() if 'default' in spec}
    metadata_by_ref = {m['data_ref']: m for m in candidates}
    queries, selected, indexes, gaps = [], [], [], []
    for index, raw in enumerate(arguments['queries']):
        def reject(reason, **details):
            gaps.append({'query_index': index, 'query': raw, 'reason': reason, **details})
        try:
            validate({'queries': [raw]}, schema)
        except ValidationError as error:
            reject('invalid_arguments', message=error.message[:250])
            continue
        metadata = metadata_by_ref.get(raw['data_ref'])
        if metadata is None:
            reject('data_ref_not_discovered')
            continue
        capability = (metadata.get('query_capabilities') or {}).get('statistics') or {}
        missing = [key for key in ('tool', 'data_ref', 'statistics', 'resolutions', 'threshold', 'default_statistics') if key not in capability]
        if missing or capability.get('tool') != 'get_operation_statistics':
            reject('query_capability_missing', fields=missing)
            continue
        query = {**defaults, 'statistics': capability['default_statistics'], **raw}
        if capability['data_ref'] != raw['data_ref']:
            reject('capability_identity_mismatch')
            continue
        unsupported = sorted(set(query['statistics']) - set(capability['statistics']))
        if unsupported:
            reject('statistics_not_advertised', statistics=unsupported,
                   explanation=capability.get('unsupported_statistics', {}))
            continue
        if query['resolution'] not in capability['resolutions']:
            reject('resolution_not_advertised')
            continue
        if set(query['statistics']).intersection(capability['threshold']['required_for']) and query['threshold'] is None:
            reject('threshold_required')
            continue
        try:
            start, end = datetime.fromisoformat(query['start_time']), datetime.fromisoformat(query['end_time'])
            if start.utcoffset() is None or end.utcoffset() is None or start >= end:
                raise ValueError('Expected timezone-aware start_time < end_time')
        except (TypeError, ValueError) as error:
            reject('invalid_time_window', message=str(error))
            continue
        queries.append(query)
        selected.append(metadata)
        indexes.append(index)
    return queries, selected, indexes, gaps


async def collect(args, evidence):
    summaries = []
    async with connect(args.gateway_config.resolve(), args.mcp_url) as session:
        tools = {t.name: t for t in (await session.list_tools()).tools}
        evidence['tools'] = [t.model_dump(mode='json', exclude_none=True) for t in tools.values()]
        discovery_args = {'query': args.query, 'kind': 'timeseries'}
        validate(discovery_args, tools['find_operation_data'].inputSchema)
        found = await session.call_tool('find_operation_data', discovery_args)
        validate(found.structuredContent, tools['find_operation_data'].outputSchema)
        evidence['discovery_arguments'] = discovery_args
        evidence['discovery'] = found.structuredContent
        candidates = found.structuredContent.get('data') or []
        if args.object_name:
            candidates = [m for m in candidates if m['object_name'] == args.object_name]
        if args.requests_file:
            requested = json.loads(args.requests_file.read_text(encoding='utf-8'))
        else:
            if not args.start_time or not args.end_time:
                raise ValueError('Supply --requests-file, or both --start-time and --end-time')
            queries = []
            for metadata in candidates:
                capability = (metadata.get('query_capabilities') or {}).get('statistics') or {}
                threshold_stats = (capability.get('threshold') or {}).get('required_for', [])
                query = {'data_ref': metadata['data_ref'], 'start_time': args.start_time, 'end_time': args.end_time,
                         'resolution': args.resolution,
                         'statistics': [name for name in capability.get('statistics', [])
                                        if args.threshold is not None or name not in threshold_stats]}
                if args.threshold is not None:
                    query['threshold'] = args.threshold
                queries.append(query)
            requested = {'queries': queries}
        evidence['requested_arguments'] = requested
        queries, selected, indexes, construction_gaps = prepare_requests(requested, candidates, tools)
        if queries:
            arguments = {**requested, 'queries': queries}
            validate(arguments, tools['get_operation_statistics'].inputSchema)
            returned = await asyncio.wait_for(session.call_tool('get_operation_statistics', arguments), timeout=150)
            response = returned.structuredContent
            validate(response, tools['get_operation_statistics'].outputSchema)
            evidence.update(arguments=arguments, response=response)
            rows = response.get('data') or []
            if response.get('data') is None and response['status'] in {'unavailable', 'error'}:
                construction_gaps.append({'reason': 'batch_rejected', 'gaps': response.get('gaps', [])})
                for index, query, metadata in zip(indexes, queries, selected):
                    summary = assess(query, metadata, response)
                    summary.update(request_index=index, query=query, rejection_scope='batch')
                    summaries.append(summary)
                return evidence, construction_gaps, summaries
            if len(rows) != len(queries):
                raise ValueError('Batch did not return one result per constructed request')
            for index, query, metadata, row in zip(indexes, queries, selected, rows):
                if row['query'] != query:
                    raise ValueError('Returned query identity differs from constructed request')
                summary = assess(query, metadata, row['result'])
                summary.update(request_index=index, query=query)
                summaries.append(summary)
        elif not construction_gaps:
            construction_gaps.append({'reason': 'no_matching_constructible_data'})
    return evidence, construction_gaps, summaries


def report(facts):
    lines = ['# MCP发现与数据请求支撑验证', '',
             '目标：标准MCP发现对象、指标和查询能力后，能否构造合法数据请求，并取得应用可用输入。',
             '校验应用导出的标准MCP请求，或按发现能力生成通用查询；用户意图理解、比较窗口和专题组合由capstone负责。',
             f"请求来源：{facts['request_source']}。", '',
             f"查询条件：{facts['query'] or '全部时序'}；对象筛选：{facts['object_name'] or '未指定（仅验证全部候选，不自动选对象）'}。",
             f"请求构造：{facts['construction_status']}；真实应用数据全部就绪：{facts['real_application_data_ready']}。", '',
             '| 请求序号 | 数据引用 | 指标 | 所需统计/分组 | 单位 | 数据支撑 |', '|---|---|---|---|---|---|']
    for item in facts['requests']:
        query = item['query']
        lines.append(f"| {item['request_index']} | {item['data_ref']} | {item['indicator']} | {','.join(query['statistics'])}/{query['resolution']} | {item['unit'] or '未确认'} | {item['data_support']} |")
    lines += ['', '请求序号对应输入queries中的下标（从0开始）；每项时段与检查详情见facts.json。']
    lines += ['', 'usable表示已确认口径且完整取得实际源数据；synthetic_only/sample_only仅用于验证；',
              'partial、semantics_unconfirmed、unavailable、error分别保留覆盖、语义、缺数据和执行问题。',
              '构造成功不等于有数据，缓存命中不等于业务数据已就绪。数据定义及原始请求/返回见evidence.json。', '',
              '## 缺口', '']
    for item in facts['requests']:
        for missing in item['gaps']:
            lines.append(f"- {item['data_ref']}: {missing['reason']} — {missing.get('message', '')}")
    for item in facts['construction_gaps']:
        lines.append('- ' + json.dumps(item, ensure_ascii=False))
    if facts.get('failure'):
        lines.append('- ' + facts['failure'])
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-config', type=Path, default=Path('config/gateway.example.json'))
    parser.add_argument('--mcp-url')
    parser.add_argument('--query', default='')
    parser.add_argument('--object-name', help='Explicit object scope selected by the application; never infer a national total')
    parser.add_argument('--requests-file', type=Path, help='Standard get_operation_statistics MCP arguments exported by the application')
    parser.add_argument('--start-time')
    parser.add_argument('--end-time')
    parser.add_argument('--resolution', choices=['period', 'hour', 'day', 'month'], default='day')
    parser.add_argument('--threshold', type=float)
    parser.add_argument('--output-dir', type=Path, default=Path('tmp/discovered-requests'))
    args = parser.parse_args()
    facts = {'request_source': 'application_requests' if args.requests_file else 'discovered_capabilities', 'query': args.query, 'object_name': args.object_name, 'requests': [], 'construction_gaps': [], 'failure': None}
    evidence = {}
    try:
        evidence, facts['construction_gaps'], facts['requests'] = asyncio.run(collect(args, evidence))
    except Exception as error:
        facts['failure'] = f'{type(error).__name__}: {str(error)[:500]}'
    original_arguments = evidence.get('requested_arguments')
    original_queries = original_arguments.get('queries') if isinstance(original_arguments, dict) else None
    facts['requested_query_count'] = len(original_queries) if isinstance(original_queries, list) else 0
    facts['executed_query_count'] = len((evidence.get('arguments') or {}).get('queries', []))
    facts['rejected_query_count'] = sum('query_index' in gap for gap in facts['construction_gaps'])
    facts['construction_status'] = 'ready' if facts['requests'] and not facts['construction_gaps'] and not facts['failure'] else 'insufficient'
    facts['real_application_data_ready'] = bool(facts['requests']) and facts['construction_status'] == 'ready' and all(r['data_support'] == 'usable' for r in facts['requests'])
    facts['validation_status'] = ('failed' if facts['failure'] or any(r['data_support'] in {'error', 'response_mismatch'} for r in facts['requests']) else
                                  'passed_with_gaps' if not facts['real_application_data_ready'] else 'passed')
    args.output_dir.mkdir(parents=True, exist_ok=True)
    for name, value in [('facts.json', facts), ('evidence.json', evidence)]:
        (args.output_dir / name).write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    (args.output_dir / 'report.md').write_text(report(facts), encoding='utf-8')
    print(json.dumps({key: facts[key] for key in ('validation_status', 'construction_status', 'real_application_data_ready')}, ensure_ascii=False))
    return 1 if facts['validation_status'] == 'failed' else 0


if __name__ == '__main__':
    raise SystemExit(main())
