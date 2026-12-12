"""Local MCP client: discovery and transport are code; decisions belong to the caller."""
import argparse
import asyncio
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import sys
from uuid import uuid4

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.streamable_http import streamable_http_client


@asynccontextmanager
async def connect(config, url=None):
    if url:
        headers = {'Authorization': 'Bearer ' + os.environ['DATA_GATEWAY_TOKEN']} if os.getenv('DATA_GATEWAY_TOKEN') else {}
        async with httpx.AsyncClient(headers=headers, trust_env=False, timeout=150) as client:
            async with streamable_http_client(url, http_client=client) as (reader, writer, _):
                async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=150)) as session:
                    session.gateway_initialize = await session.initialize()
                    yield session
    else:
        params = StdioServerParameters(command=sys.executable, args=['-m', 'data_gateway', '--config', str(Path(config).resolve()), '--transport', 'stdio'])
        async with stdio_client(params) as (reader, writer):
            async with ClientSession(reader, writer, read_timeout_seconds=timedelta(seconds=150)) as session:
                session.gateway_initialize = await session.initialize()
                yield session


class LocalMCPClient:
    def __init__(self, session, trace=None):
        self.session, self.trace = session, Path(trace) if trace else None
        self.session_id, self.sequence = str(uuid4()), 0

    async def request(self, method, params=None):
        params = params or {}
        event = {'session_id': self.session_id, 'sequence': self.sequence,
                 'time': datetime.now(timezone.utc).isoformat(), 'method': method, 'params': params}
        self.sequence += 1
        try:
            if method == 'tools/list':
                returned = await self.session.list_tools(**params)
            elif method == 'tools/call':
                returned = await self.session.call_tool(**params)
            else:
                raise ValueError('Supported methods: tools/list, tools/call')
            result = returned.model_dump(mode='json', exclude_none=True)
            event.update(ok=not result.get('isError', False), result=result)
            return result
        except Exception as error:
            event.update(ok=False, error={'type': type(error).__name__, 'message': str(error)[:1000]})
            raise
        finally:
            if self.trace:
                self.trace.parent.mkdir(parents=True, exist_ok=True)
                with self.trace.open('a', encoding='utf-8') as handle:
                    handle.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + '\n')

    async def discover(self, query='', kind=None):
        listing = await self.request('tools/list')
        tools = list(listing['tools'])
        while listing.get('nextCursor'):
            listing = await self.request('tools/list', {'cursor': listing['nextCursor']})
            tools.extend(listing['tools'])
        names={t['name'] for t in tools}
        capabilities=None
        profile={}
        if 'discover_data_capabilities' in names:
            capabilities=await self.request('tools/call', {'name':'discover_data_capabilities','arguments':{}})
            profile=(capabilities.get('structuredContent') or {}).get('data') or {}
            if isinstance(profile.get('configured_tools'),list):
                names &= set(profile['configured_tools'])
        arguments={}
        if 'discover_object_catalog' in names or ('discover_business_services' in names and 'discover_business_services' not in profile.get('platform_tools', [])):
            catalog_tool='discover_object_catalog' if 'discover_object_catalog' in names else 'discover_business_services'
            name='search_data_catalog' if query and 'search_data_catalog' in names else catalog_tool
            if name=='search_data_catalog':arguments={'query':query}
        elif 'discover_measurement_services' in names:
            name='discover_measurement_services'
        elif 'find_operation_data' in names:
            name='find_operation_data';arguments={'query':query}
            if kind:arguments['kind']=kind
        elif 'discover_data_capabilities' in names:
            name='discover_data_capabilities'
        else:
            raise ValueError('Connected MCP service has no supported gateway discovery entrypoint')
        data = await self.request('tools/call', {'name': name, 'arguments': arguments})
        return {'tools': {'tools': tools}, 'data': data, 'discovery_tool':name,'capabilities':capabilities}



def parse_json(text):
    def reject(value):
        raise ValueError('Non-finite JSON number: ' + value)
    return json.loads(text, parse_constant=reject)


async def run(args):
    failed = False
    async with connect(args.gateway_config, args.mcp_url) as session:
        client = LocalMCPClient(session, args.trace)
        if args.command == 'session':
            while line := await asyncio.to_thread(sys.stdin.readline):
                if not line.strip():
                    continue
                message = None
                try:
                    message = parse_json(line)
                    if not isinstance(message, dict):
                        raise ValueError('Expected an object with method and optional params/id')
                    result = await client.request(message['method'], message.get('params'))
                    response = {'id': message.get('id'), 'ok': not result.get('isError', False), 'result': result}
                except Exception as error:
                    response = {'id': message.get('id') if isinstance(message, dict) else None, 'ok': False,
                                'error': {'type': type(error).__name__, 'message': str(error)[:1000]}}
                failed |= not response['ok']
                print(json.dumps(response, ensure_ascii=False, allow_nan=False), flush=True)
        else:
            if args.command == 'discover':
                result = await client.discover(args.query, args.kind)
                failed = result['data'].get('isError', False)
            else:
                arguments = parse_json(args.arguments_file.read_text(encoding='utf-8')) if args.arguments_file else parse_json(args.arguments)
                result = await client.request('tools/call', {'name': args.tool, 'arguments': arguments})
                failed = result.get('isError', False)
            rendered = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False) + '\n'
            if args.output:
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_text(rendered, encoding='utf-8')
            print(rendered, end='')
    return int(failed)


def load_requirements(args, task=None):
    import hashlib
    from .task_requirements import merge, resolve_requirements
    task = task or {}
    name = args.preset or task.get('preset')
    preset, metadata = {}, {}
    if name:
        path = Path(name)
        if not path.exists():
            path = Path('config/task-presets') / (name if str(name).endswith('.json') else str(name)+'.json')
        raw = path.read_bytes()
        preset = parse_json(raw.decode('utf-8'))
        metadata['preset'] = {'path': str(path), 'sha256': hashlib.sha256(raw).hexdigest()}
    temporary = task.get('requirements', {})
    if args.requirements:
        temporary = merge(temporary, parse_json(args.requirements.read_text(encoding='utf-8')))
        metadata['requirements_file'] = str(args.requirements)
    metadata['overrides'] = args.overrides
    return resolve_requirements(preset, temporary, args.overrides), metadata


def requirement_arguments(parser):
    parser.add_argument('--preset', help='Preset name or JSON file path')
    parser.add_argument('--requirements', type=Path, help='Temporary requirement JSON overlay')
    parser.add_argument('--set', dest='overrides', action='append', default=[], help='Dotted path=value override; repeatable')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--gateway-config', type=Path, default=Path('config/gateway.example.json'))
    parser.add_argument('--mcp-url', help='Connect to an existing Streamable HTTP MCP endpoint')
    parser.add_argument('--trace', type=Path, help='Append actual MCP requests/responses as JSONL; authentication headers are not recorded')
    parser.add_argument('--output', type=Path, help='Save a one-shot result as JSON')
    commands = parser.add_subparsers(dest='command', required=True)
    discover = commands.add_parser('discover', help='Discover tool schemas and data through MCP')
    discover.add_argument('--query', default='')
    discover.add_argument('--kind', choices=['timeseries', 'records', 'snapshot', 'documents'])
    call = commands.add_parser('call', help='Call a discovered tool with standard MCP arguments')
    call.add_argument('tool')
    arguments = call.add_mutually_exclusive_group()
    arguments.add_argument('--arguments', default='{}', help='JSON tool arguments')
    arguments.add_argument('--arguments-file', type=Path)
    commands.add_parser('session', help='Read tools/list or tools/call commands as JSON lines, one response per line')
    execute = commands.add_parser('run', help='Autonomously analyze a task with a real model and MCP tools')
    execute.add_argument('--question')
    execute.add_argument('--task-file', type=Path, help='JSON with question, optional preset and requirements')
    execute.add_argument('--output-dir', type=Path, required=True)
    execute.add_argument('--model', help='Override GRID_AGENT_LLM_MODEL')
    execute.add_argument('--max-turns', type=int, default=18)
    execute.add_argument('--timeout-seconds', type=float, default=600)
    requirement_arguments(execute)
    req = commands.add_parser('requirements', help='Resolve/save a preset or export a prompt/skill draft without model calls')
    requirement_arguments(req)
    req.add_argument('--save', type=Path)
    req.add_argument('--export', choices=['prompt','skill'])
    req.add_argument('--export-path', type=Path)
    serve = commands.add_parser('serve', help='Open a local task input and run-monitor UI')
    serve.add_argument('--host', default='0.0.0.0', help='Listen address; container deployments use 0.0.0.0')
    serve.add_argument('--stdio', action='store_true', help='Development only: spawn a local stdio gateway instead of HTTP')
    serve.add_argument('--port', type=int, default=8787)
    serve.add_argument('--runs-dir', type=Path, default=Path('tmp/task-runs'))
    serve.add_argument('--presets-dir', type=Path, default=Path('config/task-presets'))
    args = parser.parse_args()
    if args.command == 'session' and args.output:
        parser.error('Use --trace or stdout redirection for session output')
    try:
        if args.command == 'requirements':
            from .task_requirements import export_requirements
            requirements, metadata = load_requirements(args)
            rendered = requirements.model_dump_json(indent=2)
            if args.save:
                args.save.parent.mkdir(parents=True, exist_ok=True)
                args.save.write_text(rendered+'\n', encoding='utf-8')
            if args.export:
                if not args.export_path:
                    raise ValueError('--export-path is required for export')
                export_requirements(requirements,args.export_path,args.export)
            print(rendered)
            return 0
        if args.command == 'serve':
            if args.stdio and args.mcp_url:
                parser.error('--stdio cannot be combined with --mcp-url')
            if not args.stdio:
                args.mcp_url = args.mcp_url or os.getenv('DATA_GATEWAY_MCP_URL','http://127.0.0.1:18001/mcp')
            import uvicorn
            from .task_ui import create_task_app
            uvicorn.run(create_task_app(args.gateway_config,args.mcp_url,args.runs_dir,args.presets_dir),host=args.host,port=args.port)
            return 0
        if args.command == 'run':
            from .agent_runner import run_task
            task = parse_json(args.task_file.read_text(encoding='utf-8')) if args.task_file else {}
            question = args.question or task.get('question')
            if not question or not question.strip():
                raise ValueError('Supply --question or a task file containing question')
            if args.max_turns < 1 or args.timeout_seconds <= 0:
                raise ValueError('max-turns and timeout-seconds must be positive')
            requirements, metadata = load_requirements(args, task)
            # Model construction occurs in the runner so missing credentials also
            # produce a durable failed-run record rather than a pretend report.
            state = asyncio.run(run_task(question,requirements,args.gateway_config,args.output_dir,model_name=args.model,
                mcp_url=args.mcp_url,max_turns=args.max_turns,timeout_seconds=args.timeout_seconds,task_metadata=metadata))
            print(json.dumps(state,ensure_ascii=False))
            return 0 if state['status'] == 'complete' else 1
        return asyncio.run(run(args))
    except Exception as error:
        print(json.dumps({'ok': False, 'error': {'type': type(error).__name__, 'message': str(error)[:1000]}}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
