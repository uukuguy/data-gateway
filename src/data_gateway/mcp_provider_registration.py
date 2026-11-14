"""Preview registrations of independently managed MCP providers."""
from contextlib import nullcontext
import uuid
import re
from copy import deepcopy
from urllib.parse import urlsplit

from .mcp_refresh import refresh_contract, source_documents
from .toolset_import import connection_identity, inspect_mcp, prepare_mcp_connection, _bearer
from .connection_secrets import save


def _classification(value, provider_id, provider_name):
    value = deepcopy(value)
    value['provider_id'] = provider_id
    value['provider'] = provider_name
    for item in value['toolsets']:
        native = item['id']
        item['id'] = provider_id + '__' + native
        item['registration_id'] = provider_id + ':' + native
        item['provider_id'] = provider_id
        item['provider'] = provider_name
    return value


async def preview_provider(payload, *, registry, management, environment_id, lock=None):
    provider_id, name = payload.get('provider_id'), payload.get('provider_name') or payload.get('name')
    if not isinstance(provider_id, str) or not re.fullmatch(r'[A-Za-z0-9_-]{1,64}', provider_id) or not isinstance(name, str) or not name.strip():
        raise ValueError('Provider id and name are required')
    async with lock if lock is not None else nullcontext():
        current = management.documents()
        generation = management.generation
    requested_id = payload.get('connection_id')
    previous = source_documents(current.values(), requested_id) if requested_id else []
    service_id = payload.get('service_id')
    if service_id and not requested_id:
        matching = [d for d in current.values() if d.get('metadata', {}).get('provider_type') == 'mcp_service' and d.get('metadata', {}).get('mcp_service_id') == service_id]
        source_ids = {d['metadata']['mcp_refresh']['connection_id'] for d in matching}
        if len(source_ids) > 1:
            raise ValueError('Service has ambiguous provider sources')
        if source_ids:
            requested_id = next(iter(source_ids))
            previous = source_documents(current.values(), requested_id)
    if requested_id and not previous:
        raise ValueError('Unknown provider source')
    if previous:
        if payload.get('authorization') or payload.get('headers_env'):
            raise ValueError('Credential changes require a new source registration')
        meta = previous[0]['metadata']
        if meta.get('provider_type') != 'mcp_service':
            raise ValueError('Source belongs to another registration')
        if meta.get('provider_id') != provider_id or previous[0]['provider'] != name:
            raise ValueError('Provider identity cannot change')
        if service_id and service_id != meta.get('mcp_service_id'):
            raise ValueError('Provider source cannot change')
        service_id = meta.get('mcp_service_id')
        connection = dict(previous[0]['connections'][requested_id])
        if payload.get('url') and connection_identity(payload['url']) != requested_id:
            raise ValueError('Provider source cannot change')
        connection_id = requested_id
    else:
        if service_id:
            source = registry.resolve(service_id)
            connection = prepare_mcp_connection({'url': source['url']}, environment_id=None, timeout=30)
            for header, value in source['headers'].items():
                key = 'MCP_HEADER_' + uuid.uuid4().hex.upper()
                save(key, value)
                connection['headers_env'][header] = key
        else:
            candidate = dict(payload)
            authorization = candidate.pop('authorization', None)
            connection = prepare_mcp_connection(candidate, environment_id=None, timeout=30)
            if authorization not in (None, ''):
                if connection['headers_env'] or not isinstance(authorization, str):
                    raise ValueError('Invalid authorization')
                key = 'MCP_HEADER_' + uuid.uuid4().hex.upper()
                save(key, _bearer(authorization))
                connection['headers_env']['Authorization'] = key
        if '/mcp/services/' in urlsplit(connection['url']).path:
            raise ValueError('Gateway proxy URLs cannot be registered')
        connection_id = connection_identity(connection['url'])
        previous = source_documents(current.values(), connection_id)
        if previous and (previous[0].get('metadata', {}).get('provider_type') != 'mcp_service' or previous[0].get('metadata', {}).get('provider_id') != provider_id or previous[0]['provider'] != name):
            raise ValueError('Source already belongs to another provider')
        if previous:
            if payload.get('authorization') or payload.get('headers_env'):
                raise ValueError('Credential changes require a new source registration')
            if service_id and service_id != previous[0].get('metadata', {}).get('mcp_service_id'):
                raise ValueError('Provider source cannot change')
            service_id = previous[0].get('metadata', {}).get('mcp_service_id')
            connection = dict(previous[0]['connections'][connection_id])
    for old in current.values():
        meta = old.get('metadata', {})
        if meta.get('provider_id') == provider_id and meta.get('mcp_refresh', {}).get('connection_id') != connection_id:
            raise ValueError('Provider identity belongs to another source')
    try:
        discovered = await inspect_mcp(connection)
    except Exception:
        raise ValueError('MCP service inspection failed') from None
    discovered = deepcopy(discovered)
    classification = payload.get('classification')
    if classification:
        classification = _classification(classification, provider_id, name)
    elif not previous:
        classification = {'contract_version': 1, 'provider': name, 'provider_id': provider_id, 'version': '1', 'toolsets': [{'id': provider_id + '__default', 'registration_id': provider_id + ':default', 'title': name, 'description': 'MCP tools', 'tools': list(discovered['tools'])}]}
    if isinstance(discovered.get('descriptor'), dict) and discovered['descriptor'].get('toolsets') == []:
        discovered['descriptor'] = None
    if discovered.get('descriptor') and not isinstance(discovered['descriptor'], dict):
        discovered['descriptor'] = None
        discovered['descriptor_error'] = '上游分类无效'
    if discovered.get('descriptor'):
        descriptor = discovered['descriptor']
        declared = [descriptor.get('provider_id')] + [item.get('provider_id') for item in descriptor.get('toolsets', []) if isinstance(item, dict)]
        if any(identity not in (None, provider_id) for identity in declared):
            discovered['descriptor'] = None
            discovered['descriptor_error'] = '上游分类不能更换提供方标识'
        else:
            try:
                discovered['descriptor'] = _classification(descriptor, provider_id, name)
            except (KeyError, TypeError, ValueError):
                discovered['descriptor'] = None
                discovered['descriptor_error'] = '上游分类无效'
    document, report = refresh_contract(discovered, connection_id=connection_id, connection=connection, environment_id=None, previous=previous, classification=classification, overrides=payload.get('overrides'), public_prefix=provider_id)
    for doc in document['registrations']:
        doc['metadata'].update(provider_type='mcp_service', mcp_service_id=service_id)
        for tool in doc['tools']:
            tool['name'] = provider_id + '__' + tool['name']
        if doc['registration_id'] in current and not any(old['registration_id'] == doc['registration_id'] for old in previous):
            raise ValueError('Registration identity belongs to another source')
        if any(old['id'] == doc['id'] and old['registration_id'] != doc['registration_id'] for old in current.values()):
            raise ValueError('Toolset identity belongs to another registration')
    previous_ids = {old['registration_id'] for old in previous}
    occupied = {tool['name'] for old in current.values() if old['registration_id'] not in previous_ids for tool in old.get('tools', [])}
    incoming_names = [tool['name'] for doc in document['registrations'] for tool in doc['tools']]
    from .toolset_runtime import PLATFORM_NAMES
    occupied.update(PLATFORM_NAMES)
    if len(incoming_names) != len(set(incoming_names)) or occupied.intersection(incoming_names):
        raise ValueError('Public tool name collision')
    async with lock if lock is not None else nullcontext():
        preview = management.preview(document)
        if management.generation != generation or preview['generation'] != generation:
            raise ValueError('Registration state changed during preview; retry')
        ticket = management.remember(connection, discovered['tools'])
        management.tickets[ticket].update(refresh_document=document, connection_id=connection_id, generation=generation)
        return {'status': 'preview', 'ticket': ticket, 'document': document, 'preview': preview, 'refresh': report, 'generation': preview['generation']}
