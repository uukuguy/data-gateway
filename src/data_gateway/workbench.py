"""Manual validation through standard MCP, with durable request/response evidence."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import time

from jsonschema import validate, ValidationError

from .client import connect, LocalMCPClient


def timestamp():
    return datetime.now(timezone.utc).isoformat()


def write_json(path, value):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(path.suffix + '.tmp')
    temporary.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + '\n', encoding='utf-8')
    temporary.replace(path)


def gateway_handshake(session):
    """Describe only facts returned by this session's initialize response."""
    initialized = getattr(session, 'gateway_initialize', None)
    if hasattr(initialized, 'model_dump'):
        initialized = initialized.model_dump(mode='json', by_alias=True, exclude_none=True)
    initialized = initialized if isinstance(initialized, dict) else {}
    def mapping(value):
        return value if isinstance(value, dict) else {}
    capabilities = mapping(initialized.get('capabilities'))
    experimental = mapping(capabilities.get('experimental'))
    identity = mapping(experimental.get('data-gateway/identity'))
    discovery = mapping(experimental.get('data-gateway/progressive-discovery'))
    server = mapping(initialized.get('serverInfo'))
    def present(value):
        return value if isinstance(value, str) and value else None
    return {'status': 'observed' if initialized else 'unknown',
            'server_name': present(server.get('name')), 'server_version': present(server.get('version')),
            'instance_id': present(identity.get('instance_id')), 'instance_name': present(identity.get('instance_name')),
            'source_sha256': present(identity.get('source_sha256')),
            'publication_revision': present(discovery.get('publication_revision')),
            'access_view_id': present(discovery.get('access_view_id')),
            'dictionary_revision': present(discovery.get('dictionary_revision')),
            'views_revision': present(discovery.get('views_revision'))}


async def discover(config, url, query='', refresh=False):
    async with connect(config, url) as session:
        client = LocalMCPClient(session)
        result = await client.discover(query)
        names = {t['name'] for t in result['tools']['tools']}
        source_tables = await client.request('tools/call', {'name':'list_source_tables','arguments':{'refresh':refresh}}) if 'list_source_tables' in names else None
        capabilities=result.get('capabilities')
        if capabilities is None and 'discover_data_capabilities' in names:
            capabilities=await client.request('tools/call',{'name':'discover_data_capabilities','arguments':{}})
        return {'target_gateway': gateway_handshake(session), 'capabilities':capabilities.get('structuredContent') if capabilities else None, 'discovery_tool':result.get('discovery_tool'), 'tools': result['tools']['tools'], 'source_tables': source_tables.get('structuredContent') if source_tables else None, 'data': result['data'].get('structuredContent'),
                'isError': result['data'].get('isError', False)}


async def manual_call(config, url, directory, tool, arguments):
    async with connect(config, url) as session:
        listing = await session.list_tools()
        schemas = {item.name: item for item in listing.tools}
        while listing.nextCursor:
            listing = await session.list_tools(cursor=listing.nextCursor)
            schemas.update({item.name: item for item in listing.tools})
    if tool not in schemas:
        raise ValueError('当前后端未发布此工具，请刷新能力并选择当前模式提供的入口')
    schema = schemas[tool].inputSchema
    try:
        validate(arguments, schema)
    except ValidationError as error:
        raise ValueError('工具参数不符合schema：' + error.message) from error
    unknown = arguments.keys() - schema.get('properties', {}).keys()
    if unknown and schema.get('additionalProperties') is not True:
        raise ValueError('未知工具参数：' + ', '.join(sorted(unknown)))
    async with connect(config, url) as session:
        directory = Path(directory)
        directory.mkdir(parents=True, exist_ok=False)
        state = {'id': directory.name, 'kind': 'manual_mcp', 'status': 'running',
                 'question': tool, 'started_at': timestamp(), 'tool': tool}
        write_json(directory/'request.json', {'tool': tool, 'arguments': arguments, 'input_schema': schema})
        write_json(directory/'run.json', state)
        began = time.monotonic()
        try:
            client = LocalMCPClient(session, directory/'mcp-trace.jsonl')
            response = await asyncio.wait_for(client.request('tools/call', {'name': tool, 'arguments': arguments}), timeout=150)
            write_json(directory/'response.json', response)
            state.update(status='failed' if response.get('isError') else 'complete',
                         response_status=(response.get('structuredContent') or {}).get('status'))
        except Exception as error:
            state.update(status='failed', error={'type': type(error).__name__, 'message': str(error)[:1000]})
            write_json(directory/'run.json', state)
            raise
        finally:
            state.update(elapsed_seconds=round(time.monotonic()-began, 3), finished_at=timestamp())
            write_json(directory/'run.json', state)
        return {'id': directory.name, 'response': response, 'state': state}
