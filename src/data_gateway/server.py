"""MCP platform: load registered toolsets, expose contracts and dispatch calls."""
import argparse
import asyncio
import hmac
import json
import os
from pathlib import Path
from typing import Literal
from types import SimpleNamespace
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
import uvicorn

from .provider_access import access_scope, current_grant, load_grants, parse_grants, visible_runtime
from .diagnostic_mcp import DiagnosticFastMCP as FastMCP
from .contracts import Result, gap, result
from .contract_publication import ContractPublicationError, publish_contract, read_contract_updated_at
from .instance_context import InstanceContext
from .toolset_runtime import ToolsetRuntime, as_result
from .registered_contracts import RegisteredContracts


class RegisteredToolManager:
    def __init__(self, platform, runtime):
        self.platform, self.runtime = platform, runtime

    def list_tools(self):
        tools = list(self.platform.list_tools())
        for name in sorted(visible_runtime(self.runtime).published):
            registered = self.runtime.tools[name]
            tool = registered.definition
            from .capability_summary import capability_for
            metadata = {'data-gateway/toolset': tool.toolset_id,'data-gateway/capability':capability_for(registered)}
            if (registered.provider_metadata or {}).get('provider_type') == 'mcp_service':
                metadata.update({'data-gateway/provider-id': registered.provider_metadata['provider_id'],
                                 'data-gateway/native-tool': tool.execution.target.partition('/')[2]})
            tools.append(SimpleNamespace(name=name, title=None, description=tool.description,
                         parameters=tool.input_schema, output_schema=tool.output_schema,
                         annotations=registered.annotations, icons=None, meta=metadata))
        return tools

    async def call_tool(self, name, arguments, **options):
        # Resolve the runtime and validate without yielding; source waits use this binding.
        bound_runtime = self.runtime
        context = options.get('context')
        try:
            request_meta = getattr(getattr(context, 'request_context', None), 'meta', None)
        except (ValueError, LookupError):
            request_meta = None
        from .progressive_discovery import EXTENSION, ProtocolError
        metadata = request_meta.model_dump() if hasattr(request_meta, 'model_dump') else (request_meta or {})
        if EXTENSION in metadata:
            try:
                self.progressive_snapshot().validate_call(name, metadata[EXTENSION])
            except ProtocolError as exc:
                from mcp.types import CallToolResult, TextContent
                packet = {'status': 'error', 'executed': False, 'error': exc.packet()}
                return CallToolResult(isError=True, structuredContent=packet,
                                      content=[TextContent(type='text', text=json.dumps(packet))])
        if self.platform.get_tool(name) is not None:
            return await self.platform.call_tool(name, arguments, **options)
        grant = current_grant.get()
        if grant is not None and (name not in bound_runtime.tools or not grant.allows(bound_runtime.tools[name])):
            raise ValueError("Tool not authorized")
        return await bound_runtime.call(name, arguments)


def attach_startup_binding(gateway, state_dir):
    """One saved binding for a database gateway, before tools load. Other backends get no store."""
    settings = gateway.catalog.settings
    if settings.data_backend != 'database':
        return None
    store = gateway.data_sources.attach_binding_store(state_dir, _binding_repo_root(gateway.catalog.root))
    # An existing active file is left as saved. A first start is dameng or sqlite, never synthetic.
    driver = settings.database.driver if settings.database is not None else None
    store.prepare(defaults={'name': 'dameng' if driver == 'dameng' else 'sqlite'})
    return store


def _binding_repo_root(catalog_root):
    # catalog.root is the gateway file's parent. Binding files live at <repo>/config/.
    catalog_root = Path(catalog_root)
    marker = Path('config/gateway.database.sqlite.json')
    if (catalog_root / marker).is_file():
        return catalog_root
    if (catalog_root.parent / marker).is_file():
        return catalog_root.parent
    return catalog_root


def create_server(gateway, host='127.0.0.1', port=8000):
    from .toolset_management import ToolsetManagement
    state_dir = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime'))
    attach_startup_binding(gateway, state_dir)
    management = ToolsetManagement(gateway, state_dir)
    runtime = management.runtime
    from .mcp_services import Registry
    service_registry = Registry(Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime'))/'mcp-services')
    def service_list():
        grant=current_grant.get()
        return service_registry.list_public(None if grant is None else grant.mcp_services)
    def services_revision():
        import hashlib
        return hashlib.sha256(json.dumps(service_list(),sort_keys=True,separators=(',',':')).encode()).hexdigest()
    allowed_hosts = ['127.0.0.1:*', 'localhost:*', '[::1]:*', f'{host}:*']
    # Docker Desktop clients reach the host through this name, retaining the
    # gateway's published port. Keep DNS rebinding checks for all other hosts.
    allowed_hosts.append(f'host.docker.internal:{port}')
    allowed_hosts.extend(filter(None, os.getenv('DATA_GATEWAY_ALLOWED_HOSTS', '').split(',')))
    public_url=os.getenv('DATA_GATEWAY_PUBLIC_URL')
    if public_url:
        address=urlsplit(public_url)
        if address.hostname:
            allowed_hosts.append(f'{address.hostname}:{address.port or (443 if address.scheme == "https" else 80)}')
    mcp = FastMCP('sgai-grid-data-gateway', host=host, port=port, json_response=True, stateless_http=True,
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
                  instructions='任务选中本服务后初始化；复用同版本授权目录与契约缓存。使用握手声明的轻量目录或discover_gateway获取网关公共规则与可见providers的self_description。业务能力、探索入口、流程、预算和引用语义以各provider及工具声明为准，不推断其他provider具有相同能力。按需用describe_gateway_contract读取精确契约，分段读取使用expected_revision。工具完整标识来自发现结果，统一在当前网关会话调用。契约更新使用check_gateway_contract；工具发布不证明源端连通或数据覆盖。')
    from importlib.metadata import version
    from .instance_identity import data_source_label, instance_identity, published_data_environment
    # data_environment names the data boundary. Capstone v1 still requires data_source.label.
    identity = instance_identity()
    def current_identity():
        visible = visible_runtime(runtime)
        return {**identity, 'data_environment':published_data_environment(visible),
                'data_source':data_source_label(gateway.catalog.settings,visible)}
    from .mcp_identity import attach_server_title
    attach_server_title(mcp._mcp_server, '电网运行数据网关 · ' + identity['instance_name'])
    mcp._mcp_server.version = version('data-gateway')
    original_capabilities = mcp._mcp_server.get_capabilities
    def capabilities_with_identity(notification_options, experimental_capabilities):
        return original_capabilities(notification_options,
            {**experimental_capabilities, 'data-gateway/identity': current_identity(),
             'data-gateway/progressive-discovery': progressive_snapshot().declaration()})
    mcp._mcp_server.get_capabilities = capabilities_with_identity

    def progressive_snapshot():
        from mcp.types import Tool
        from .progressive_discovery import Snapshot, fingerprint
        manager = mcp._tool_manager
        platform = getattr(manager, 'platform', manager)
        platform_tools = [Tool(name=t.name, description=t.description, inputSchema=t.parameters,
                               outputSchema=t.output_schema, annotations=t.annotations) for t in platform.list_tools()]
        grant = current_grant.get()
        access_view = fingerprint({'scope': 'instance' if grant is None else 'restricted',
                                  'providers': sorted(grant.providers) if grant else [],
                                  'mcp_services': sorted(grant.mcp_services) if grant else []})
        visible = visible_runtime(runtime)
        service = RegisteredContracts(visible, platform_tools)
        return Snapshot(service, current_identity(), access_view)

    @mcp.resource('gateway://discovery/v1/{operation}/{request}', mime_type='application/json')
    async def progressive_resource(operation: str, request: str) -> str:
        from .progressive_discovery import decode_request, ProtocolError, canonical
        snapshot = progressive_snapshot()
        try:
            if operation not in {'catalog', 'contracts', 'check'}:
                raise ProtocolError('unknown_operation', 'Unknown progressive discovery operation')
            response = snapshot.handle(operation, decode_request(request))
        except ProtocolError as exc:
            response = snapshot.envelope(status='error', error=exc.packet())
        return canonical(response).decode()

    contracts = None
    async def contract_service():
        nonlocal contracts
        if current_grant.get() is not None:
            return RegisteredContracts(visible_runtime(runtime),
                [t for t in await mcp.list_tools() if t.name not in runtime.tools],
                contract_updated_at=read_contract_updated_at())
        if contracts is None:
            contracts = RegisteredContracts(runtime, [t for t in await mcp.list_tools() if t.name not in runtime.tools],
                                            contract_updated_at=read_contract_updated_at())
        return contracts

    annotations = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)

    def platform_response(data):
        from .diagnostics import current_trace
        return as_result(result('ok', data, provenance=current_trace()))

    def publication_error(exc):
        return as_result(result('error', gaps=[gap('contract_publication_unavailable', f'{exc} 这不是契约未变化。')]))

    async def published_contracts():
        try:
            return await contract_service()
        except ContractPublicationError as exc:
            return publication_error(exc)

    @mcp.tool(annotations=annotations)
    async def discover_gateway() -> Result:
        """发现已发布的提供方、工具集与工具及其组合策略，不读取业务数据。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response({**service.discover(), 'instance': current_identity(), 'mcp_services':service_list(),'mcp_services_revision':services_revision()})

    @mcp.tool(annotations=annotations)
    async def describe_gateway_contract(tool_name: str | None = None, concept: str | None = None,
                                        schema_ref: str | None = None, record_type: str | None = None,
                                        operation: str | None = None, provider_id: str | None = None,
                                        expected_revision: str | None = None, section: Literal['complete','usage','input_schema','output_schema'] = 'complete') -> Result:
        """读取契约；默认完整兼容。tool_name可配section=usage先读用途组合，或input_schema/output_schema精确读参数结果；用expected_revision核对版本。操作歧义和过期版本拒绝。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response(service.describe(tool_name, concept, schema_ref, record_type, operation, provider_id, expected_revision, section))

    @mcp.tool(annotations=annotations)
    async def discover_business_services() -> Result:
        """列出已开通提供方及其已发布工具集。未开通的提供方不出现。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response(service.discover())

    @mcp.tool(annotations=annotations)
    async def discover_data_capabilities() -> Result:
        """列出已开通提供方及其已发布工具。不返回未开通提供方，不扫描表或数据覆盖。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response(service.discover())

    @mcp.tool(annotations=annotations)
    async def check_gateway_contract() -> Result:
        """读取本实例已发布契约的更新时间。不访问业务数据，不生成完整 Schema，不返回工具目录。读取失败不是契约未变化。"""
        try:
            stamp = read_contract_updated_at()
        except ContractPublicationError as exc:
            return publication_error(exc)
        return platform_response({'instance_id': identity['instance_id'], 'contract_updated_at': stamp,'mcp_services_revision':services_revision()})

    @mcp.resource('gateway://guide', mime_type='application/json')
    async def gateway_guide_resource() -> str:
        return json.dumps((await contract_service()).describe(), ensure_ascii=False)

    @mcp.resource('gateway://contracts/{tool_name}', mime_type='application/json')
    async def gateway_tool_resource(tool_name: str) -> str:
        return json.dumps((await contract_service()).describe(tool_name=tool_name), ensure_ascii=False)

    @mcp.resource('gateway://schemas/{schema_ref}', mime_type='application/json')
    async def gateway_schema_resource(schema_ref: str) -> str:
        return json.dumps((await contract_service()).describe(schema_ref=schema_ref), ensure_ascii=False)

    @mcp.resource('gateway://mcp-services', mime_type='application/json')
    async def mcp_services_resource() -> str:
        return json.dumps({'services':service_list(),'revision':services_revision(),'access':'Optional native service sessions for resources and prompts. Published provider tools are discovered and called through the main gateway.'},ensure_ascii=False)

    @mcp.custom_route('/admin/mcp-services', methods=['POST'])
    async def manage_mcp_services(request):
        origin=request.headers.get('origin')
        if origin and urlsplit(origin).netloc!=request.headers.get('host'):
            return JSONResponse({'error':'Cross-origin writes are disabled'},403)
        try:
            payload=await request.json()
            if not isinstance(payload,dict):raise ValueError('Object payload required')
            outcome=await service_registry.manage(payload)
            if outcome.get('ok') is False:
                return JSONResponse({**outcome,**(await service_registry.manage({'action':'list'}))},502)
            return JSONResponse({**outcome,**(await service_registry.manage({'action':'list'}))})
        except (ValueError,KeyError,TypeError):
            return JSONResponse({'error':'Invalid MCP service management request'},400)

    @mcp.custom_route('/health', methods=['GET'])
    async def health(request):
        return JSONResponse({'status': 'ok', 'service': 'data-gateway', 'source_checked': False})

    management_lock = asyncio.Lock()
    from .data_maintenance import DataMaintenanceService
    data_maintenance = DataMaintenanceService(gateway, lambda provider: provider not in runtime.suspended_providers)

    def bind_runtime(new_runtime):
        nonlocal runtime, contracts
        runtime = new_runtime
        mcp._tool_manager.runtime = runtime
        mcp.data_tool_registry = runtime.registry
        mcp.toolset_runtime = runtime
        contracts = None
        publish_contract(runtime, mcp._tool_manager.platform.list_tools(), mcp.instructions)

    def admission_response(new_runtime, documents):
        bind_runtime(new_runtime)
        catalog = runtime.catalog()
        enabled = {group['id']: group['enabled'] for group in catalog['toolsets']}
        held = sorted({doc['id'] for doc in documents if not enabled.get(doc['id'], False)})
        updated = sorted({doc['id'] for doc in documents if enabled.get(doc['id'], False)})
        return JSONResponse({'status': 'imported' if held else 'updated', 'held_toolsets': held,
                             'updated_toolsets': updated, 'generation': management.generation, **catalog})

    @mcp.custom_route('/admin/toolsets', methods=['POST'])
    async def manage_toolsets(request):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'error': 'Cross-origin writes are disabled'},403)
        try:
            payload = await request.json()
            if payload.get('action') in {'inspect_upstream_tools','verify_upstream_tool'}:
                from .mcp_refresh import source_documents
                from .mcp_verification import inspect_tools, verify_tool
                key=payload.get('connection_id')
                sources=source_documents(management.documents().values(),key)
                if not sources:raise ValueError('未登记此MCP连接，请先刷新注册目录')
                connection=sources[0]['connections'][key]
                known={name for doc in sources for name in doc['metadata']['mcp_refresh'].get('observed',{})}
                if payload['action']=='inspect_upstream_tools':
                    return JSONResponse({'tools':await inspect_tools(connection,known)})
                if payload.get('name') not in known:raise ValueError('工具不在已发现目录中，请先刷新提供方')
                return JSONResponse(await verify_tool(connection,name=payload['name'],arguments=payload['arguments'],fingerprint=payload['fingerprint']))
            if payload.get('action') == 'verify_tool':
                import time
                name, arguments = payload.get('name'), payload.get('arguments')
                if not isinstance(name, str) or not isinstance(arguments, dict):
                    raise ValueError('name必须为工具名称，arguments必须为JSON对象')
                started = time.monotonic()
                result = await runtime.call(name, arguments, include_unpublished=True)
                elapsed = round(time.monotonic() - started, 3)
                return JSONResponse({'status': 'verified', 'response': result.model_dump(mode='json', exclude_none=True), 'state': {'elapsed_seconds': elapsed}})
            if payload.get('action') == 'import_mcp':
                if gateway.catalog.settings.data_environment is None:
                    raise ValueError('Configure the instance data environment before importing data tools')
                from .toolset_import import connection_identity, installation_contract, prepare_mcp_connection
                connection = prepare_mcp_connection(payload, environment_id=gateway.catalog.settings.data_environment, timeout=30)
                supplied = payload.get('connection_id') or connection_identity(connection['url'])
                async with management_lock:
                    generation = payload.get('generation') or management.generation
                document = await installation_contract(connection, connection_id=supplied)
                async with management_lock:
                    incoming = management._incoming(document)
                    published = await asyncio.to_thread(management.publish_contract, document, allow_removals=payload.get('allow_removals', False), expected_generation=generation, hold_new_toolsets=True)
                    return admission_response(published, incoming)
            if payload.get('action') == 'import_contract':
                from .registration_contract import validate_contract
                from .toolset_import import discover
                from .mcp_adaptation import matches_native
                from .mcp_refresh import verify_refresh_snapshot
                document = validate_contract(payload['document'])
                async with management_lock:
                    generation = payload.get('generation') or management.generation
                    incoming = management._incoming(document)
                    connections = dict(gateway.catalog.settings.tool_connections)
                    for current in management.documents().values():
                        connections.update(current.get('connections', {}))
                upstream = {}
                for contract in incoming:
                    connections.update(contract.get('connections', {}))
                    source = contract.get('metadata', {}).get('mcp_refresh')
                    if source:
                        key = source['connection_id']
                        if key not in connections:
                            raise ValueError('Missing instance connection: ' + key)
                        connection_key = (key, json.dumps(connections[key], sort_keys=True))
                        if connection_key not in upstream:
                            upstream[connection_key] = await discover(connections[key])
                    for tool in contract['tools']:
                        execution = tool['execution']
                        if execution['kind'] != 'mcp':
                            continue
                        key, _, name = execution['target'].partition('/')
                        if key not in connections:
                            raise ValueError('Missing instance connection: ' + key)
                        connection_key = (key, json.dumps(connections[key], sort_keys=True))
                        if connection_key not in upstream:
                            upstream[connection_key] = await discover(connections[key])
                        native = upstream[connection_key].get(name)
                        if native is None or not matches_native(native, tool):
                            raise ValueError('Provider MCP tool does not match the imported contract: ' + name)
                verify_refresh_snapshot(incoming, {key[0]: value for key, value in upstream.items()})
                async with management_lock:
                    published = await asyncio.to_thread(management.publish_contract, document, allow_removals=payload.get('allow_removals', False), expected_generation=generation, hold_new_toolsets=True)
                    return admission_response(published, incoming)
            if payload.get('action') == 'register':
                async with management_lock:
                    ticket = management.tickets.get(payload.get('ticket'))
                    generation = payload.get('generation') or management.generation
                if ticket is not None:
                    from .toolset_import import discover
                    current = await discover(ticket['connection'])
                    for name in payload.get('selections', {}):
                        before, after = ticket['tools'].get(name), current.get(name)
                        if before is None or after is None or any(before.get(k) != after.get(k) for k in ('inputSchema', 'outputSchema', 'annotations')):
                            raise ValueError('Upstream tool contract changed; discover again')
                async with management_lock:
                    request_payload = {**payload, 'hold_new_toolsets': True, 'generation': generation}
                    published = await asyncio.to_thread(management.publish, request_payload)
                    return admission_response(published, [{'id': payload['toolset_id']}])
            if payload.get('action') == 'apply_mcp_refresh':
                from .mcp_refresh import verify_refresh_snapshot
                from .toolset_import import discover
                import time
                async with management_lock:
                    ticket = management.tickets.get(payload.get('ticket'))
                    if ticket is None or 'refresh_document' not in ticket:
                        raise ValueError('刷新预览已失效，请重新预览')
                    if time.monotonic() - ticket['created'] > 900:
                        raise ValueError('刷新预览已过期，请重新预览')
                    generation = ticket.get('generation')
                    if generation is None or ('generation' in payload and payload['generation'] != generation):
                        raise ValueError('刷新预览版本不匹配，请重新预览')
                    document = ticket['refresh_document']
                    incoming = management._incoming(document)
                    key = ticket['connection_id']
                current = await discover(ticket['connection'])
                verify_refresh_snapshot(incoming, {key: current})
                async with management_lock:
                    published = await asyncio.to_thread(management.publish_contract, document, allow_removals=payload.get('allow_removals', False), expected_generation=generation, hold_new_toolsets=True)
                    management.tickets.pop(payload['ticket'], None)
                    return admission_response(published, incoming)
            if payload.get('action') == 'discover':
                if gateway.catalog.settings.data_environment is None:
                    raise ValueError('Configure the instance data environment before importing data tools')
                from .toolset_import import discover, prepare_mcp_connection
                connection = prepare_mcp_connection(payload, environment_id=gateway.catalog.settings.data_environment, timeout=15)
                tools = await discover(connection)
                async with management_lock:
                    ticket = management.remember(connection,tools)
                return JSONResponse({'ticket':ticket,'environment':runtime.environment_id,'tools':list(tools.values())})
            if payload.get('action') == 'preview_mcp_provider':
                from .mcp_provider_registration import preview_provider
                return JSONResponse(await preview_provider(payload, registry=service_registry, management=management,
                                                           environment_id=gateway.catalog.settings.data_environment, lock=management_lock))
            if payload.get('action') == 'refresh_mcp':
                from .mcp_refresh import refresh_contract, source_documents
                from .toolset_import import connection_identity, inspect_mcp, prepare_mcp_connection
                async with management_lock:
                    registered_source = source_documents(management.documents().values(), payload.get('connection_id'))
                if registered_source and registered_source[0].get('metadata', {}).get('provider_type') == 'mcp_service':
                    from .mcp_provider_registration import preview_provider
                    previous = registered_source[0]
                    request_payload = {**payload, 'provider_id': previous['metadata']['provider_id'],
                                       'provider_name': previous['provider']}
                    return JSONResponse(await preview_provider(request_payload, registry=service_registry,
                                                               management=management, environment_id=None, lock=management_lock))
                async with management_lock:
                    if gateway.catalog.settings.data_environment is None:
                        raise ValueError('Configure the instance data environment before importing data tools')
                    preview_generation=management.generation
                    connection_id=payload.get('connection_id')
                    previous=source_documents(management.documents().values(),connection_id) if connection_id else []
                    if previous:
                        connection=dict(previous[0]['connections'][connection_id])
                    else:
                        connection=prepare_mcp_connection(payload,environment_id=gateway.catalog.settings.data_environment,timeout=30)
                        connection_id=connection_id or connection_identity(connection['url'])
                discovered=await inspect_mcp(connection)
                async with management_lock:
                    if management.generation != preview_generation:
                        raise ValueError('Registration changed; preview again before publishing')
                    document,report=refresh_contract(discovered,connection_id=connection_id,connection=connection,
                        environment_id=gateway.catalog.settings.data_environment,previous=previous,
                        classification=payload.get('classification'),overrides=payload.get('overrides'))
                    current=management.documents()
                    for doc in document['registrations']:
                        if doc['registration_id'] in current and not any(old['registration_id']==doc['registration_id'] for old in previous):
                            raise ValueError('Classification registration identity belongs to another source')
                        if any(old['id']==doc['id'] and old['registration_id']!=doc['registration_id'] for old in current.values()):
                            raise ValueError('Classification toolset identity belongs to another registration')
                    ticket=management.remember(connection,discovered['tools'])
                    management.tickets[ticket].update(refresh_document=document,connection_id=connection_id,generation=preview_generation)
                    return JSONResponse({'status':'preview','ticket':ticket,'document':document,'preview':management.preview(document),'refresh':report})
            if payload.get('action') in {'aggregate_status', 'aggregate_check', 'aggregate_rebuild'}:
                body, status = await data_maintenance.aggregate(payload)
                return JSONResponse(body, status)
            if payload.get('action') == 'provider_data':
                return JSONResponse(await data_maintenance.provider_data(payload))
            async with management_lock:
                if payload.get('action') == 'catalog':
                    body = runtime.catalog()
                    contracts = await contract_service()
                    for group in body['toolsets']:
                        group['tool_selection'] = [{'name': name, **contracts.tool_selection(name)} for name in group['tools']]
                    body['tool_levels'] = contracts.tool_levels([name for group in body['toolsets'] for name in group['tools']])
                    return JSONResponse({**body,'generation':management.generation})
                if payload.get('action') == 'set_activation':
                    bind_runtime(await asyncio.to_thread(management.set_activation,enabled=payload['enabled'],toolset_id=payload.get('toolset_id'),tool_name=payload.get('tool_name'),provider_id=payload.get('provider_id')))
                    return JSONResponse({'status':'active',**runtime.catalog()})
                if payload.get('action') == 'export_contract':
                    return JSONResponse(management.export_contract(registration_id=payload.get('registration_id'),toolset_id=payload.get('toolset_id'),tool_name=payload.get('tool_name')))
                if payload.get('action') == 'history':
                    return JSONResponse({'revisions':management.history(payload['registration_id'])})
                if payload.get('action') == 'export_revision':
                    return JSONResponse(management.revision_document(payload['registration_id'],payload['revision']))
                if payload.get('action') == 'validate_contract':
                    from .registration_contract import validate_contract
                    document=validate_contract(payload['document'])
                    return JSONResponse({'status':'valid','document':document,'preview':management.preview(document)})
                raise ValueError('Unknown management action')
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({'error':str(exc)},400)
        except Exception:
            return JSONResponse({'error':'MCP discovery or registration failed; inspect diagnostics'},502)

    mcp.data_tool_registry = runtime.registry
    mcp.toolset_runtime = runtime
    mcp._tool_manager = RegisteredToolManager(mcp._tool_manager, runtime)
    mcp._tool_manager.progressive_snapshot = progressive_snapshot
    publish_contract(runtime, mcp._tool_manager.platform.list_tools(), mcp.instructions)
    from .mcp_service_proxy import MCPServiceProxy
    original_http_app=mcp.streamable_http_app
    def mounted_http_app(*args,**kwargs):
        def authorized(scope,service_id):
            grant=current_grant.get()
            return grant is None or service_id in grant.mcp_services
        proxy=MCPServiceProxy(original_http_app(*args,**kwargs),service_registry,authorized)
        from mcp.server.transport_security import TransportSecurityMiddleware
        from starlette.requests import HTTPConnection
        security=TransportSecurityMiddleware(TransportSecuritySettings(enable_dns_rebinding_protection=True,allowed_hosts=allowed_hosts))
        async def secured(scope,receive,send):
            if scope['type']=='http' and scope.get('path','').startswith('/mcp/services/'):
                rejected=await security.validate_request(HTTPConnection(scope),is_post=scope['method']=='POST')
                if rejected is not None:
                    return await rejected(scope,receive,send)
            await proxy(scope,receive,send)
        return secured
    mcp.streamable_http_app=mounted_http_app
    mcp.mcp_services=service_registry
    return mcp


class BearerMiddleware:
    def __init__(self, app, token, management_token=None, *, grants=None):
        self.app, self.token, self.management_token = app, token, management_token
        self.grants = parse_grants(grants) if grants is not None else load_grants(os.getenv('DATA_GATEWAY_ACCESS_FILE'))
        if token in self.grants or management_token in self.grants:
            raise ValueError('Scoped tokens must differ from instance and management tokens')

    async def __call__(self, scope, receive, send):
        grant = None
        if scope['type']=='http' and scope['path'].startswith('/admin/'):
            if not self.management_token:
                await JSONResponse({'error':'Management access is not configured'},403)(scope,receive,send);return
            supplied=dict(scope.get('headers',[])).get(b'authorization',b'')
            if not hmac.compare_digest(supplied,('Bearer '+self.management_token).encode()):
                await JSONResponse({'error':'unauthorized'},401)(scope,receive,send);return
        elif scope['type']=='http' and scope['path']!='/health' and (self.token or self.grants):
            supplied=dict(scope.get('headers',[])).get(b'authorization',b'')
            if not (self.token and hmac.compare_digest(supplied, ('Bearer '+self.token).encode())):
                for credential, candidate in self.grants.items():
                    if hmac.compare_digest(supplied, ('Bearer '+credential).encode()):
                        grant = candidate
                if grant is None:
                    await JSONResponse({'error':'unauthorized'},401)(scope,receive,send);return
        with access_scope(grant):
            await self.app(scope, receive, send)



async def _serve_external(gateway, args):
    """Connect the reviewed MCP before publishing tools, and close it when the process stops."""
    from .external_mcp import install_external_mcp
    async with install_external_mcp(gateway):
        mcp = create_server(gateway, args.host, args.port)
        if args.export_schema:
            tools = await mcp.list_tools()
            args.export_schema.parent.mkdir(parents=True, exist_ok=True)
            args.export_schema.write_text(json.dumps([t.model_dump(mode='json', exclude_none=True) for t in tools], ensure_ascii=False, indent=2) + '\n')
            return
        from .provider_background import start
        start(gateway,mcp)
        if args.transport == 'stdio':
            await mcp.run_stdio_async()
            return
        app = BearerMiddleware(mcp.streamable_http_app(), os.getenv('DATA_GATEWAY_TOKEN'), os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN'))
        await uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port)).serve()


def _start_aggregate_cache(gateway):
    """Share preprocessing jobs between startup and workbench management."""
    from .aggregate_management import controller
    import threading
    import time
    manager = controller(gateway)
    if manager.path is None:
        return
    def run():
        while True:
            manager.start()
            if gateway.data_sources.primary().driver.name != 'dameng':
                return
            time.sleep(60)
    threading.Thread(target=run, name='aggregate-cache-scheduler', daemon=True).start()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Semantic grid data MCP gateway')
    parser.add_argument('--config', type=Path, default=Path(os.getenv('DATA_GATEWAY_CONFIG', 'config/gateway.example.json')))
    parser.add_argument('--transport', choices=['stdio', 'streamable-http'], default='streamable-http')
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--export-schema', type=Path)
    args = parser.parse_args(argv)
    gateway = InstanceContext.from_file(args.config)
    if os.getenv('DATA_GATEWAY_AGGREGATE_AUTOSTART', '1') != '0':
        _start_aggregate_cache(gateway)
    if gateway.catalog.settings.external_mcp:
        if args.transport != 'stdio' and not args.export_schema and args.host not in {'127.0.0.1', 'localhost', '::1'} and not os.getenv('DATA_GATEWAY_TOKEN'):
            parser.error('Set DATA_GATEWAY_TOKEN before listening on an external interface')
        import anyio
        anyio.run(_serve_external, gateway, args)
        return
    mcp = create_server(gateway, args.host, args.port)
    if args.export_schema:
        tools = asyncio.run(mcp.list_tools())
        args.export_schema.parent.mkdir(parents=True, exist_ok=True)
        args.export_schema.write_text(json.dumps([t.model_dump(mode='json', exclude_none=True) for t in tools], ensure_ascii=False, indent=2) + '\n')
        return
    from .provider_background import start
    start(gateway,mcp)
    if args.transport == 'stdio':
        mcp.run(transport='stdio')
    else:
        token = os.getenv('DATA_GATEWAY_TOKEN')
        if args.host not in {'127.0.0.1', 'localhost', '::1'} and not token:
            parser.error('Set DATA_GATEWAY_TOKEN before listening on an external interface')
        app = mcp.streamable_http_app()
        uvicorn.run(BearerMiddleware(app, token, os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')), host=args.host, port=args.port)
