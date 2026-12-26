"""Toolset contract, loading and execution shared by every provider."""
from dataclasses import dataclass, field, replace
from copy import deepcopy
from functools import lru_cache
import importlib
import inspect
import json
import re
from pathlib import Path

import anyio
from jsonschema import Draft202012Validator
from referencing import Registry
from mcp.server.fastmcp.exceptions import ToolError
from mcp.types import CallToolResult, TextContent, ToolAnnotations

from .toolset_registry import ToolDefinition, ToolsetDefinition, ToolsetRegistry, ExecutionBinding

PLATFORM_NAMES = frozenset({'discover_gateway', 'describe_gateway_contract',
                            'discover_business_services', 'discover_data_capabilities',
                            'check_gateway_contract'})
# These live in extension toolsets that stay disabled. Publish one only when its
# capability is configured and neither toolset nor tool policy turned it off.
CONFIGURED_EXTENSION_TOOLS = frozenset({
    'find_operation_data', 'get_operation_series', 'get_operation_statistics',
    'query_operation_records', 'get_network_snapshot', 'search_operation_documents',
    'list_source_tables', 'query_source_metadata'})


class ToolNotAvailable(ToolError):
    # Keep unknown names and unpublished tools indistinguishable.
    reason = 'tool_not_available'


@dataclass
class RegisteredTool:
    definition: ToolDefinition
    handler: object
    annotations: ToolAnnotations = field(default_factory=ToolAnnotations)
    contract: dict = field(default_factory=dict)
    availability: dict = field(default_factory=lambda: {'status': 'configured', 'live_data_verified': False})
    provider: str | None = None
    metadata: dict = field(default_factory=dict)
    registration_id: str | None = None
    provider_metadata: dict = field(default_factory=dict)
    selection: dict = field(default_factory=dict)
    operation: dict = field(default_factory=dict)
    _input_validator: object = field(default=None, repr=False, compare=False)
    _input_schema_id: int | None = field(default=None, repr=False, compare=False)
    _output_validator: object = field(default=None, repr=False, compare=False)
    _output_schema_id: int | None = field(default=None, repr=False, compare=False)

    def input_validator(self):
        schema = self.definition.input_schema
        schema_id = id(schema)
        if self._input_validator is None or self._input_schema_id != schema_id:
            self._input_validator = validator(schema)
            self._input_schema_id = schema_id
        return self._input_validator

    def output_validator(self):
        schema = self.definition.output_schema
        if schema is None:
            return None
        schema_id = id(schema)
        if self._output_validator is None or self._output_schema_id != schema_id:
            self._output_validator = validator(schema)
            self._output_schema_id = schema_id
        return self._output_validator


@dataclass
class RegisteredToolset:
    definition: ToolsetDefinition
    tools: list[RegisteredTool]
    description: str
    provider: str
    version: str
    schemas: dict = field(default_factory=dict)
    concepts: dict = field(default_factory=dict)
    extend: bool = False
    metadata: dict = field(default_factory=dict)
    registration_id: str | None = None
    contract_document: dict = field(default_factory=dict)


def import_callable(target):
    module, separator, name = target.partition(':')
    if not separator or not module or not name or name.startswith('_'):
        raise ValueError('Expected explicit module:function execution target')
    handler = getattr(importlib.import_module(module), name)
    if not callable(handler):
        raise ValueError('Execution target is not callable')
    return handler


def validate_effects(annotations):
    """Require declarations; never infer safe effects from a tool name or transport."""
    values = annotations.model_dump() if isinstance(annotations, ToolAnnotations) else annotations
    if not isinstance(values, dict) or any(type(values.get(key)) is not bool
            for key in ('readOnlyHint', 'destructiveHint', 'openWorldHint')):
        raise ValueError('Explicit boolean effect annotations required: readOnlyHint, destructiveHint, openWorldHint')


def validate_schema(schema):
    # A single contract is checked on import, registration and publication.
    # Cache only successful checks of identical JSON, never a mutable document.
    encoded = json.dumps(schema, sort_keys=True, ensure_ascii=False, allow_nan=False)
    if len(encoded) <= 65536:
        return _checked_schema(encoded)
    _check_schema(schema)


@lru_cache(maxsize=512)
def _checked_schema(encoded):
    _check_schema(json.loads(encoded))


def _check_schema(schema):
    Draft202012Validator.check_schema(schema)
    def walk(value):
        if isinstance(value, dict):
            for key, child in value.items():
                if key in {'$ref', '$dynamicRef'} and (not isinstance(child, str) or not child.startswith('#')):
                    raise ValueError('Schemas must be self-contained; external references are forbidden')
                walk(child)
        elif isinstance(value, list):
            for child in value:
                walk(child)
    walk(schema)


def validator(schema):
    return Draft202012Validator(schema, registry=Registry())


def _closed_properties(schema):
    """Top-level names that are closed.

    Omitted additionalProperties is closed. True, or a subschema, stays open.
    """
    if not isinstance(schema, dict) or schema.get('type') != 'object':
        return None
    properties = schema.get('properties')
    if not isinstance(properties, dict):
        return None
    extra = schema.get('additionalProperties', False)
    if extra is True or isinstance(extra, dict):
        return None
    return properties


def unknown_argument_message(arguments, schema):
    """Reject undeclared top-level names before a handler can drop them."""
    properties = _closed_properties(schema)
    if properties is None or not isinstance(arguments, dict):
        return None
    unknown = [key for key in arguments if key not in properties]
    if not unknown:
        return None
    from .contracts import close_names
    legal = '合法参数来自 describe_gateway_contract 对该工具的 input_schema.properties。'
    if len(unknown) == 1 and isinstance(unknown[0], str):
        name = unknown[0]
        token = name.replace('~', '~0').replace('/', '~1')
        path = '/' + token
        detail = f"Additional properties are not allowed ('{name}' was unexpected)"
        found = close_names(name, list(properties))
        if len(found) == 1:
            extra = f' 未改写请求。唯一接近的参数名是 {found[0]}。'
        elif len(found) > 1:
            extra = ' 没有唯一的参数名改法。接近的参数名有 ' + '、'.join(found) + '。'
        else:
            extra = ' 没有唯一的参数名改法。'
    else:
        path = '/'
        shown = ', '.join(repr(key) for key in unknown)
        detail = f'Additional properties are not allowed ({shown} were unexpected)'
        extra = ' 没有唯一的参数名改法。'
    return f'Arguments do not match registered input contract。path={path}。{detail} 本调用未执行。{legal}{extra}'


async def invoke(handler, arguments):
    await anyio.lowlevel.checkpoint()
    if inspect.iscoroutinefunction(handler):
        response = await handler(**arguments)
    else:
        response = await anyio.to_thread.run_sync(lambda: handler(**arguments))
    if inspect.isawaitable(response):
        response = await response
    # Workers retain their capacity until cleanup; expired results must not escape.
    await anyio.lowlevel.checkpoint()
    return response


def record_business_status(observation, response, arguments=None):
    """Copy the returned packet status onto the open tool.execute span."""
    from .diagnostics import business_error_code, identifier
    if isinstance(arguments, dict):
        wait_seconds = arguments.get('wait_seconds')
        if type(wait_seconds) is int and wait_seconds > 0:
            observation['wait_seconds'] = wait_seconds
        background = arguments.get('background')
        if type(background) is bool:
            observation['background'] = background
        inline_limit = arguments.get('inline_limit')
        if type(inline_limit) is int and inline_limit > 0:
            observation['inline_limit'] = inline_limit
    value = response_value(response)
    if not isinstance(value, dict):
        return
    if value.get('status') in {'ok', 'partial', 'unavailable', 'error'}:
        observation['status'] = value['status']
    data = value.get('data')
    if isinstance(data, dict):
        job_id = identifier(data.get('job_id') or data.get('plan_ref'))
        if job_id:
            observation['job_id'] = job_id
        if type(data.get('cache_hit')) is bool:
            observation['cache_hit'] = data['cache_hit']
        read_from = data.get('read_from')
        if read_from in {'local_index', 'query_cache', 'source', 'declared_bindings', 'metric_defaults'}:
            observation['read_from'] = read_from
    code = business_error_code(value)
    if code:
        observation['error_code'] = code


def response_value(response):
    if isinstance(response, CallToolResult):
        return response.structuredContent
    if hasattr(response, 'model_dump'):
        return response.model_dump(mode='json')
    return response


def as_result(value):
    if isinstance(value, CallToolResult):
        return value
    value = response_value(value)
    return CallToolResult(content=[TextContent(type='text', text=json.dumps(value, ensure_ascii=False, allow_nan=False))],
                          structuredContent=value, isError=isinstance(value, dict) and value.get('status') == 'error')


def manifest_toolset(path, gateway, document=None):
    """An explicit local manifest is trusted configuration, never model-generated code."""
    document = json.loads(Path(path).read_text()) if document is None else document
    from .registration_contract import validate_contract
    document=validate_contract(document)
    connections=dict(gateway.catalog.settings.tool_connections)
    for key,value in document.get('connections',{}).items():
        if key in connections and connections[key]!=value:
            raise ValueError('Conflicting instance connection definition')
        connections[key]=value
    for key in ('id', 'title', 'description', 'provider', 'version'):
        if not isinstance(document.get(key), str) or not document[key].strip():
            raise ValueError('Missing toolset ' + key)
    factories={}
    if document.get('implementation') and any(t['execution']['kind']=='local' for t in document['tools']):
        factory=import_callable(document['implementation']['factory'])
        factories=factory(gateway,deepcopy(document)) if len(inspect.signature(factory).parameters)==2 else factory(gateway)
        if not isinstance(factories,dict):raise ValueError('Local factory must return a target-to-callable mapping')
    tools = []
    for item in document['tools']:
        allowed_tool = {'name', 'description', 'input_schema', 'output_schema', 'execution', 'environment_required', 'annotations', 'contract', 'metadata', 'id', 'selection', 'operation'}
        if set(item) - allowed_tool:
            raise ValueError('Unknown tool contract field')
        for key in ('name', 'description'):
            if not isinstance(item.get(key), str) or not item[key].strip():
                raise ValueError('Missing tool ' + key)
        for schema in (item['input_schema'], item['output_schema']):
            if schema is not None: validate_schema(schema)
        execution=dict(item['execution'])
        if execution.pop('environment_ref',None)=='instance':execution['environment_id']=gateway.catalog.settings.data_environment
        binding = ExecutionBinding(**execution)
        independent = item.get('environment_required', True) is False
        if type(item.get('environment_required', True)) is not bool:
            raise ValueError('environment_required must be boolean')
        if not independent and (gateway.catalog.settings.data_environment is None or binding.environment_id != gateway.catalog.settings.data_environment):
            raise ValueError('Tool data environment must match instance environment')
        if independent and binding.environment_id is not None:
            raise ValueError('Independent tool cannot declare a data environment')
        availability={'status':'configured','live_data_verified':False}
        if binding.kind == 'local':
            if document.get('implementation'):
                from mcp.server.fastmcp.tools import Tool
                function=factories.get(binding.target)
                if function is None:raise ValueError('Local factory does not implement '+binding.target)
                if isinstance(function,Tool):
                    method=function
                    if method.parameters!=item['input_schema'] or (method.fn_metadata.output_schema or {})!=item['output_schema'] or (method.annotations.model_dump(exclude_none=True) if method.annotations else {})!=item['annotations']:
                        raise ValueError('Local implementation does not match registered contract: '+item['name'])
                    declared_availability=(method.meta or {}).get('data-gateway/availability')
                    if declared_availability is not None:
                        if not isinstance(declared_availability,dict) or declared_availability.get('status') not in {'configured','not_configured','unknown'}:
                            raise ValueError('Invalid local capability declaration')
                        availability={**deepcopy(declared_availability),'live_data_verified':False}
                    async def handler(_method=method,**arguments):
                        response=await _method.run(arguments,convert_result=True)
                        if isinstance(response,tuple) and len(response)==2:return as_result(response[1])
                        return response
                else:
                    if not callable(function):raise ValueError('Local factory returned a non-callable implementation')
                    handler=function
            else:
                handler = import_callable(binding.target)
        else:
            from .toolset_transports import transport_handler
            handler = transport_handler(binding, item, connections)
        definition = ToolDefinition(tool_id=item.get('id',item['name']), name=item['name'], toolset_id=document['id'],
                                    description=item['description'], input_schema=item['input_schema'],
                                    output_schema=item['output_schema'], execution=binding, environment_required=not independent)
        tools.append(RegisteredTool(definition, handler, ToolAnnotations(**item.get('annotations', {})), item.get('contract', {}), availability=availability, metadata=item.get('metadata', {}), selection=item.get('selection') or {}, operation=item.get('operation') or {}))
    definition = ToolsetDefinition(document['id'], document['title'], tuple(t.definition for t in tools), enabled=document.get('enabled', True))
    return RegisteredToolset(definition, tools, document['description'], document['provider'], document['version'],
                             document.get('schemas', {}), document.get('concepts', {}), document.get('extend', False), document.get('metadata', {}), document['registration_id'], document)


def provider_names(group):
    """Names an operator can use for one provider: its id and its display name."""
    names = set()
    if group.provider:
        names.add(group.provider)
    provider_id = (group.metadata or {}).get('provider_id')
    if provider_id:
        names.add(provider_id)
    return names


class ToolsetRuntime:
    def __init__(self, gateway, *, replacements=None, managed_policy=None):
        settings = gateway.catalog.settings
        if hasattr(gateway, 'reset_tool_contexts'):
            gateway.reset_tool_contexts()
        else:
            for attr in ('_default_tool_context', '_native_bus_tool_context', '_bound_dataset_tool_context', '_grid_facade'):
                gateway.__dict__.pop(attr, None)
        self.environment_id = settings.data_environment
        self.tool_connections = deepcopy(settings.tool_connections)
        self.data_sources=gateway.data_sources.describe() if hasattr(gateway,'data_sources') else []
        self.registry = ToolsetRegistry()
        self.max_seconds = settings.limits.max_query_seconds
        self.tools = {}
        self.groups = {}
        self.schemas = {}
        from .platform_contracts import concepts
        self.concepts = concepts()
        self.registrations = {}
        replacements=replacements or {}
        replaced=set()
        for source in settings.toolset_sources:
            if source.startswith('python:'):
                groups=import_callable(source[len('python:'):])(gateway)
                selected=[]
                for group in groups:
                    from .registration_contract import validate_contract,provider_contract
                    identity=group.registration_id or validate_contract(provider_contract(group))['registration_id']
                    if identity in replacements:
                        group=manifest_toolset(replacements[identity],gateway);replaced.add(identity)
                    selected.append(group)
                groups=selected
            else:
                path=Path(source)
                if not path.is_absolute():path=gateway.catalog.root/path
                data=json.loads(path.read_text());documents=data.get('registrations',[data]);groups=[]
                for document in documents:
                    from .registration_contract import validate_contract
                    identity=validate_contract(document)['registration_id']
                    if identity in replacements:
                        groups.append(manifest_toolset(replacements[identity],gateway));replaced.add(identity)
                    else:groups.append(manifest_toolset(path,gateway,document))
            for group in groups:self.register(group)
        for identity,path in replacements.items():
            if identity not in replaced:self.register(manifest_toolset(path,gateway))
        managed_policy=managed_policy or {}
        self.provider_lifecycle=deepcopy(managed_policy.get('provider_lifecycle') or {})
        self.group_policy = {**settings.tool_selection.toolsets,**{k:v for k,v in managed_policy.get('toolsets',{}).items() if k in self.registry.toolsets}}
        tool_policy={**settings.tool_selection.tools,**{k:v for k,v in managed_policy.get('tools',{}).items() if k in self.registry.tools}}
        for key, group in self.groups.items():
            if not self.provider_global(key):
                continue
            provider_id = (group.metadata or {}).get('provider_id')
            if self._provider_admitted(provider_id):
                self.group_policy[key] = True
                for tool in group.tools:
                    tool_policy.pop(tool.definition.tool_id, None)
            else:
                self.group_policy[key] = False
        self.suspended_providers = {key for key, enabled in (managed_policy.get('providers') or {}).items() if enabled is False}
        suspended_toolsets = {key for key, group in self.groups.items() if provider_names(group) & self.suspended_providers}
        # 下线只收回对外目录。各工具集自己的开通或停用留在 admitted，不写进停用。
        self.admitted = {key: self.group_enabled(key) for key in self.groups}
        admission_policy = dict(self.group_policy)
        for key in suspended_toolsets:
            self.group_policy[key] = False
        self.states = self.registry.states(toolsets=admission_policy, tools=tool_policy)
        selected_toolsets = {**settings.tool_selection.toolsets, **managed_policy.get('toolsets', {})}
        selected_tools = {**settings.tool_selection.tools, **managed_policy.get('tools', {})}
        explicit_off_toolsets = {key for key, enabled in selected_toolsets.items() if enabled is False} | suspended_toolsets
        explicit_off_tools = {key for key, enabled in selected_tools.items() if enabled is False}
        for tool in self.tools.values():
            name = tool.definition.name
            state = self.states.get(tool.definition.tool_id)
            if name not in CONFIGURED_EXTENSION_TOOLS or state is None:
                continue
            if state.get('reason') != 'toolset_disabled' or tool.availability.get('status') != 'configured':
                continue
            if (tool.definition.toolset_id in explicit_off_toolsets or tool.definition.tool_id in explicit_off_tools
                    or name in explicit_off_tools):
                continue
            self.states[tool.definition.tool_id] = {'enabled': True, 'reason': None}
        # Store the effective startup policy in the registry snapshot as well.
        snapshot = ToolsetRegistry()
        for group in self.groups.values():
            snapshot.register(replace(group.definition, enabled=self.admitted[group.definition.toolset_id],
                tools=tuple(replace(t.definition, enabled=self.states[t.definition.tool_id]['enabled']) for t in group.tools)))
        self.registry = snapshot
        self.published = {name for name, tool in self.tools.items() if self.states[tool.definition.tool_id]['enabled'] and tool.definition.toolset_id not in suspended_toolsets and tool.availability.get('status') != 'not_configured'}
        from .read_admission import admit_reads
        self.read_admission = admit_reads(self)
        for attribute in ('_default_tool_context','_native_bus_tool_context','_bound_dataset_tool_context'):
            context=getattr(gateway,attribute,None)
            if context is not None:context.set_publication({tool.definition.execution.target:name for name,tool in self.tools.items() if name in self.published and tool.definition.execution.kind=='local'})

    def register(self, group):
        if not isinstance(group, RegisteredToolset) or not group.description or not group.provider or not group.version:
            raise ValueError('Toolset must provide description, provider and version')
        from .registration_contract import validate_contract,provider_contract
        normalized=validate_contract(provider_contract(group))
        group.registration_id=group.registration_id or normalized['registration_id']
        if group.registration_id in self.registrations:raise ValueError('Duplicate registration identity')
        if group.definition.references or any(t.definition.requires for t in group.tools):
            raise ValueError('Cross-toolset references and dependency graphs are not supported')
        if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', group.definition.toolset_id):
            raise ValueError('Invalid toolset identity')
        definitions = tuple(t.definition for t in group.tools)
        if definitions != group.definition.tools:
            raise ValueError('Toolset members and execution registrations disagree')
        for tool in group.tools:
            if not re.fullmatch(r'[A-Za-z0-9_.-]{1,128}', tool.definition.name) or not tool.definition.tool_id:
                raise ValueError('Tool identity must equal its unique public name')
            if type(tool.definition.environment_required) is not bool:
                raise ValueError('environment_required must be boolean')
            if tool.definition.name in PLATFORM_NAMES:
                raise ValueError('Tool collides with platform interface')
            if tool.definition.execution.kind != 'mcp': validate_effects(tool.annotations)
            if not callable(tool.handler):
                raise ValueError('Missing tool execution handler')
            for schema in (tool.definition.input_schema, tool.definition.output_schema):
                if schema is not None: validate_schema(schema)
                elif tool.definition.execution.kind != 'mcp': raise ValueError('Output schema required')
            environment = tool.definition.execution.environment_id
            if tool.definition.environment_required and (self.environment_id is None or environment != self.environment_id):
                raise ValueError('Data-bound tool requires explicit matching environment')
            if not tool.definition.environment_required and environment is not None:
                raise ValueError('Independent tool cannot bind a data environment')
            if environment is not None and environment != self.environment_id:
                raise ValueError('Tool data environment must match instance environment')
        for collection, incoming in ((self.schemas, group.schemas), (self.concepts, group.concepts)):
            for key, value in incoming.items():
                if key in collection and collection[key] != value:
                    raise ValueError('Conflicting registered contract: ' + key)
        for schema in group.schemas.values():
            validate_schema(schema)
        key = group.definition.toolset_id
        if group.extend:
            if key not in self.groups:
                raise ValueError('Cannot extend an unregistered toolset')
            current = self.groups[key]
            combined = replace(current.definition, tools=current.definition.tools + group.definition.tools)
            trial = ToolsetRegistry()
            for existing in self.groups.values():
                trial.register(combined if existing.definition.toolset_id == key else existing.definition)
            trial.validate()
            self.registry = trial
            self.groups[key] = replace(current, definition=combined, tools=current.tools + group.tools)
        else:
            self.registry.register(group.definition)
            self.groups[key] = group
        self.registrations[group.registration_id]=group
        for tool in group.tools:
            tool.registration_id=group.registration_id
            tool.provider_metadata=deepcopy(group.metadata)
            tool.provider = tool.provider or group.provider
        self.tools.update({tool.definition.name: tool for tool in group.tools})
        self.schemas.update(deepcopy(group.schemas))
        self.concepts.update(deepcopy(group.concepts))

    def catalog(self):
        groups = []
        for key, group in self.groups.items():
            admitted = self.admitted[key]
            # Management inventory is independent of publication and connection readiness.
            members = [tool.definition.name for tool in group.tools]
            configured = [tool.definition.name for tool in group.tools if tool.availability.get('status') != 'not_configured']
            inactive = [tool.definition.name for tool in group.tools if tool.availability.get('inactive') is True and tool.availability.get('status')=='not_configured']
            required = len(members)-len(inactive)
            configuration = 'configured' if configured and len(configured)==required else 'partial' if configured else 'inactive' if inactive and not required else 'not_configured'
            groups.append({'id': key, 'title': group.definition.title, 'description': group.description,
                           'provider': group.provider, 'providers': sorted({t.provider for t in group.tools}), 'version': group.version,
                           'metadata':deepcopy(group.metadata), 'metadata_verification':'provider_declared',
                           'enabled': admitted,
                           'provider_enabled': not (provider_names(group) & self.suspended_providers),
                           'provider_lifecycle':deepcopy(self.provider_lifecycle.get((group.metadata or {}).get('provider_id') or group.provider,{})),
                           'tools': members, 'configured_tools': configured, 'inactive_tools': inactive, 'configuration_status': configuration,
                           'registrations': [{'registration_id':g.registration_id,'provider':g.provider,'version':g.version,'metadata':deepcopy(g.metadata)} for g in self.registrations.values() if g.definition.toolset_id==key],
                           'published_tools': [n for n in members if n in self.published]})
        availability = {}
        for name, tool in self.tools.items():
            state = self.states[tool.definition.tool_id]
            if tool.availability.get('status') == 'not_configured':
                continue
            availability[name] = deepcopy(tool.availability)
            if not state['enabled']:
                availability[name].update(configuration_status=availability[name]['status'], status='disabled', reason=state['reason'])
        for name in PLATFORM_NAMES:
            availability[name] = {'status': 'configured', 'live_data_verified': False}
        return {'toolsets': groups, 'platform_tools': sorted(PLATFORM_NAMES),
                'published_tools': sorted(self.published | PLATFORM_NAMES),
                'unpublished_tools': sorted(self.tools.keys() - self.published),
                'configured_tools': sorted(n for n, a in availability.items() if a['status'] == 'configured'),
                'tool_states':{name:{**self.states[tool.definition.tool_id],'id':tool.definition.tool_id} for name,tool in self.tools.items()},
                'tool_availability': availability, 'data_environment': self.environment_id,
                'data_environment_scope':'instance default and corresponding configured data_sources only; each provider source declares its own data_environment; database snapshot labels do not describe bus sources',
                'data_sources':deepcopy(self.data_sources),
                'live_data_verified': False, 'publication_basis': 'registered toolsets; enablement and data coverage are separate'}

    def provider_global(self, key):
        from .gateway_contracts import is_provider_global_document
        group = self.groups.get(key)
        return bool(group and is_provider_global_document(group.contract_document))

    def _provider_admitted(self, provider_id):
        if not provider_id:
            return True
        specific = []
        only_global = []
        for key, group in self.groups.items():
            if (group.metadata or {}).get('provider_id') != provider_id:
                continue
            # A classification with only pending upstream tools is not an admitted business capability.
            # Keep helper-only integration usable until an actual business tool becomes available.
            if not group.tools and (group.metadata or {}).get('mcp_refresh'):
                continue
            enabled = self.group_policy.get(key, group.definition.enabled)
            if self.provider_global(key):
                only_global.append(enabled)
            else:
                specific.append(enabled)
        # A provider that also has business toolsets opens its global tools only with one of those.
        # A registration that is entirely provider_global opens when that toolset itself is enabled.
        return any(specific) if specific else any(only_global)

    def group_enabled(self, key):
        if self.provider_global(key):
            return self._provider_admitted((self.groups[key].metadata or {}).get('provider_id'))
        return self.group_policy.get(key, self.groups[key].definition.enabled)

    def _resolve_next_actions(self, tool, response):
        value=response_value(response)
        if not isinstance(value,dict) or not isinstance(value.get('provenance'),dict):return response
        provenance=value['provenance']
        if provenance.get('next_action_scope')!='provider':return response
        provider_id=tool.provider_metadata.get('provider_id');resolved=[]
        for action in provenance.get('next_actions',[]):
            if not isinstance(action,dict):continue
            matches=[candidate for name,candidate in self.tools.items() if name in self.published
                     and candidate.provider_metadata.get('provider_id')==provider_id
                     and (candidate.definition.tool_id==action.get('tool') or candidate.definition.name==action.get('tool'))]
            if len(matches)!=1:continue
            candidate=matches[0]
            try:candidate.input_validator().validate(action.get('arguments',{}))
            except Exception:continue
            resolved.append((action, {**action, 'tool': candidate.definition.name}))
        if 'navigation' in provenance:
            from .navigation import project_navigation
            project_navigation(value.get('data') or {}, provenance, resolved)
        else:
            provenance['next_actions'] = [target for _, target in resolved]
        provenance['next_action_scope'] = 'published'
        return as_result(value)

    async def call(self, name, arguments, *, include_unpublished=False):
        from .contracts import unique_near_name
        if name not in self.tools or (name not in self.published and not include_unpublished):
            from .provider_access import current_grant
            grant = current_grant.get()
            candidates = self.tools if include_unpublished else self.published
            suggestion = unique_near_name(name, sorted(
                candidate for candidate in candidates
                if grant is None or grant.allows(self.tools[candidate])
            ))
            message = 'Unknown tool: ' + str(name) + '。本调用未执行。合法工具名来自 discover_gateway 的 tools[].name。'
            if suggestion:
                message += f' 未改写请求。唯一接近的已发布工具是 {suggestion}。'
            else:
                message += ' 没有唯一的工具名改法。'
            raise ToolNotAvailable(message)
        tool = self.tools[name]
        from jsonschema.exceptions import ValidationError
        from .diagnostics import span
        rejected = unknown_argument_message(arguments, tool.definition.input_schema)
        if rejected:
            raise ToolError(rejected)
        try:
            tool.input_validator().validate(arguments)
        except ValidationError as exc:
            parts = [str(part).replace('~', '~0').replace('/', '~1') for part in exc.absolute_path]
            path = '/' + '/'.join(parts) if parts else '/'
            extra = ''
            if exc.validator == 'additionalProperties' and isinstance(exc.instance, dict):
                properties = list((exc.schema or {}).get('properties', {}))
                unexpected = [key for key in exc.instance if key not in set(properties)]
                if len(unexpected) == 1 and isinstance(unexpected[0], str):
                    token = unexpected[0].replace('~', '~0').replace('/', '~1')
                    path = '/' + token if path == '/' else path + '/' + token
                    suggestion = unique_near_name(unexpected[0], properties)
                    if suggestion:
                        extra = f' 未改写请求。唯一接近的参数名是 {suggestion}。'
                    else:
                        extra = ' 没有唯一的参数名改法。'
            message = f'Arguments do not match registered input contract。path={path}。{exc.message} 本调用未执行。合法参数来自 describe_gateway_contract 对该工具的 input_schema。' + extra
            raise ToolError(message) from None
        try:
            with anyio.fail_after(self.max_seconds):
                with span('tool.execute') as observation:
                    observation.update(toolset_id=tool.definition.toolset_id, provider=tool.provider)
                    provider_id = (tool.provider_metadata or {}).get("provider_id")
                    if provider_id:
                        observation["provider_id"] = provider_id
                    response = await invoke(tool.handler, arguments)
                    record_business_status(observation, response, arguments)
            value = response_value(response)
            output_validator = tool.output_validator()
            if output_validator is not None and not (isinstance(response, CallToolResult) and response.isError):
                output_validator.validate(value)
            resolved = self._resolve_next_actions(tool, response)
            # Local and HTTP handlers may return a plain structured object.
            return as_result(resolved) if isinstance(resolved, dict) else resolved
        except ToolError:
            raise
        except TimeoutError:
            raise ToolError('Tool execution deadline exceeded') from None
        except ValidationError:
            raise ToolError('Response does not match registered output contract') from None
        except Exception as exc:
            leaves = [exc]
            while len(leaves) == 1 and isinstance(leaves[0], BaseExceptionGroup):
                leaves = list(leaves[0].exceptions)
            if len(leaves) == 1 and isinstance(leaves[0], ToolError):
                raise leaves[0] from None
            raise ToolError('Tool execution failed; inspect gateway diagnostics') from None
