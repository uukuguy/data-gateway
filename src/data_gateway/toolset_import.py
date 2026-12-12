"""Inspect an explicitly configured MCP service and write a registration draft."""
import argparse
import asyncio
import hashlib
import ipaddress
import json
from pathlib import Path
import re
from urllib.parse import urlsplit

import httpx

from .capability_summary import DISCOVERY_ENTRY, DISCOVERY_ROLE, OPERATION_ROLE, SOURCE_DESCRIPTION, operation_role, discovery_entry
from .connection_secrets import lookup, save, validate_credential_variable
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
        value = lookup(variable)
        if not value:
            raise ValueError('Required connection credential is not configured')
        headers[name] = value
    return headers


def normalize_mcp_url(url):
    """Keep the address the operator typed. The path belongs to that address."""
    if not isinstance(url, str) or not url.strip():
        raise ValueError('填写数据方给出的完整 MCP 地址，路径也要带上')
    endpoint = urlsplit(url.strip())
    if endpoint.scheme not in {'http', 'https'} or not endpoint.hostname or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise ValueError('MCP 地址需要是 http 或 https，令牌不要写在地址里')
    try:
        address = ipaddress.ip_address(endpoint.hostname)
    except ValueError:
        address = None
    if address is not None and address.is_link_local:
        raise ValueError('不允许连接链路本地地址')
    path = endpoint.path or ''
    if path in {'', '/'}:
        raise ValueError('地址里要带上数据方的路径。网关不会补路径。')
    if not path.startswith('/') or path.startswith('//'):
        raise ValueError('MCP 地址的路径无效')
    host = f'[{endpoint.hostname}]' if ':' in endpoint.hostname else endpoint.hostname
    port = f':{endpoint.port}' if endpoint.port else ''
    return f'{endpoint.scheme}://{host}{port}{path}'


def _bearer(raw):
    if not isinstance(raw, str):
        raise ValueError('访问令牌无效')
    text = raw.strip()
    if not text:
        return ''
    if len(text) > 4096 or any(character in text for character in '\r\n\x00'):
        raise ValueError('访问令牌无效')
    if text.lower().startswith('bearer '):
        token = text.split(None, 1)[1].strip()
        if not token:
            raise ValueError('访问令牌无效')
        return 'Bearer ' + token
    return 'Bearer ' + text


def _credential_variable(url):
    safe = re.sub(r'[^A-Za-z0-9_]', '_', connection_identity(url))
    if safe[0].isdigit():
        safe = 'mcp_' + safe
    return ('MCP_AUTH_' + safe)[:80]


def remember_authorization(url, authorization):
    """Store the pasted token and return the contract reference. The token is not in the reference."""
    header = _bearer(authorization)
    if not header:
        return {}
    variable = _credential_variable(url)
    save(variable, header)
    return {'Authorization': variable}


def prepare_mcp_connection(payload, *, environment_id, timeout):
    if not isinstance(payload, dict):
        raise ValueError('填写数据方给出的完整 MCP 地址，路径也要带上')
    url = normalize_mcp_url(payload.get('url'))
    supplied = payload.get('headers_env') or {}
    authorization = payload.get('authorization')
    if authorization not in (None, '') and supplied:
        raise ValueError('填写访问令牌即可')
    if not isinstance(supplied, dict):
        raise ValueError('认证配置无效')
    headers_env = dict(supplied)
    for header, variable in headers_env.items():
        if not isinstance(header, str) or not re.fullmatch(r'[A-Za-z0-9-]{1,64}', header):
            raise ValueError('认证配置无效')
        validate_credential_variable(variable)
    if isinstance(authorization, str) and authorization.strip():
        headers_env = remember_authorization(url, authorization)
    elif authorization not in (None, ''):
        raise ValueError('访问令牌无效')
    return {'kind': 'mcp', 'url': url, 'environment_id': environment_id, 'headers_env': headers_env, 'timeout_seconds': timeout}


def candidate_urls(url):
    normalized = normalize_mcp_url(url)
    address = urlsplit(normalized)
    urls = [normalized]
    if (address.hostname or '').lower() in {'localhost', '127.0.0.1', '::1'}:
        port = f':{address.port}' if address.port else ''
        urls.append(f'{address.scheme}://host.docker.internal{port}{address.path}')
    return urls


def _walk(exc):
    yield exc
    for child in list(getattr(exc, 'exceptions', ()) or ()):
        yield from _walk(child)
    if exc.__cause__ is not None:
        yield from _walk(exc.__cause__)


def _failure_kind(exc):
    for item in _walk(exc):
        response = getattr(item, 'response', None)
        code = getattr(response, 'status_code', None) or getattr(item, 'status_code', None)
        if code == 401:
            return 'auth'
        if isinstance(item, (httpx.ConnectError, httpx.ConnectTimeout, TimeoutError, ConnectionError, OSError)):
            return 'down'
    return None


async def _example_provider_url(url):
    """The example service is on the gateway docker network, while the operator types the host port."""
    address = urlsplit(url)
    if (address.hostname or '').lower() not in {'localhost', '127.0.0.1', '::1'} or not address.port:
        return None
    health = f'{address.scheme}://table-data-provider:{address.port}/health'
    try:
        async with httpx.AsyncClient(trust_env=False, timeout=2) as client:
            response = await client.get(health)
        body = response.json()
    except Exception:
        return None
    if response.status_code != 200 or not isinstance(body, dict) or body.get('service') != 'table-data-provider':
        return None
    return f'{address.scheme}://table-data-provider:{address.port}{address.path}'


async def _with_reachable(connection, reader):
    urls = candidate_urls(connection['url'])
    probed = False
    index = 0
    while index < len(urls):
        url = urls[index]
        index += 1
        attempt = dict(connection)
        attempt['url'] = url
        try:
            result = await reader(attempt)
        except ValueError:
            raise
        except Exception as exc:
            kind = _failure_kind(exc)
            if kind == 'auth':
                raise ValueError('对方拒绝了访问。请填写数据方给出的访问令牌。') from None
            if kind != 'down':
                raise
            if not probed:
                probed = True
                example = await _example_provider_url(urls[0])
                if example and example not in urls:
                    urls.append(example)
            continue
        connection['url'] = url
        return result
    raise ValueError('网关连不上这个地址。请确认数据方已经启动，并按对方给出的完整地址填写。')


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


async def _descriptor(session, *, with_status=False):
    """Distinguish an absent partition from an unreadable or invalid one."""
    document, error = None, None
    try:
        capabilities = session.get_server_capabilities()
        if capabilities is not None and capabilities.resources is not None:
            cursor, seen, matches = None, set(), []
            for _ in range(32):
                listed = await session.list_resources(**({'cursor': cursor} if cursor else {}))
                matches.extend(item for item in listed.resources if str(item.uri).rstrip('/') == DESCRIPTOR_URI)
                cursor = getattr(listed, 'nextCursor', None)
                if not cursor:
                    break
                if cursor in seen:
                    raise ValueError('Repeated resource cursor')
                seen.add(cursor)
            else:
                raise ValueError('Resource page limit exceeded')
            if len(matches) > 1:
                raise ValueError('Duplicate classification resource')
            if matches:
                body = await session.read_resource(matches[0].uri)
                texts = [text for text in (getattr(block, 'text', None) for block in body.contents) if text]
                if len(texts) != 1 or len(texts[0].encode('utf-8')) > 4 * 1024 * 1024:
                    raise ValueError('Invalid classification resource content')
                document = json.loads(texts[0])
                if not isinstance(document, dict):
                    raise ValueError('Classification must be an object')
    except Exception:
        document, error = None, '分类资源读取或解析失败'
    return (document, error) if with_status else document


async def discover(connection):
    async def read(attempt):
        async with connect_mcp_provider(attempt['url'], headers=_headers(attempt), timeout=attempt.get('timeout_seconds', 30)) as owner:
            return await _collect_tools(owner.session)
    return await _with_reachable(connection, read)


async def inspect_mcp(connection):
    """Read tools and, when published, the provider's own toolset partition."""
    async def read(attempt):
        async with connect_mcp_provider(attempt['url'], headers=_headers(attempt), timeout=attempt.get('timeout_seconds', 30)) as owner:
            tools = await _collect_tools(owner.session)
            descriptor, error = await _descriptor(owner.session, with_status=True)
            return {'tools': tools, 'server': dict(getattr(owner, 'server_info', {})),
                    'descriptor': descriptor, 'descriptor_error': error}
    return await _with_reachable(connection, read)


def _groups(descriptor, tools):
    if not isinstance(descriptor, dict) or descriptor.get('contract_version') != 1 or not isinstance(descriptor.get('toolsets'), list) or not descriptor['toolsets']:
        raise ValueError('Toolset descriptor must list contract_version 1 and toolsets')
    seen = []
    groups = []
    group_ids, registration_ids = set(), set()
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
        if item['id'] in group_ids or (identity is not None and identity in registration_ids):
            raise ValueError('Duplicate toolset or registration identity in descriptor')
        group_ids.add(item['id'])
        if identity is not None:
            registration_ids.add(identity)
        seen.extend(names)
        groups.append({'id': item['id'], 'registration_id': identity, 'title': item['title'],
                       'description': item['description'], 'provider': provider,
                       'provider_id': item.get('provider_id') or descriptor.get('provider_id'),
                       'version': version, 'tools': names, 'selections': selections})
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
        provider_id = group.get('provider_id')
        if provider_id:
            metadata = dict(document.get('metadata') or {})
            metadata['provider_id'] = provider_id
            document['metadata'] = metadata
        for tool in document['tools']:
            declared = (group.get('selections') or {}).get(tool['name'])
            if declared:
                tool['selection'] = declared
        documents.append(document)
    return documents[0] if len(documents) == 1 else {'contract_version': 1, 'registrations': documents}


async def installation_contract(connection, *, connection_id):
    return contracts_from_discovery(await inspect_mcp(connection), connection_id=connection_id,
                                    connection=connection, environment_id=connection.get('environment_id'))


def _search_hints(meta):
    """Import bounded discovery text only. Roles, effects and callable links have separate checks."""
    capability = meta.get('data-gateway/capability') if isinstance(meta, dict) else None
    semantics = capability.get('semantics') if isinstance(capability, dict) else None
    if not isinstance(semantics, dict):
        return {}
    hints = {}
    for field, size in (('search_aliases', 48), ('applicable_questions', 128)):
        items = semantics.get(field)
        if (isinstance(items, list) and 1 <= len(items) <= 6
                and all(isinstance(v, str) and 0 < len(v) <= size and v.strip() and v.isprintable()
                        for v in items)):
            hints[field] = list(dict.fromkeys(v.strip() for v in items))
    # Keep the two selection conditions together, never publish half a condition.
    pair = ('prerequisites', 'out_of_scope')
    if all(isinstance(semantics.get(key), list) and len(semantics[key]) == 1
           and isinstance(semantics[key][0], str) and 0 < len(semantics[key][0]) <= 128
           and semantics[key][0].strip() and semantics[key][0].isprintable() for key in pair):
        hints.update({key: [semantics[key][0].strip()] for key in pair})
    return hints


def draft(tools, *, connection_id, selections, toolset_id, title, description, provider, version,
          environment_id, extend=False):
    """Selections map native names to public names. No guessing of toolset semantics."""
    if not selections or len(set(selections.values())) != len(selections):
        raise ValueError('Select distinct public tool names')
    members = []
    for native, public in selections.items():
        tool = tools[native]
        members.append({'name': public, 'description': tool.get('description') or native,
                        'input_schema': tool['inputSchema'], 'output_schema': tool.get('outputSchema'),
                        'annotations': tool.get('annotations', {}), 'environment_required': environment_id is not None,
                        'execution': {'kind': 'mcp', 'target': connection_id + '/' + native, 'environment_id': environment_id}})
        # Support the MCP wire alias and the SDK's decoded representation.
        meta = tool.get('_meta', tool.get('meta'))
        if isinstance(meta, dict) and discovery_entry(meta.get(DISCOVERY_ENTRY), tool.get('annotations')):
            members[-1]['metadata'] = {'discovery_entry': True}
            schema = tool['inputSchema']
            if (meta.get(DISCOVERY_ROLE) == SOURCE_DESCRIPTION
                    and tool['annotations'].get('openWorldHint') is False
                    and isinstance(schema, dict) and schema.get('type') == 'object'
                    and not schema.get('properties') and not schema.get('required')):
                members[-1]['contract'] = {'capability_summary': {'exploration': {
                    'role': SOURCE_DESCRIPTION, 'arguments': {},
                    'purpose': 'Read service and source identity, declared environment and limits. Verify freshness and coverage separately.'
                }}}
        hints = _search_hints(meta)
        if hints:
            summary = members[-1].setdefault('contract', {}).setdefault('capability_summary', {})
            summary.update(hints)
        role = operation_role(meta.get(OPERATION_ROLE)) if isinstance(meta, dict) else None
        if role:
            summary = members[-1].setdefault('contract', {}).setdefault('capability_summary', {})
            summary['operation_role'] = role
        companions = meta.get('data-gateway/companion-tools') if isinstance(meta, dict) else None
        if (isinstance(companions, list) and 0 < len(companions) <= 16
                and all(isinstance(n, str) and re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', n) for n in companions)):
            summary = members[-1].setdefault('contract', {}).setdefault('capability_summary', {})
            summary['companion_tools'] = list(dict.fromkeys(companions))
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
