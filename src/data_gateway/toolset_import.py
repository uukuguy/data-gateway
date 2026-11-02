"""Inspect an explicitly configured MCP service and write a registration draft."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from .mcp_provider_connection import connect_mcp_provider
from .toolset_runtime import validate_effects

DESCRIPTOR_URI = 'data-gateway://toolsets'


def connection_identity(url):
    """Stable connection key for one MCP address. The address carries no credentials."""
    endpoint = urlsplit(url)
    if endpoint.scheme not in {'http', 'https'} or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.fragment:
        raise ValueError('An explicit HTTP(S) MCP endpoint without embedded credentials is required')
    path = endpoint.path.strip('/').replace('/', '_')
    identity = 'mcp_' + endpoint.hostname + ('_' + str(endpoint.port) if endpoint.port else '') + ('_' + path if path else '')
    if endpoint.query or not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', identity):
        raise ValueError('MCP address cannot form a connection identity')
    return identity


def _headers(connection):
    headers = {}
    for name, variable in connection.get('headers_env', {}).items():
        value = os.getenv(variable)
        if not value:
            raise ValueError('Required connection credential is not configured')
        headers[name] = value
    return headers


async def _collect_tools(session):
    tools = {}
    cursor = None
    seen = set()
    for _ in range(32):
        page = await session.list_tools(cursor=cursor)
        for tool in page.tools:
            if tool.name in tools:
                raise ValueError('Duplicate native tool name')
            tools[tool.name] = tool.model_dump(mode='json', exclude_none=True)
        if len(tools) > 2048:
            raise ValueError('Upstream catalog exceeds limit')
        cursor = page.nextCursor
        if not cursor:
            return tools
        if cursor in seen:
            raise ValueError('Repeated discovery cursor')
        seen.add(cursor)
    raise ValueError('Upstream discovery page limit exceeded')


async def _descriptor(session):
    """Optional partition. A service does not have to publish one."""
    try:
        capabilities = session.get_server_capabilities()
        if capabilities is None or capabilities.resources is None:
            return None
        listed = await session.list_resources()
        match = next((item for item in listed.resources if str(item.uri).rstrip('/') == DESCRIPTOR_URI), None)
        if match is None:
            return None
        body = await session.read_resource(match.uri)
        texts = [text for text in (getattr(block, 'text', None) for block in body.contents) if text]
        if len(texts) != 1:
            return None
        document = json.loads(texts[0])
    except Exception:
        return None
    return document if isinstance(document, dict) else None


async def discover(connection):
    async with connect_mcp_provider(connection['url'], headers=_headers(connection), timeout=connection.get('timeout_seconds', 30)) as owner:
        return await _collect_tools(owner.session)


async def inspect_mcp(connection):
    """Read tools and, when published, the provider's own toolset partition."""
    async with connect_mcp_provider(connection['url'], headers=_headers(connection), timeout=connection.get('timeout_seconds', 30)) as owner:
        return {'tools': await _collect_tools(owner.session), 'server': dict(getattr(owner, 'server_info', {})),
                'descriptor': await _descriptor(owner.session)}


def _groups(descriptor, tools):
    if descriptor.get('contract_version') != 1 or not isinstance(descriptor.get('toolsets'), list) or not descriptor['toolsets']:
        raise ValueError('Toolset descriptor must list contract_version 1 and toolsets')
    seen = []
    groups = []
    for item in descriptor['toolsets']:
        if not isinstance(item, dict) or any(not item.get(key) for key in ('id', 'title', 'description', 'tools')):
            raise ValueError('Toolset descriptor entry is incomplete')
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', item['id']):
            raise ValueError('Invalid toolset identity in descriptor')
        raw_tools = item['tools']
        if not isinstance(raw_tools, list) or not raw_tools:
            raise ValueError('Toolset descriptor tools must be native names')
        names, selections = [], {}
        for entry in raw_tools:
            if isinstance(entry, str):
                names.append(entry)
                continue
            if not isinstance(entry, dict) or not isinstance(entry.get('name'), str):
                raise ValueError('Toolset descriptor tools must be native names')
            if entry.get('level') not in {None, 'business', 'provider_global', 'provider_fallback'}:
                raise ValueError('Invalid tool level in descriptor')
            names.append(entry['name'])
            if entry.get('level'):
                selections[entry['name']] = {'level': entry['level'], **({'fallback_order': entry['fallback_order']} if entry.get('fallback_order') else {})}
        unknown = [name for name in names if name not in tools]
        if unknown:
            raise ValueError('Toolset descriptor names tools that were not discovered')
        provider = item.get('provider') or descriptor.get('provider')
        version = str(item.get('version') or descriptor.get('version') or '')
        if not provider or not version:
            raise ValueError('Toolset descriptor needs provider and version')
        identity = item.get('registration_id')
        if identity is not None and not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}', identity):
            raise ValueError('Invalid registration identity in descriptor')
        seen.extend(names)
        groups.append({'id': item['id'], 'registration_id': identity, 'title': item['title'],
                       'description': item['description'], 'provider': provider, 'version': version, 'tools': names, 'selections': selections})
    if len(seen) != len(set(seen)) or set(seen) != set(tools):
        raise ValueError('Toolset descriptor must assign every discovered tool to exactly one toolset')
    return groups


def _single_group(server, connection_id, tools):
    title = (server.get('name') or '').strip() or 'MCP 工具集'
    description = (server.get('instructions') or '').strip() or '从 MCP 地址导入的完整工具集。'
    version = str(server.get('version') or '').strip() or 'imported'
    return [{'id': connection_id, 'registration_id': 'mcp:' + connection_id, 'title': title,
             'description': description, 'provider': title, 'version': version, 'tools': list(tools)}]


def _usable_groups(descriptor, tools):
    if not descriptor:
        return None
    try:
        return _groups(descriptor, tools)
    except ValueError:
        return None


def contracts_from_discovery(discovered, *, connection_id, connection, environment_id):
    """Import the whole MCP as one toolset unless it publishes a complete partition."""
    tools = discovered['tools']
    if not tools:
        raise ValueError('MCP published no tools')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', connection_id):
        raise ValueError('Invalid connection identity')
    groups = _usable_groups(discovered.get('descriptor'), tools) or _single_group(discovered.get('server') or {}, connection_id, tools)
    documents = []
    for group in groups:
        document = draft(tools, connection_id=connection_id, selections={name: name for name in group['tools']},
                         toolset_id=group['id'], title=group['title'], description=group['description'],
                         provider=group['provider'], version=group['version'], environment_id=environment_id)
        identity = group.get('registration_id') or connection_id + ':' + group['id']
        if not re.fullmatch(r'[A-Za-z0-9_.:-]{1,160}', identity):
            identity = 'mcp:' + hashlib.sha256(identity.encode()).hexdigest()[:32]
        document['registration_id'] = identity
        document['connections'] = {connection_id: {key: value for key, value in connection.items() if key != 'headers'}}
        for tool in document['tools']:
            declared = (group.get('selections') or {}).get(tool['name'])
            if declared:
                tool['selection'] = declared
        documents.append(document)
    return documents[0] if len(documents) == 1 else {'contract_version': 1, 'registrations': documents}


async def installation_contract(connection, *, connection_id):
    return contracts_from_discovery(await inspect_mcp(connection), connection_id=connection_id,
                                    connection=connection, environment_id=connection.get('environment_id'))


def draft(tools, *, connection_id, selections, toolset_id, title, description, provider, version,
          environment_id, extend=False):
    """Selections map native names to public names. No guessing of toolset semantics."""
    if not selections or len(set(selections.values())) != len(selections):
        raise ValueError('Select distinct public tool names')
    members = []
    for native, public in selections.items():
        tool = tools[native]
        validate_effects(tool.get('annotations'))
        if not tool.get('outputSchema'):
            raise ValueError('Native tool needs an explicit output schema or a reviewed adapter: ' + native)
        members.append({'name': public, 'description': tool.get('description') or native,
                        'input_schema': tool['inputSchema'], 'output_schema': tool['outputSchema'],
                        'annotations': tool.get('annotations', {}), 'environment_required': environment_id is not None,
                        'execution': {'kind': 'mcp', 'target': connection_id + '/' + native, 'environment_id': environment_id}})
    return {'contract_version': 1, 'id': toolset_id, 'title': title, 'description': description,
            'provider': provider, 'version': version, 'extend': extend, 'tools': members}


def main():
    parser = argparse.ArgumentParser(description='Discover MCP contracts or write a draft; never activate tools')
    parser.add_argument('--connection', type=Path, required=True, help='Local JSON connection configuration, headers_env only')
    parser.add_argument('--selection', type=Path, help='Explicit draft metadata and native-name/public-name mapping')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    tools = asyncio.run(discover(json.loads(args.connection.read_text())))
    content = tools if args.selection is None else draft(tools, **json.loads(args.selection.read_text()))
    # Avoid overwriting reviewed registrations or existing instance configuration.
    with args.output.open('x') as output:
        output.write(json.dumps(content, ensure_ascii=False, indent=2) + '\n')


if __name__ == '__main__':
    main()
