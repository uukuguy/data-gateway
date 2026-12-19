"""Versioned, source-free discovery over standard MCP resources/read."""
from base64 import urlsafe_b64decode, urlsafe_b64encode
from copy import deepcopy
import hashlib
import json
from .capability_summary import capability_for, contract_section, discovery_entry, operation_role

EXTENSION = 'data-gateway/progressive-discovery'
BASE = 'gateway://discovery/v1/'
SECTIONS = ['usage', 'input_schema', 'output_schema', 'complete']
LIMITS = {'catalog_items': 50, 'catalog_bytes': 131072, 'batch_items': 8,
          'batch_bytes': 524288, 'request_bytes': 16384}


def canonical(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':'), allow_nan=False).encode()


def fingerprint(value):
    return hashlib.sha256(canonical(value)).hexdigest()


class ProtocolError(ValueError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code

    def packet(self):
        return {'code': self.code, 'message': str(self), 'retryable': False, 'executed': False}


def encode_request(value):
    raw = canonical(value)
    if len(raw) > LIMITS['request_bytes']:
        raise ProtocolError('capacity_exceeded', 'Request exceeds 16384 UTF-8 bytes')
    return urlsafe_b64encode(raw).decode().rstrip('=')


def decode_request(value):
    if len(value) > 21848:
        raise ProtocolError('capacity_exceeded', 'Encoded request too large')
    try:
        raw = urlsafe_b64decode(value + '=' * (-len(value) % 4))
        if len(raw) > LIMITS['request_bytes']:
            raise ProtocolError('capacity_exceeded', 'Request too large')
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise ValueError('Object required')
        return data
    except (ValueError, UnicodeError) as exc:
        if isinstance(exc, ProtocolError):
            raise
        raise ProtocolError('invalid_request', 'Invalid base64url JSON object') from exc


def _object(properties, required=()):
    return {'type': 'object', 'properties': properties, 'required': list(required), 'additionalProperties': False}


STRING = {'type': 'string', 'minLength': 1}
INPUTS = {
    'catalog': _object({'publication_revision': STRING, 'view': {'enum': ['toolsets', 'tools']},
                        'toolset_id': STRING, 'provider_id': STRING,
                        'operation_role': STRING, 'discovery_role': STRING, 'cursor': STRING,
                        'limit': {'type': 'integer', 'minimum': 1, 'maximum': 50}}),
    'contracts': _object({'publication_revision': STRING, 'requests': {'type': 'array', 'minItems': 1, 'maxItems': 8,
        'items': _object({'tool_key': STRING, 'tool_contract_revision': STRING,
                         'sections': {'type': 'array', 'minItems': 1, 'maxItems': 4, 'uniqueItems': True, 'items': {'enum': SECTIONS}}},
                         ['tool_key', 'tool_contract_revision', 'sections'])}}, ['publication_revision', 'requests']),
    'check': _object({'publication_revision': STRING}, ['publication_revision']),
}


class Snapshot:
    def __init__(self, service, identity, access_view_id, verified_view_summary=None, views_revision=None, view_search_aliases=None):
        self.service = service
        self.identity = deepcopy(identity)
        self.access_view_id = access_view_id
        self.entries = {}
        self.bodies = {}
        self.discovery_entries = set()
        for name in sorted(service.runtime.published | service.platform.keys()):
            full = deepcopy(service.describe(tool_name=name))
            full.pop('contract_revision', None)
            usage = contract_section(service, name, 'usage', None)
            for key in ['contract_revision', 'complete_contract']:
                usage.pop(key, None)
            platform = name in service.platform
            if platform:
                tool = service.platform[name]
                identity_fields = {'name': name, 'id': name, 'provider_id': None, 'registration_id': None, 'toolset_id': None}
                summary = {'semantics': {'purpose': tool.description}, 'unknown_fields': [], 'truncated_fields': []}
                declared = (getattr(tool, "meta", None) or {}).get("data-gateway/capability", {})
                summary["semantics"].update(deepcopy(declared.get("semantics", {})))
                summary['summary_revision'] = fingerprint(summary)
                annotations = tool.annotations
                binding = {'kind': 'platform'}
            else:
                tool = service.runtime.tools[name]
                summary = capability_for(tool, runtime=service.runtime)
                identity_fields = {k: summary[k] for k in ['name', 'id', 'provider_id', 'registration_id', 'toolset_id']}
                annotations = getattr(tool, 'annotations', None)
                from .controlled_read import binding_contract
                binding = {**vars(tool.definition.execution), **binding_contract(tool)}
                # Keep behavior changes in the revision without publishing review material.
                adapter = (tool.metadata or {}).get('mcp_adapter')
                if adapter:
                    binding['mcp_adapter'] = {key: adapter.get(key) for key in ('native_contract', 'output_mode')}
            effects = annotations.model_dump(mode='json', exclude_none=True) if hasattr(annotations, 'model_dump') else deepcopy(annotations)
            if not platform and discovery_entry((tool.metadata or {}).get('discovery_entry'), effects):
                self.discovery_entries.add(name)
            key = fingerprint(identity_fields)
            bodies = {'usage': usage, 'input_schema': full['input_schema'], 'output_schema': full.get('output_schema'), 'complete': full}
            hashes = {section: fingerprint(body) for section, body in bodies.items()}
            revision = fingerprint({'identity': identity_fields, 'sections': hashes, 'effects': effects, 'binding': binding})
            self.entries[key] = {**identity_fields, 'tool_key': key, 'tool_contract_revision': revision,
                                 'summary_revision': summary['summary_revision'], 'capability': summary,
                                 'effects': effects, 'effects_basis': 'declared' if effects is not None else 'unknown',
                                 'output_schema_state': 'declared' if full.get('output_schema') is not None else 'absent',
                                 'section_fingerprints': hashes}
            self.bodies[key] = bodies
        self.providers = service.tool_levels(sorted(service.runtime.published))['providers']
        self.gateway_rules = service.runtime_rules()
        from .measurement_routing import GUIDE, routes
        if "discover_data_capabilities" in service.platform and any(routes(service.runtime)):
            self.gateway_rules["measurement_routing"] = GUIDE
        self.views_revision = views_revision
        self.verified_view_summary = deepcopy(verified_view_summary or {"total_verified": 0})
        self.view_search_aliases = list(view_search_aliases or [])
        self.revision = fingerprint({'catalog_schema': INPUTS['catalog'], 'entry_tools': self.entry_tools(self.entries.values()), 'providers': self.providers, 'gateway_rules': self.gateway_rules, 'instance': self.identity, 'access_view_id': access_view_id, 'entries': self.entries})

    def envelope(self, **fields):
        return {'protocol_version': '1', 'status': 'ok', 'publication_revision': self.revision,
                'access_view_id': self.access_view_id, 'source_accessed': False, **fields}

    def declaration(self):
        return {'version': '1', 'identity': deepcopy(self.identity), 'publication_revision': self.revision,
                **({'views_revision': self.views_revision} if self.views_revision is not None else {}),
                'access_view_id': self.access_view_id, 'fingerprint_version': 'canonical-json-sha256/1',
                'transport': 'resources/read', 'request_encoding': 'base64url-unpadded-utf8-json',
                'entries': {key: {'uri_template': BASE + key + '/{request}', 'input_schema': schema}
                            for key, schema in INPUTS.items()}, 'limits': LIMITS}

    def validate(self, method, request):
        from jsonschema import Draft202012Validator
        errors = list(Draft202012Validator(INPUTS[method]).iter_errors(request))
        if errors:
            raise ProtocolError('capacity_exceeded' if errors[0].validator in {'maxItems', 'maximum'} else 'invalid_request', errors[0].message[:400])
        revision = request.get('publication_revision')
        if method != 'check' and revision is not None and revision != self.revision:
            raise ProtocolError('publication_changed', 'Refresh the current authorized catalog')

    def entry_tools(self, entries):
        # Keep every page stable. Give each provider a turn before its second hint.
        preferred = ('list_slice_views', 'search_gateway_dictionary', 'discover_national_bus',
                     'search_national_directory', 'query_national_model_records')
        available = {entry['name']: entry['provider_id'] for entry in entries}
        by_provider = {}
        for name in dict.fromkeys((*preferred, *sorted(self.discovery_entries))):
            if name in available:
                by_provider.setdefault(available[name], []).append(name)
        result = []
        if "measurement_routing" in self.gateway_rules and "discover_data_capabilities" in available:
            result.append("discover_data_capabilities")
        for index in range(16):
            for names in by_provider.values():
                if index < len(names) and names[index] not in result:
                    result.append(names[index])
                    if len(result) == 16:
                        return result
        return result

    @staticmethod
    def matches_filters(entry, filters):
        semantics = entry['capability']['semantics']
        exploration = semantics.get('exploration')
        values = {
            'provider_id': entry['provider_id'],
            'toolset_id': entry['toolset_id'],
            'operation_role': operation_role(semantics.get('operation_role')),
            'discovery_role': exploration.get('role') if isinstance(exploration, dict) else None,
        }
        return all(values[key] == value for key, value in filters.items())

    def toolset_summaries(self, entries):
        groups = {}
        for entry in entries:
            key = (entry['provider_id'], entry['toolset_id'])
            groups.setdefault(key, {})[entry['name']] = entry
        items = []
        for (provider, toolset), members in groups.items():
            hints = self.entry_tools(members.values())[:2]
            samples = list(dict.fromkeys([*hints, *members]))[:2]
            roles = sorted({role for entry in members.values()
                            if (role := operation_role(entry['capability']['semantics'].get('operation_role')))})
            items.append({
                'provider_id': provider, 'toolset_id': toolset, 'tool_count': len(members),
                'entry_tools': [{'tool_key': members[name]['tool_key'], 'name': name} for name in hints],
                'purpose_samples': [members[name]['capability']['semantics'].get('purpose') for name in samples],
                'operation_roles': roles[:16], 'operation_roles_truncated': len(roles) > 16,
            })
        return items

    def catalog(self, request):
        self.validate('catalog', request)
        view = request.get('view', 'toolsets')
        filters = {key: request[key] for key in ('provider_id', 'toolset_id', 'operation_role', 'discovery_role')
                   if key in request}
        entries = [entry for entry in self.entries.values() if self.matches_filters(entry, filters)]
        catalog_metadata = {}
        if view == 'tools':
            items = entries
            catalog_metadata['entry_tools'] = self.entry_tools(items)
        else:
            items = self.toolset_summaries(entries)
        signature = {'publication_revision': self.revision, 'access_view_id': self.access_view_id,
                     'view': view, 'filters': filters}
        offset = 0
        if request.get('cursor'):
            cursor = decode_request(request['cursor'])
            if request.get('publication_revision') != self.revision or any(cursor.get(k) != v for k, v in signature.items()):
                raise ProtocolError('invalid_cursor', 'Cursor does not match publication, authorization view or filter')
            offset = cursor.get('offset')
            if type(offset) is not int or not 0 <= offset <= len(items):
                raise ProtocolError('invalid_cursor', 'Invalid cursor offset')
        limit = request.get('limit', 20)
        selected = items[offset:offset + limit]
        while True:
            end = offset + len(selected)
            response = self.envelope(**catalog_metadata, providers=deepcopy(self.providers), verified_view_summary=deepcopy(self.verified_view_summary),
                                     **({'views_revision': self.views_revision} if self.views_revision is not None else {}),
                                     **({'view_search_aliases': list(self.view_search_aliases)} if self.view_search_aliases else {}),
                                     **({'slice_views': self.gateway_rules['slice_views']} if 'slice_views' in self.gateway_rules else {}), view=view, items=deepcopy(selected), total=len(items), truncated=end < len(items),
                                     next_cursor=encode_request({**signature, 'offset': end}) if end < len(items) else None,
                                     source_reachability='unknown')
            if len(canonical(response)) <= LIMITS['catalog_bytes']:
                return response
            if len(selected) <= 1:
                raise ProtocolError('capacity_exceeded', 'Catalog item exceeds response capacity')
            selected.pop()

    def contracts(self, request):
        self.validate('contracts', request)
        items = []
        for query in request['requests']:
            entry = self.entries.get(query['tool_key'])
            error = None
            if entry is None:
                error = ProtocolError('tool_not_available', 'Tool is not in this authorized publication')
            elif entry['tool_contract_revision'] != query['tool_contract_revision']:
                error = ProtocolError('tool_contract_changed', 'Refresh this tool contract')
            if error:
                items.append({'tool_key': query['tool_key'], 'status': 'error', 'error': error.packet()})
            else:
                items.append({**{k: deepcopy(entry[k]) for k in ['tool_key','name','id','registration_id','provider_id','toolset_id','tool_contract_revision','output_schema_state']},
                              'status': 'ok', 'sections': {s: deepcopy(self.bodies[query['tool_key']][s]) for s in query['sections']},
                              'section_fingerprints': {s: entry['section_fingerprints'][s] for s in query['sections']}})
        response = self.envelope(status='partial' if any(i['status']=='error' for i in items) else 'ok', items=items)
        if len(canonical(response)) > LIMITS['batch_bytes']:
            raise ProtocolError('capacity_exceeded', 'Exact contracts exceed response capacity; request fewer tools or sections')
        return response

    def validate_call(self, name, metadata):
        required = {'version','access_view_id','expected_publication_revision','expected_tool_contract_revision'}
        if not isinstance(metadata, dict) or set(metadata) != required or metadata.get('version') != '1':
            raise ProtocolError('invalid_version_binding', 'Full v1 version binding required')
        if metadata['access_view_id'] != self.access_view_id:
            raise ProtocolError('authorization_view_changed', 'Refresh authorized publication')
        if metadata['expected_publication_revision'] != self.revision:
            raise ProtocolError('publication_changed', 'Publication changed before dispatch')
        entry = next((e for e in self.entries.values() if e['name'] == name), None)
        if entry is None:
            raise ProtocolError('tool_not_available', 'Tool is not available')
        if entry['tool_contract_revision'] != metadata['expected_tool_contract_revision']:
            raise ProtocolError('tool_contract_changed', 'Tool contract changed before dispatch')

    def handle(self, method, request):
        try:
            if method == 'catalog':
                return self.catalog(request)
            if method == 'contracts':
                return self.contracts(request)
            self.validate('check', request)
            return self.envelope(changed=request['publication_revision'] != self.revision)
        except ProtocolError as exc:
            return self.envelope(status='error', error=exc.packet())
