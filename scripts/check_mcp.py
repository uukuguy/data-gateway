#!/usr/bin/env python3
"""MCP client smoke check, with an explicit source configuration."""
import argparse
import asyncio
import json
from pathlib import Path
import sys

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check(args):
    params = StdioServerParameters(command=sys.executable, args=['-m', 'data_gateway', '--config', str(args.config.resolve()), '--transport', 'stdio'])
    async with stdio_client(params) as (reader, writer):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            listing = await session.list_tools()
            results = {'tools': [tool.name for tool in listing.tools]}
            window = {'data_ref': args.data_ref, 'start_time': args.start, 'end_time': args.end}
            calls = [('discovery', 'find_operation_data', {'query': args.data_ref}),
                     ('series', 'get_operation_series', window),
                     ('statistics', 'get_operation_statistics', {'queries': [{**window, 'statistics': ['max', 'min', 'mean', 'count']}]})]
            for name, tool, query in calls:
                response = await session.call_tool(tool, query)
                results[name] = response.structuredContent or {'mcp_error': response.model_dump(mode='json')}
    text = json.dumps(results, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding='utf-8')
    print(text, end='')
    return 0 if all(results[key].get('status') in {'ok', 'partial'} for key in ('discovery', 'series', 'statistics')) else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, default=Path('examples/synthetic/gateway.json'))
    parser.add_argument('--data-ref', default='demo.load')
    parser.add_argument('--start', default='2024-07-01T00:00:00+08:00')
    parser.add_argument('--end', default='2024-07-03T00:00:00+08:00')
    parser.add_argument('--output', type=Path)
    return asyncio.run(check(parser.parse_args()))


if __name__ == '__main__':
    raise SystemExit(main())
