#!/usr/bin/env python3
"""Repeatable, offline seasonal-window acceptance through real MCP stdio clients."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import math
import os
from pathlib import Path
import platform
import sqlite3
import sys
import tempfile
import time

from jsonschema import validate
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
START = datetime(2024, 6, 1, tzinfo=timezone(timedelta(hours=8)))
END = START.replace(month=9)


@asynccontextmanager
async def connect(config):
    params = StdioServerParameters(command=sys.executable,
        args=['-m', 'data_gateway', '--config', str(config), '--transport', 'stdio'],
        env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')})
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            tools = {t.name: t for t in (await session.list_tools()).tools}
            yield session, tools['get_operation_statistics']


def fixture(root, step):
    points, stamp = [], START
    while stamp < END:
        day = (stamp.date() - START.date()).days
        minute = stamp.hour * 60 + stamp.minute
        points.append({'time': stamp.isoformat(), 'value': 1000 + (day % 11) * 10 + minute % 60, 'valid': True})
        stamp += timedelta(minutes=step)
    (root / 'points.json').write_text(json.dumps(points), encoding='utf-8')
    datasets = []
    for name, kind, unit in [('load', 'power', 'MW'), ('energy', 'energy', 'MWh')]:
        datasets.append({'id': 'synthetic.' + name, 'object_name': '月度缓存合成电网',
            'indicator': '合成' + name, 'definition': '验证缓存与统计，不代表实际电网',
            'unit': unit, 'value_kind': kind, 'semantics_confirmed': True,
            'origin': 'synthetic', 'backend': 'local', 'path': 'points.json', 'step_minutes': step})
    examples = Path(__import__('data_gateway').__file__).parent / 'assets/toolsets/examples'
    config = {'datasets': datasets, 'toolset_sources': ['python:data_gateway.grid_toolsets:load'] + [str(examples / (name + '.json')) for name in ('catalog', 'series', 'snapshot')]}
    path = root / 'gateway.json'
    path.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
    config['limits'] = {'cache_entries': 1, 'cache_path': '.cache/pressure.sqlite3'}
    pressure = root / 'pressure.json'
    pressure.write_text(json.dumps(config, ensure_ascii=False), encoding='utf-8')
    return points, path, pressure


def query(start='2024-06-01', end='2024-08-01', resolution='month', threshold=1050, energy=False):
    return {'data_ref': 'synthetic.energy' if energy else 'synthetic.load',
            'start_time': start + 'T00:00:00+08:00', 'end_time': end + 'T00:00:00+08:00',
            'statistics': ['sum', 'count', 'mean'] if energy else ['min', 'max', 'mean', 'count', 'above_count', 'above_days'],
            'resolution': resolution, 'threshold': threshold}


def oracle(points, request):
    selected = [p for p in points if request['start_time'] <= p['time'] < request['end_time']]
    values = [p['value'] for p in selected]
    above = [p for p in selected if p['value'] > request['threshold']]
    computed = {'count': len(values), 'sum': math.fsum(values), 'mean': math.fsum(values) / len(values),
                'min': min(selected, key=lambda p: (p['value'], p['time'])),
                'max': min(selected, key=lambda p: (-p['value'], p['time'])),
                'above_count': len(above), 'above_days': len({p['time'][:10] for p in above})}
    for name in ('min', 'max'):
        computed[name] = {k: computed[name][k] for k in ('value', 'time')}
    return {name: computed[name] for name in request['statistics']}


async def run(root, step, calls, checks):
    points, config, pressure = fixture(root, step)

    def check(name, passed, details=None):
        checks.append({'name': name, 'passed': bool(passed), 'details': details})

    async def invoke(connection, name, request, mode='use', expect=None):
        session, tool = connection
        args = {'queries': [request], 'cache_mode': mode}
        validate(args, tool.inputSchema)
        started = time.monotonic()
        returned = await asyncio.wait_for(session.call_tool(tool.name, args), timeout=150)
        outer = returned.structuredContent
        validate(outer, tool.outputSchema)
        response = outer['data'][0]['result']
        entry = {'id': name, 'arguments': args, 'elapsed_ms': round((time.monotonic() - started) * 1000, 2),
                 'result': response}
        calls.append(entry)
        check(name + ':status', not returned.isError and response['status'] == 'ok', response['status'])
        actual = response.get('data') or {}
        summary = actual.get('summary', actual)
        check(name + ':statistics', summary == oracle(points, request))
        # Check every group independently, including unequal and clipped months.
        groups_ok = True
        for group in actual.get('points', []):
            clipped = {**request, 'start_time': group['window_start'], 'end_time': group['window_end']}
            groups_ok &= group['statistics'] == oracle(points, clipped) and group['status'] == 'ok'
        check(name + ':groups', groups_ok)
        cache = (response.get('calculation') or {}).get('cache') or {}
        if expect:
            for key, value in expect.items():
                check(name + ':' + key, cache.get(key) == value, cache.get(key))
        return response

    async with connect(config) as connection:
        await invoke(connection, 'cold', query(end='2024-07-01'), expect={'hit': False, 'fetched_intervals': 1})
        await invoke(connection, 'overlap', query(), expect={'status': 'partial_hit', 'reused_months': 1, 'fetched_intervals': 1})
        await invoke(connection, 'threshold', query('2024-06-15', '2024-07-15', 'hour', 1100),
                     expect={'hit': True, 'fetched_intervals': 0})
        await invoke(connection, 'bypass', query(end='2024-07-01'), mode='bypass', expect={'status': 'bypassed', 'hit': False})
        await invoke(connection, 'after_bypass', query(), expect={'hit': True})
        await invoke(connection, 'refresh', query('2024-07-15', '2024-07-16', 'day'), mode='refresh', expect={'hit': False})
        await invoke(connection, 'post_refresh', query(), expect={'status': 'partial_hit', 'fetched_intervals': 2})
        await invoke(connection, 'summer', query(end='2024-09-01'), expect={'status': 'partial_hit', 'fetched_intervals': 1})
    async with connect(config) as connection:
        await invoke(connection, 'restart', query(end='2024-09-01'), expect={'hit': True, 'fetched_intervals': 0})
        await invoke(connection, 'energy', query(energy=True), expect={'hit': False})
    async with connect(pressure) as connection:
        await invoke(connection, 'pressure_june', query(end='2024-07-01'), expect={'hit': False})
        await invoke(connection, 'pressure_july', query('2024-07-01', '2024-08-01'), expect={'hit': False})
        await invoke(connection, 'pressure_evicted', query(end='2024-07-01'), expect={'hit': False})
    usage = {}
    for name in ('statistics', 'pressure'):
        with sqlite3.connect(root / '.cache' / (name + '.sqlite3')) as db:
            count, size = db.execute('SELECT COUNT(*), COALESCE(SUM(size),0) FROM results').fetchone()
        usage[name] = {'entries': count, 'payload_bytes': size}
        check(name + ':capacity', count <= (1 if name == 'pressure' else 64) and size <= 16777216, usage[name])
    return {'sample_count': len(points), 'step_minutes': step, 'days': 92, 'cache_usage': usage}


def export(output, facts, calls):
    output.mkdir(parents=True, exist_ok=True)
    (output / 'facts.json').write_text(json.dumps(facts, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    (output / 'evidence.json').write_text(json.dumps({'calls': calls}, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    lines = ['# 月度缓存离线验收', '', f"结果：{facts['status']}；合成数据，不代表研发网或全国实际数据。", '',
             f"窗口92天；步长{facts.get('step_minutes', '?')}分钟；源点数{facts.get('sample_count', '?')}。",
             f"环境：{facts['environment']}。耗时仅表示该本机运行，不作为远端性能承诺。", '',
             '| 场景 | 耗时(ms) | 缓存状态 | 补取区间数 |', '|---|---:|---|---:|']
    for entry in calls:
        cache = (entry['result'].get('calculation') or {}).get('cache') or {}
        lines.append(f"| {entry['id']} | {entry['elapsed_ms']} | {cache.get('status')} | {cache.get('fetched_intervals')} |")
    lines += ['', f"检查项：{sum(c['passed'] for c in facts['checks'])}/{len(facts['checks'])}通过。", '',
              '覆盖冷读、跨月补取、小时分组/阈值变更、绕过、刷新后其他窗口失效、整夏、进程重启、电量sum及LRU容量淘汰。',
              '每个期间和每个分组均以独立计算的合成输入核对。月份长短不同，均值按有效样本计算。',
              '输入、配置和SQLite使用临时目录，每次执行隔离，原始输入不写入仓库。', '']
    if facts.get('failure'):
        lines += ['失败：' + facts['failure'], '']
    (output / 'report.md').write_text('\n'.join(lines), encoding='utf-8')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=ROOT / 'tmp/monthly-cache')
    parser.add_argument('--step-minutes', type=int, choices=[1, 5, 15, 60], default=1)
    args = parser.parse_args()
    calls, checks = [], []
    facts = {'origin': 'synthetic', 'real_source_validated': False,
             'environment': platform.platform() + '; Python ' + platform.python_version()}
    try:
        with tempfile.TemporaryDirectory(prefix='gateway-monthly-') as directory:
            facts.update(asyncio.run(run(Path(directory), args.step_minutes, calls, checks)))
    except Exception as error:
        facts['failure'] = f'{type(error).__name__}: {str(error)[:500]}'
    facts.update(status='passed' if checks and all(c['passed'] for c in checks) and 'failure' not in facts else 'failed', checks=checks)
    export(args.output_dir, facts, calls)
    print(json.dumps({'status': facts['status'], 'checks': len(checks), 'output_dir': str(args.output_dir)}, ensure_ascii=False))
    return 0 if facts['status'] == 'passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())
