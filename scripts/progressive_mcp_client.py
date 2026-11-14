"""Reference client for progressive-discovery/1, using public Python MCP APIs.

Initialize only after selecting this service. No ClientSession.call_tool(), private
SDK caches or tools/list: selected exact schemas are checked here instead.
"""
import json
import hashlib
from base64 import urlsafe_b64encode
from urllib.parse import quote
from mcp import types
from pydantic import AnyUrl
from jsonschema import Draft202012Validator
from referencing import Registry
EXTENSION = 'data-gateway/progressive-discovery'


def canonical(value):
    return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'),allow_nan=False).encode()


def fingerprint(value):
    return hashlib.sha256(canonical(value)).hexdigest()


def encode_request(value):
    raw=canonical(value)
    if len(raw)>16384:raise ValueError('capacity_exceeded: request exceeds 16384 UTF-8 bytes')
    return urlsafe_b64encode(raw).decode().rstrip('=')


class ProgressiveClient:
    def __init__(self, session, initialization):
        self.session = session
        self.declaration = (initialization.capabilities.experimental or {}).get(EXTENSION)
        if not self.declaration or self.declaration.get('version') != '1':
            raise ValueError('progressive_discovery_unsupported: use the standard path once')
        self.revision = self.declaration['publication_revision']
        self.view = self.declaration['access_view_id']
        self.instance = self.declaration['identity']['instance_id']
        self.cache = {}

    async def request(self, operation, arguments):
        entry = self.declaration['entries'][operation]
        Draft202012Validator(entry['input_schema']).validate(arguments)
        uri = entry['uri_template'].replace('{request}', quote(encode_request(arguments), safe='-_'))
        response = await self.session.read_resource(AnyUrl(uri))
        packet = json.loads(response.contents[0].text)
        if packet['access_view_id'] != self.view:
            raise ValueError('authorization_view_changed')
        if packet['status'] == 'error':
            raise ValueError(packet['error']['code'])
        if operation != 'check' and packet['publication_revision'] != self.revision:
            raise ValueError('publication_changed')
        return packet

    async def catalog(self, **arguments):
        return await self.request('catalog', {'publication_revision': self.revision, **arguments})

    async def load(self, selections):
        """selections: [(catalog_entry, ['input_schema', 'output_schema', ...]), ...]."""
        missing = []
        for entry, sections in selections:
            key = (self.instance, self.view, entry['tool_key'], entry['tool_contract_revision'])
            cached = self.cache.setdefault(key, {})
            needed = [s for s in sections if s not in cached]
            if needed:
                missing.append({'tool_key': entry['tool_key'], 'tool_contract_revision': entry['tool_contract_revision'], 'sections': needed})
        if not missing:
            return None
        packet = await self.request('contracts', {'publication_revision': self.revision, 'requests': missing})
        requested = {e['tool_key']: e for e, _ in selections}
        for item in packet['items']:
            if item['status'] != 'ok':
                continue
            entry = requested[item['tool_key']]
            if item['tool_contract_revision'] != entry['tool_contract_revision'] or item['output_schema_state'] != entry['output_schema_state']:
                raise ValueError('tool_contract_changed')
            key = (self.instance, self.view, entry['tool_key'], entry['tool_contract_revision'])
            for section, body in item['sections'].items():
                if fingerprint(body) != entry['section_fingerprints'][section] or fingerprint(body) != item['section_fingerprints'][section]:
                    raise ValueError('section_fingerprint_mismatch')
                if section in {'input_schema', 'output_schema'} and body is not None:
                    Draft202012Validator.check_schema(body)
                self.cache[key][section] = body
        return packet

    async def call(self, entry, arguments):
        required = ['input_schema']
        if entry['output_schema_state'] == 'declared':
            required.append('output_schema')
        await self.load([(entry, required)])
        key = (self.instance, self.view, entry['tool_key'], entry['tool_contract_revision'])
        schemas = self.cache[key]
        if any(section not in schemas for section in required):
            raise ValueError('exact_contract_not_acquired')
        Draft202012Validator(schemas['input_schema'], registry=Registry()).validate(arguments)
        binding = {'version': '1', 'access_view_id': self.view, 'expected_publication_revision': self.revision,
                   'expected_tool_contract_revision': entry['tool_contract_revision']}
        response = await self.session.send_request(types.ClientRequest(types.CallToolRequest(
            params=types.CallToolRequestParams(name=entry['name'], arguments=arguments,
                                               _meta=types.RequestParams.Meta(**{EXTENSION: binding})))), types.CallToolResult)
        if not response.isError and entry['output_schema_state'] == 'declared':
            Draft202012Validator(schemas['output_schema'], registry=Registry()).validate(response.structuredContent)
        return response
