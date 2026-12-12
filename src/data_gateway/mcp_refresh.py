"""Build a provider refresh without discarding local classifications or reviewed contracts."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json
import re

from .registration_contract import validate_contract
from .toolset_import import _groups, _single_group, draft
from .mcp_adaptation import review_tool


def _fingerprint(tool):
    return hashlib.sha256(json.dumps(tool, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def source_documents(documents, connection_id):
    return [doc for doc in documents if doc.get('metadata', {}).get('mcp_refresh', {}).get('connection_id') == connection_id]


def refresh_contract(discovered, *, connection_id, connection, environment_id, previous=(), classification=None, overrides=None, public_prefix=None):
    """Return a complete registration bundle plus a refresh report. No publication or I/O."""
    tools = discovered['tools']
    if not tools:
        raise ValueError('MCP published no tools; previous catalog was retained')
    if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', connection_id):
        raise ValueError('Invalid connection identity')
    previous = source_documents(previous, connection_id)
    sources = [d['metadata']['mcp_refresh'] for d in previous]
    saved = [deepcopy(s['classification']) for s in sources if not s.get('retired') and not s.get('unclassified')]
    saved_overrides = {name: rule for s in sources for name, rule in s.get('overrides', {}).items()}
    saved_overrides.update(overrides or {})
    status = 'preserved'
    message = '上游未提供分类，保留网关现有分类。'
    if not saved:
        saved = _groups(classification, tools) if classification else _single_group(discovered.get('server', {}), connection_id, tools)
        status, message = 'local', '采用网关分类配置。'
    if public_prefix and classification and saved:
        candidate = _groups(classification, tools)
        identities = {d['id']: d['registration_id'] for d in previous}
        for group in candidate:
            if group.get('provider_id') not in (None, public_prefix):
                raise ValueError('Classification provider identity cannot change')
            if group['id'] in identities and group.get('registration_id') != identities[group['id']]:
                raise ValueError('Classification registration identity cannot change')
        saved = candidate
        status, message = 'local', '采用网关分类配置。'
    provider_id = (previous[0].get('metadata', {}).get('provider_id') if previous else None) or saved[0].get('provider_id') or connection_id
    provider = previous[0]['provider'] if previous else saved[0]['provider']
    descriptor = discovered.get('descriptor')
    groups = saved
    if discovered.get('descriptor_error'):
        status, message = 'rejected', discovered['descriptor_error'] + '；保留现有分类。'
    elif descriptor is not None:
        try:
            candidate = _groups(descriptor, tools)
            if any(g.get('provider_id') not in (None, provider_id) for g in candidate):
                raise ValueError('分类资源不能更换提供方标识')
            # A stable group identity must keep its registration identity.
            identities = {d['id']: d['registration_id'] for d in previous}
            for g in candidate:
                if g['id'] in identities:
                    requested = g.get('registration_id')
                    if requested and requested != identities[g['id']]:
                        raise ValueError('已有工具集的注册标识不能随分类刷新改变')
                    g['registration_id'] = identities[g['id']]
            groups = candidate
            status, message = 'updated', '上游分类完整且有效，可随本次预览更新。'
        except (ValueError, TypeError, KeyError) as exc:
            status, message = 'rejected', '上游分类未通过校验：' + str(exc) + '；保留现有分类。'
    groups = deepcopy(groups)
    assigned = {name for g in groups for name in g['tools']}
    unclassified = sorted(set(tools) - assigned)
    if unclassified:
        suffix = hashlib.sha256(connection_id.encode()).hexdigest()[:12]
        key = public_prefix + '__unclassified' if public_prefix else 'mcp_unclassified_' + suffix
        identity = public_prefix + ':unclassified' if public_prefix else connection_id + ':unclassified'
        groups.append({'id': key, 'registration_id': identity, 'title': '待分类',
                       'description': '上游新增工具尚未归入现有分类。', 'provider': provider, 'version': '1',
                       'tools': unclassified, 'selections': {}, 'unclassified': True})
    current_ids = {g['id'] for g in groups}
    for d in previous:
        if d['id'] not in current_ids:
            retired = deepcopy(d['metadata']['mcp_refresh']['classification'])
            retired.update(tools=[], retired=True)
            groups.append(retired)
    previous_by_id = {d['id']: d for d in previous}
    documents, pending, ready = [], [], []
    observed = {name: _fingerprint(tool) for name, tool in tools.items()}
    old_observed = {name: value for s in sources for name, value in s.get('observed', {}).items()}
    refreshed_at = datetime.now(timezone.utc).isoformat()
    for group in groups:
        members, group_pending = [], []
        names = [name for name in group['tools'] if name in tools]
        for name in names:
            if group.get('unclassified'):
                group_pending.append({'name': name, 'reason': '待分类'})
                continue
            try:
                tool = review_tool(tools[name], saved_overrides.get(name))
                one = draft({name: tool}, connection_id=connection_id, selections={name: name},
                            toolset_id=group['id'], title=group['title'], description=group['description'],
                            provider=provider, version=group['version'], environment_id=environment_id)['tools'][0]
                if tool.get('_adapter'):
                    one.setdefault('metadata', {})['mcp_adapter'] = tool['_adapter']
                selection = group.get('selections', {}).get(name)
                if selection:
                    one['selection'] = selection
                # Validate each tool independently so one missing contract does not block the others.
                validate_contract({'contract_version': 1, 'id': group['id'], 'title': group['title'],
                                   'description': group['description'], 'provider': provider, 'version': group['version'], 'tools': [one]})
                members.append(one)
                ready.append(name)
            except (ValueError, TypeError, KeyError) as exc:
                reason = str(exc)
                if 'effect annotations' in reason:
                    reason = '待补行为注解' + ('和输出Schema' if not tools[name].get('outputSchema') else '')
                elif 'explicit output schema' in reason:
                    reason = '待补输出Schema'
                group_pending.append({'name': name, 'reason': reason})
        before = previous_by_id.get(group['id'], {})
        state = {'connection_id': connection_id, 'classification': {k: v for k, v in group.items() if k not in {'retired', 'unclassified'}},
                 'classification_status': status, 'classification_message': message, 'refreshed_at': refreshed_at,
                 'pending_tools': group_pending, 'observed': {n: observed[n] for n in names},
                 'overrides': {n: saved_overrides[n] for n in group['tools'] if n in saved_overrides},
                 'retired': group.get('retired', False), 'unclassified': group.get('unclassified', False)}
        identity = before.get('registration_id') or group.get('registration_id') or connection_id + ':' + group['id']
        doc = {'contract_version': 1, 'registration_id': identity, 'id': group['id'], 'title': group['title'],
               'description': group['description'], 'provider': provider, 'version': group['version'],
               'tools': members, 'connections': {connection_id: {k: v for k, v in connection.items() if k != 'headers'}},
               'metadata': {**before.get('metadata', {}), 'provider_id': provider_id, 'mcp_refresh': state}}
        documents.append(doc)
        pending.extend(group_pending)
    bundle = validate_contract({'contract_version': 1, 'registrations': documents})
    report = {'connection_id': connection_id, 'classification_status': status, 'classification_message': message,
              'discovered': len(tools), 'ready': sorted(ready), 'pending': pending, 'unclassified': unclassified,
              'added': sorted(set(observed) - set(old_observed)), 'removed': sorted(set(old_observed) - set(observed)),
              'changed': sorted(n for n in observed.keys() & old_observed.keys() if observed[n] != old_observed[n])}
    return bundle, report


def verify_refresh_snapshot(documents, upstream):
    """Pending tools are part of the reviewed snapshot too, even though they cannot execute."""
    expected = {}
    for doc in documents:
        source = doc.get('metadata', {}).get('mcp_refresh')
        if source:
            expected.setdefault(source['connection_id'], {}).update(source.get('observed', {}))
    for connection_id, observed in expected.items():
        current = {name: _fingerprint(tool) for name, tool in upstream[connection_id].items()}
        if current != observed:
            raise ValueError('上游工具目录已变化，请重新刷新预览')
