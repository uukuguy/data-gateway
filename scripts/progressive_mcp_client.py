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

    async def find_tools(
        self,
        *,
        provider_id=None,
        toolset_id=None,
        operation_role=None,
        discovery_role=None,
        limit=20,
    ):
        """Read one filtered snapshot completely or fail without partial results."""
        filters = {
            k: v
            for k, v in {
                "provider_id": provider_id,
                "toolset_id": toolset_id,
                "operation_role": operation_role,
                "discovery_role": discovery_role,
            }.items()
            if v is not None
        }
        supported = self.declaration["entries"]["catalog"]["input_schema"]["properties"]
        if not filters or not filters.keys() <= supported.keys():
            raise ValueError("catalog_filter_unsupported")
        args = dict(view="tools", limit=limit, **filters)
        found, names, cursors = {}, set(), set()
        total = None
        for _ in range(128):
            page = await self.catalog(**args)
            if (
                page.get("view") != "tools"
                or page.get("status") != "ok"
                or page.get("source_accessed") is not False
                or not isinstance(page.get("items"), list)
                or len(page["items"]) > limit
                or type(page.get("total")) is not int
                or page["total"] < 0
                or (total is not None and total != page["total"])
            ):
                raise ValueError("invalid_catalog_page")
            total = page["total"]
            for item in page["items"]:
                key, name = item["tool_key"], item["name"]
                semantics = item["capability"]["semantics"]
                exploration = semantics.get("exploration")
                actual = dict(
                    provider_id=item["provider_id"],
                    toolset_id=item["toolset_id"],
                    operation_role=semantics.get("operation_role"),
                    discovery_role=exploration.get("role")
                    if isinstance(exploration, dict)
                    else None,
                )
                if any(actual[k] != v for k, v in filters.items()):
                    raise ValueError("catalog_filter_mismatch")
                if key in found or name in names:
                    raise ValueError("duplicate_catalog_entry")
                found[key] = item
                names.add(name)
            cursor = page.get("next_cursor")
            if (
                page.get("truncated") is False
                and cursor is None
                and len(found) == total
            ):
                return list(found.values())
            if (
                page.get("truncated") is not True
                or not page["items"]
                or len(found) >= total
                or not isinstance(cursor, str)
                or not cursor
                or cursor in cursors
            ):
                raise ValueError("invalid_catalog_continuation")
            cursors.add(cursor)
            args["cursor"] = cursor
        raise ValueError("catalog_page_budget_exceeded")

    async def read_path(self, provider_id, operation_roles):
        """Plan a declared read-only path. No business tool or source is called."""
        if (
            not isinstance(provider_id, str)
            or not provider_id
            or not isinstance(operation_roles, (tuple, list))
            or not all(isinstance(r, str) and r for r in operation_roles)
            or len(operation_roles) + 1 > self.declaration["limits"]["batch_items"]
        ):
            raise ValueError("invalid_read_path")
        path = []
        for role in (None, *operation_roles):
            filters = (
                {"operation_role": role}
                if role
                else {"discovery_role": "source-description/1"}
            )
            candidates = await self.find_tools(provider_id=provider_id, **filters)
            if path:
                previous = path[-1]["capability"]
                links = previous["semantics"].get("companion_tools")
                if (
                    not isinstance(links, list)
                    or "companion_tools" in previous["truncated_fields"]
                ):
                    raise ValueError("incomplete_companion_tools")
                candidates = [entry for entry in candidates if entry["name"] in links]
            if len(candidates) != 1 or candidates[0]["tool_key"] in {
                t["tool_key"] for t in path
            }:
                raise ValueError("no_unique_read_path")
            entry = candidates[0]
            effects = entry.get("effects") or {}
            if (
                effects.get("readOnlyHint") is not True
                or effects.get("destructiveHint") is not False
                or effects.get("openWorldHint") is not False
            ):
                raise ValueError("unsafe_read_path")
            if (
                not path
                and entry["capability"]["semantics"]["exploration"].get("arguments")
                != {}
            ):
                raise ValueError("invalid_source_description")
            path.append(entry)
        selections = [
            (
                entry,
                ["input_schema", "output_schema"]
                if entry["output_schema_state"] == "declared"
                else ["input_schema"],
            )
            for entry in path
        ]
        await self.load(selections)
        for entry, sections in selections:
            schemas = self.cache[
                self.instance,
                self.view,
                entry["tool_key"],
                entry["tool_contract_revision"],
            ]
            if any(schemas.get(section) is None for section in sections):
                raise ValueError("exact_contract_not_acquired")
            schema = schemas["input_schema"]
            if entry is path[0] and (
                schema.get("type") != "object"
                or schema.get("properties")
                or schema.get("required")
            ):
                raise ValueError("invalid_source_description")
        return path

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
