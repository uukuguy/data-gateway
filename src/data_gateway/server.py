"""MCP platform: load registered toolsets, expose contracts and dispatch calls."""
import argparse
import asyncio
import hmac
import json
import os
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
from starlette.responses import JSONResponse
import uvicorn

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
        for name in sorted(self.runtime.published):
            registered = self.runtime.tools[name]
            tool = registered.definition
            tools.append(SimpleNamespace(name=name, title=None, description=tool.description,
                         parameters=tool.input_schema, output_schema=tool.output_schema,
                         annotations=registered.annotations, icons=None,
                         meta={'data-gateway/toolset': tool.toolset_id}))
        return tools

    async def call_tool(self, name, arguments, **options):
        if self.platform.get_tool(name) is not None:
            return await self.platform.call_tool(name, arguments, **options)
        return await self.runtime.call(name, arguments)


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
    mcp = FastMCP('电网运行数据网关', host=host, port=port, json_response=True, stateless_http=True,
                  transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
                  instructions='一个网关实例绑定一个主提供方，并可以有零到多个扩展提供方。连接后先调用 discover_gateway。runtime 是网关级运行逻辑。providers 里 role 为主的是主提供方，role 为扩展的标记为扩展。各家的 preference、fallback 以及每个工具的 selection、purpose 是当前用法。参数以 describe_gateway_contract 为准。不要写死提供方或工具名称。工具已发布不表示数据在线或覆盖完整。比较契约是否变化时调用 check_gateway_contract，以它返回的 contract_updated_at 为准，不要用 queried_at。读取失败不是契约未变化。')
    from importlib.metadata import version
    from .instance_identity import data_source_label, instance_identity
    # data_environment names the data boundary. Capstone v1 still requires data_source.label.
    identity = {**instance_identity(), 'data_environment': runtime.environment_id,
                'data_source': data_source_label(gateway.catalog.settings)}
    mcp._mcp_server.version = version('data-gateway')
    original_capabilities = mcp._mcp_server.get_capabilities
    def capabilities_with_identity(notification_options, experimental_capabilities):
        return original_capabilities(notification_options,
            {**experimental_capabilities, 'data-gateway/identity': dict(identity)})
    mcp._mcp_server.get_capabilities = capabilities_with_identity

    contracts = None
    async def contract_service():
        nonlocal contracts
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
        """发现网关运行逻辑、当前已安装提供方及其工具策略。不读取业务数据。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response({**service.discover(), 'instance': dict(identity)})

    @mcp.tool(annotations=annotations)
    async def describe_gateway_contract(tool_name: str | None = None, concept: str | None = None,
                                        schema_ref: str | None = None, record_type: str | None = None,
                                        operation: str | None = None, provider_id: str | None = None,
                                        expected_revision: str | None = None) -> Result:
        """按工具名、操作语义或 schema 读取契约。操作语义与工具名无关；歧义、未知操作和过期版本会被拒绝。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response(service.describe(tool_name, concept, schema_ref, record_type, operation, provider_id, expected_revision))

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
        return platform_response({'instance_id': identity['instance_id'], 'contract_updated_at': stamp})

    @mcp.resource('gateway://guide', mime_type='application/json')
    async def gateway_guide_resource() -> str:
        return json.dumps((await contract_service()).describe(), ensure_ascii=False)

    @mcp.resource('gateway://contracts/{tool_name}', mime_type='application/json')
    async def gateway_tool_resource(tool_name: str) -> str:
        return json.dumps((await contract_service()).describe(tool_name=tool_name), ensure_ascii=False)

    @mcp.resource('gateway://schemas/{schema_ref}', mime_type='application/json')
    async def gateway_schema_resource(schema_ref: str) -> str:
        return json.dumps((await contract_service()).describe(schema_ref=schema_ref), ensure_ascii=False)

    @mcp.custom_route('/health', methods=['GET'])
    async def health(request):
        return JSONResponse({'status': 'ok', 'service': 'data-gateway', 'source_checked': False})

    management_lock = asyncio.Lock()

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
        return JSONResponse({'status': 'imported' if held else 'updated', 'held_toolsets': held,
                             'generation': management.generation, **catalog})

    @mcp.custom_route('/admin/toolsets', methods=['POST'])
    async def manage_toolsets(request):
        origin = request.headers.get('origin')
        if origin and urlsplit(origin).netloc != request.headers.get('host'):
            return JSONResponse({'error': 'Cross-origin writes are disabled'},403)
        try:
            payload = await request.json()
            async with management_lock:
                if payload.get('action') == 'catalog':
                    body = runtime.catalog()
                    contracts = await contract_service()
                    for group in body['toolsets']:
                        group['tool_selection'] = [{'name': name, **contracts.tool_selection(name)} for name in group['tools']]
                    body['tool_levels'] = contracts.tool_levels([name for group in body['toolsets'] for name in group['tools']])
                    return JSONResponse({**body,'generation':management.generation})
                if payload.get('action') == 'verify_tool':
                    import time
                    name, arguments = payload.get('name'), payload.get('arguments')
                    if not isinstance(name, str) or not isinstance(arguments, dict):
                        raise ValueError('name必须为工具名称，arguments必须为JSON对象')
                    started = time.monotonic()
                    result = await runtime.call(name, arguments, include_unpublished=True)
                    elapsed = round(time.monotonic() - started, 3)
                    return JSONResponse({'status': 'verified', 'response': result.model_dump(mode='json', exclude_none=True), 'state': {'elapsed_seconds': elapsed}})
                if payload.get('action') == 'set_activation':
                    bind_runtime(await asyncio.to_thread(management.set_activation,enabled=payload['enabled'],toolset_id=payload.get('toolset_id'),tool_name=payload.get('tool_name')))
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
                if payload.get('action') == 'import_contract':
                    from .registration_contract import validate_contract
                    from .toolset_import import discover
                    document=validate_contract(payload['document'])
                    incoming=management._incoming(document)
                    connections=dict(gateway.catalog.settings.tool_connections)
                    for current in management.documents().values():connections.update(current.get('connections',{}))
                    upstream={}
                    for contract in incoming:
                        connections.update(contract.get('connections',{}))
                        for tool in contract['tools']:
                            execution=tool['execution']
                            if execution['kind']!='mcp':continue
                            connection_id,_,name=execution['target'].partition('/')
                            if connection_id not in connections:raise ValueError('Missing instance connection: '+connection_id)
                            connection_key=(connection_id,json.dumps(connections[connection_id],sort_keys=True))
                            if connection_key not in upstream:upstream[connection_key]=await discover(connections[connection_id])
                            native=upstream[connection_key].get(name)
                            if native is None or native['inputSchema']!=tool['input_schema'] or native.get('outputSchema')!=tool['output_schema'] or native.get('annotations',{})!=tool['annotations']:
                                raise ValueError('Provider MCP tool does not match the imported contract: '+name)
                    published=await asyncio.to_thread(management.publish_contract,document,allow_removals=payload.get('allow_removals',False),expected_generation=payload.get('generation'),hold_new_toolsets=True)
                    return admission_response(published, incoming)
                if payload.get('action') == 'discover':
                    if gateway.catalog.settings.data_environment is None:
                        raise ValueError('Configure the instance data environment before importing data tools')
                    from .toolset_import import discover
                    connection = {'kind': 'mcp', 'url': payload['url'],
                        'environment_id': gateway.catalog.settings.data_environment,
                        'headers_env': payload.get('headers_env', {}), 'timeout_seconds': 15}
                    tools = await discover(connection)
                    ticket = management.remember(connection,tools)
                    return JSONResponse({'ticket':ticket,'environment':runtime.environment_id,'tools':list(tools.values())})
                if payload.get('action') == 'register':
                    ticket = management.tickets.get(payload.get('ticket'))
                    if ticket is not None:
                        from .toolset_import import discover
                        current = await discover(ticket['connection'])
                        for name in payload.get('selections', {}):
                            before, after = ticket['tools'].get(name), current.get(name)
                            if before is None or after is None or any(before.get(k) != after.get(k) for k in ('inputSchema','outputSchema','annotations')):
                                raise ValueError('Upstream tool contract changed; discover again')
                    request_payload=dict(payload);request_payload['hold_new_toolsets']=True
                    published = await asyncio.to_thread(management.publish,request_payload)
                    return admission_response(published, [{'id': payload['toolset_id']}])
                if payload.get('action') == 'import_mcp':
                    if gateway.catalog.settings.data_environment is None:
                        raise ValueError('Configure the instance data environment before importing data tools')
                    from .toolset_import import connection_identity, installation_contract
                    supplied=payload.get('connection_id') or connection_identity(payload['url'])
                    connection = {'kind': 'mcp', 'url': payload['url'],
                        'environment_id': gateway.catalog.settings.data_environment,
                        'headers_env': payload.get('headers_env') or {}, 'timeout_seconds': 30}
                    document = await installation_contract(connection, connection_id=supplied)
                    incoming = management._incoming(document)
                    published = await asyncio.to_thread(management.publish_contract, document, allow_removals=payload.get('allow_removals', False), expected_generation=payload.get('generation'), hold_new_toolsets=True)
                    return admission_response(published, incoming)
                raise ValueError('Unknown management action')
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({'error':str(exc)},400)
        except Exception:
            return JSONResponse({'error':'MCP discovery or registration failed; inspect diagnostics'},502)

    mcp.data_tool_registry = runtime.registry
    mcp.toolset_runtime = runtime
    mcp._tool_manager = RegisteredToolManager(mcp._tool_manager, runtime)
    publish_contract(runtime, mcp._tool_manager.platform.list_tools(), mcp.instructions)
    return mcp


class BearerMiddleware:
    def __init__(self, app, token, management_token=None):
        self.app, self.token, self.management_token = app, token, management_token

    async def __call__(self, scope, receive, send):
        if scope['type']=='http' and scope['path'].startswith('/admin/'):
            if not self.management_token:
                await JSONResponse({'error':'Management access is not configured'},403)(scope,receive,send);return
            supplied=dict(scope.get('headers',[])).get(b'authorization',b'')
            if not hmac.compare_digest(supplied,('Bearer '+self.management_token).encode()):
                await JSONResponse({'error':'unauthorized'},401)(scope,receive,send);return
        elif scope['type']=='http' and scope['path']!='/health' and self.token:
            supplied=dict(scope.get('headers',[])).get(b'authorization',b'')
            if not hmac.compare_digest(supplied,('Bearer '+self.token).encode()):
                await JSONResponse({'error':'unauthorized'},401)(scope,receive,send);return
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
        if args.transport == 'stdio':
            await mcp.run_stdio_async()
            return
        app = BearerMiddleware(mcp.streamable_http_app(), os.getenv('DATA_GATEWAY_TOKEN'), os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN'))
        await uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port)).serve()


def main(argv=None):
    parser = argparse.ArgumentParser(description='Semantic grid data MCP gateway')
    parser.add_argument('--config', type=Path, default=Path(os.getenv('DATA_GATEWAY_CONFIG', 'config/gateway.example.json')))
    parser.add_argument('--transport', choices=['stdio', 'streamable-http'], default='streamable-http')
    parser.add_argument('--host', default='0.0.0.0')
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--export-schema', type=Path)
    args = parser.parse_args(argv)
    gateway = InstanceContext.from_file(args.config)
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
    if args.transport == 'stdio':
        mcp.run(transport='stdio')
    else:
        token = os.getenv('DATA_GATEWAY_TOKEN')
        if args.host not in {'127.0.0.1', 'localhost', '::1'} and not token:
            parser.error('Set DATA_GATEWAY_TOKEN before listening on an external interface')
        app = mcp.streamable_http_app()
        uvicorn.run(BearerMiddleware(app, token, os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')), host=args.host, port=args.port)
