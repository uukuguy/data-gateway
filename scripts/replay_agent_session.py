#!/usr/bin/env python3
"""Replay a recorded agent decision through the local MCP client, without an LLM."""
import argparse
import asyncio
import json
from pathlib import Path
import shutil
import subprocess
import sys

from data_gateway.client import LocalMCPClient, connect
from build_agent_fixture import build

ROOT = Path(__file__).resolve().parents[1]


async def replay(output, plan):
    output.mkdir(parents=True, exist_ok=True)
    fixture = output / '.fixture'
    build(fixture)
    for name in ('source-requests.json', 'analysis-requests.json', 'threshold-requests.json', 'raw-requests.jsonl', 'decisions.json', 'threshold-basis.json', 'chart-requests.json'):
        shutil.copyfile(plan / name, output / name)
    def read(name):
        return json.loads((output / name).read_text(encoding='utf-8'))
    def save(name, value):
        (output / name).write_text(json.dumps(value, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    source_config = json.loads((ROOT / 'config/gateway.example.json').read_text())
    source_config['toolset_sources'] = ['python:data_gateway.grid_toolsets:load'] + [str(ROOT / 'src/data_gateway/assets/toolsets/examples' / ('local_' + name + '.json')) for name in ('catalog', 'series', 'snapshot')]
    source_path = fixture / 'source-gateway.json'
    source_path.write_text(json.dumps(source_config, ensure_ascii=False))
    async with connect(source_path) as session:
        client = LocalMCPClient(session, output / 'source-trace.jsonl')
        save('source-discovery.json', await client.discover('用电'))
        save('source-results.json', await client.request('tools/call', {'name': 'get_operation_statistics', 'arguments': read('source-requests.json')}))
    async with connect(fixture / 'gateway.json') as session:
        client = LocalMCPClient(session, output / 'synthetic-trace.jsonl')
        save('synthetic-discovery.json', await client.discover(kind='timeseries'))
        analyzed = await client.request('tools/call', {'name': 'get_operation_statistics', 'arguments': read('analysis-requests.json')})
        save('analysis-results.json', analyzed)
        baseline = analyzed['structuredContent']['data'][1]['result']
        threshold_args = read('threshold-requests.json')
        if threshold_args['queries'][0]['threshold'] != baseline['data']['max']['value']:
            raise ValueError('Recorded threshold no longer matches the baseline; agent must review the plan')
        basis = read('threshold-basis.json')
        basis['source_request_id'] = baseline['provenance']['request_id']
        save('threshold-basis.json', basis)
        save('threshold-results.json', await client.request('tools/call', {'name': 'get_operation_statistics', 'arguments': threshold_args}))
        save('chart-results.json', await client.request('tools/call', {'name': 'get_operation_statistics', 'arguments': read('chart-requests.json')}))
        with (output / 'raw-session-results.jsonl').open('w', encoding='utf-8') as handle:
            for line in (output / 'raw-requests.jsonl').read_text(encoding='utf-8').splitlines():
                command = json.loads(line)
                result = await client.request(command['method'], command.get('params'))
                handle.write(json.dumps({'id': command['id'], 'ok': not result.get('isError', False), 'result': result}, ensure_ascii=False) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output-dir', type=Path, default=Path('tmp/agent-replay'))
    parser.add_argument('--plan-dir', type=Path, default=ROOT / 'docs/validation/agent-demand-session')
    args = parser.parse_args()
    if args.output_dir.resolve() == args.plan_dir.resolve():
        parser.error('Replay output must differ from the original agent decision record')
    asyncio.run(replay(args.output_dir, args.plan_dir))
    return subprocess.run([sys.executable, str(ROOT / 'scripts/analyze_agent_session.py'),
                           '--evidence-dir', str(args.output_dir), '--output-dir', str(args.output_dir)]).returncode


if __name__ == '__main__':
    raise SystemExit(main())
