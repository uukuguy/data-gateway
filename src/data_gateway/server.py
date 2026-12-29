"""MCP platform: load registered toolsets, expose contracts and dispatch calls."""
import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from urllib.parse import urlsplit

from mcp.server.transport_security import TransportSecuritySettings
from mcp.types import ToolAnnotations
import uvicorn

from .contract_publication import ContractPublicationError, publish_contract, read_contract_updated_at
from .contracts import Result, gap, result
from .diagnostic_mcp import DiagnosticFastMCP as FastMCP
from .http_middleware import BearerMiddleware
from .instance_context import InstanceContext
from .mcp_session_pool import POOL, DispatchRejected, publication_valid
from .provider_access import current_grant, grant_still_valid, visible_runtime
from .registered_contracts import RegisteredContracts
from .toolset_runtime import as_result


class ToolNotAuthorized(ValueError):
    """Same denial for hidden and unknown tools, with a stable diagnostic code."""
    reason = 'tool_not_authorized'


def _not_dispatched(exc):
    from mcp.types import CallToolResult, TextContent
    packet = {'status': 'error', 'executed': False, 'error': exc.packet(),
              'gaps': [gap(exc.code, str(exc), executed=False)]}
    return CallToolResult(isError=True, structuredContent=packet,
                          content=[TextContent(type='text', text=json.dumps(packet))])


class RegisteredToolManager:
    def __init__(self, platform, runtime):
        self.platform, self.runtime = platform, runtime

    def dispatch_snapshot(self):
        return self.progressive_snapshot()

    def view_publication(self):
        publish = getattr(self.platform, "verified_view_summary", None)
        return publish() if publish else ({"total_verified": 0}, None, [])

    def platform_publications(self, view_terms):
        from copy import deepcopy
        tools = []
        for tool in self.platform.list_tools():
            if tool.name == "list_slice_views" and view_terms:
                meta = deepcopy(tool.meta)
                semantics = meta["data-gateway/capability"]["semantics"]
                semantics["search_aliases"] = list(dict.fromkeys([*semantics["search_aliases"], *view_terms]))
                tool = tool.model_copy(update={"meta": meta})
            tools.append(tool)
        return tools

    def list_tools(self):
        _, _, view_terms = self.view_publication()
        tools = self.platform_publications(view_terms)
        visible = visible_runtime(self.runtime)
        for name in sorted(visible.published):
            registered = visible.tools[name]
            tool = registered.definition
            from .capability_summary import DISCOVERY_ENTRY, DISCOVERY_ROLE, OPERATION_ROLE, SOURCE_DESCRIPTION, capability_for, discovery_entry
            metadata = {'data-gateway/toolset': tool.toolset_id, 'data-gateway/capability': capability_for(registered, runtime=visible)}
            role = metadata['data-gateway/capability']['semantics'].get('operation_role')
            if role:
                metadata[OPERATION_ROLE] = role
            companions = metadata['data-gateway/capability']['semantics'].get('companion_tools')
            if companions:
                metadata['data-gateway/companion-tools'] = companions
            if discovery_entry((registered.metadata or {}).get('discovery_entry'), registered.annotations):
                metadata[DISCOVERY_ENTRY] = True
                exploration = metadata['data-gateway/capability']['semantics'].get('exploration')
                if isinstance(exploration, dict) and exploration.get('role') == SOURCE_DESCRIPTION:
                    metadata[DISCOVERY_ROLE] = SOURCE_DESCRIPTION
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
        from .investigation import dispatch_expected, error_packet

        from .progressive_discovery import EXTENSION, ProtocolError
        if not grant_still_valid():
            return _not_dispatched(ProtocolError('authorization_view_changed', 'Refresh authorized publication'))
        expected = dispatch_expected.get()
        if expected is not None and self.investigation_tool(name) != expected:
            from mcp.types import CallToolResult, TextContent

            packet = error_packet("investigation_tool_changed")
            return CallToolResult(isError=True, structuredContent=packet,
                                  content=[TextContent(type="text", text=json.dumps(packet))])
        context = options.get('context')
        try:
            request_meta = getattr(getattr(context, 'request_context', None), 'meta', None)
        except (ValueError, LookupError):
            request_meta = None
        metadata = request_meta.model_dump() if hasattr(request_meta, 'model_dump') else (request_meta or {})
        if EXTENSION in metadata:
            try:
                self.dispatch_snapshot().validate_call(name, metadata[EXTENSION])
            except ProtocolError as exc:
                return _not_dispatched(exc)
        token = publication_valid.set(lambda: self.runtime is bound_runtime)
        try:
            return await self._dispatch(bound_runtime, name, arguments, options)
        finally:
            publication_valid.reset(token)

    async def _dispatch(self, bound_runtime, name, arguments, options):
        if self.platform.get_tool(name) is not None:
            from .platform_execution import dispatch
            return await dispatch(self.platform, bound_runtime, lambda: self.runtime, name, arguments, options)
        grant = current_grant.get()
        if grant is not None and (name not in bound_runtime.tools or not grant.allows(bound_runtime.tools[name])):
            raise ToolNotAuthorized("Tool not authorized")
        receipt = getattr(bound_runtime, "read_admission", {}).get("tools", {}).get(name)
        if receipt and receipt["status"] == "held":
            # Old callers get a stop signal without disclosing dependency details.
            return as_result(result("partial", {"complete": False, "executed": False},
                                    gaps=[gap(receipt["reason"], "组合工具未通过发布检查，请重新发现。")]))
        from .controlled_read import dispatch_composed, is_composed
        if name in bound_runtime.published and is_composed(bound_runtime.tools[name]):
            return await dispatch_composed(self, bound_runtime, name, arguments)
        from .bus_access_binding import dispatch_bus_access, is_bus_access_bound
        if name in bound_runtime.published and is_bus_access_bound(bound_runtime.tools[name]):
            return await dispatch_bus_access(self, bound_runtime, name, arguments)
        try:
            response = await bound_runtime.call(name, arguments)
            tool = bound_runtime.tools[name]
            if tool.definition.execution.kind == "mcp":
                from .mcp_adaptation import published_recovery
                current = bound_runtime if self.runtime is bound_runtime else None
                response = published_recovery(response, current, tool, arguments)
            if name in {"discover_data_inventory", "get_metric_availability", "list_object_metrics",
                        "find_business_objects", "epri-query__search_data_catalog", "epri-query__describe_data_table"}:
                from .measurement_routing import GUIDE, routes
                packet = getattr(response, "structuredContent", None)
                if (isinstance(packet, dict) and isinstance(packet.get("provenance"), dict)
                        and any(routes(visible_runtime(bound_runtime)))):
                    updated = as_result({**packet, "provenance": {**packet["provenance"], "measurement_routing": GUIDE}})
                    return response.model_copy(update={"structuredContent": updated.structuredContent, "content": updated.content})
            return response
        except DispatchRejected as exc:
            # A composite operation may have already executed other children.
            if bound_runtime.tools[name].definition.execution.kind != 'mcp':
                raise
            from .progressive_discovery import ProtocolError
            return _not_dispatched(ProtocolError(exc.reason, str(exc)))


def attach_startup_binding(gateway, state_dir):
    """One saved binding for a database gateway, before tools load. Other backends get no store."""
    settings = gateway.catalog.settings
    if settings.data_backend != 'database':
        return None
    store = gateway.data_sources.attach_binding_store(
        state_dir,
        _binding_repo_root(gateway.catalog.root),
        dameng_config_path=getattr(gateway.catalog, 'config_path', None),
    )
    # An existing active file is left as saved. A first start is dameng or sqlite, never synthetic.
    driver = settings.database.driver if settings.database is not None else None
    store.prepare(defaults={'name': 'dameng' if driver == 'dameng' else 'sqlite'})
    return store


def _binding_repo_root(catalog_root):
    # catalog.root is the gateway file's parent. Binding files live at <repo>/config/.
    catalog_root = Path(catalog_root)
    from grid_database.binding import SQLITE_CONFIG, SYNTHETIC_CONFIG
    for candidate in (catalog_root, catalog_root.parent):
        if any((candidate / marker).is_file() for marker in (SQLITE_CONFIG, SYNTHETIC_CONFIG)):
            return candidate
    return catalog_root


def create_server(gateway, host='127.0.0.1', port=8000):
    from .toolset_management import ToolsetManagement
    state_dir = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime'))
    attach_startup_binding(gateway, state_dir)
    management = ToolsetManagement(gateway, state_dir)
    runtime = management.runtime
    from .mcp_services import Registry
    service_registry = Registry(Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime')) / 'mcp-services')

    def service_list():
        grant = current_grant.get()
        return service_registry.list_public(None if grant is None else grant.mcp_services)

    def services_revision():
        import hashlib
        return hashlib.sha256(json.dumps(service_list(), sort_keys=True, separators=(',', ':')).encode()).hexdigest()

    allowed_hosts = ['127.0.0.1:*', 'localhost:*', '[::1]:*', f'{host}:*']
    # Docker Desktop clients reach the host through this name, retaining the
    # gateway's published port. Keep DNS rebinding checks for all other hosts.
    allowed_hosts.append(f'host.docker.internal:{port}')
    allowed_hosts.extend(filter(None, os.getenv('DATA_GATEWAY_ALLOWED_HOSTS', '').split(',')))
    public_url = os.getenv('DATA_GATEWAY_PUBLIC_URL')
    if public_url:
        address = urlsplit(public_url)
        if address.hostname:
            allowed_hosts.append(f'{address.hostname}:{address.port or (443 if address.scheme == "https" else 80)}')
    from .derived_trial import SLICE_VIEW_GUIDANCE
    slice_tools_enabled = os.getenv("DATA_GATEWAY_ENABLE_DERIVED_PREVIEW") == "1"
    slice_instructions = SLICE_VIEW_GUIDANCE if slice_tools_enabled else ""
    dictionary_path = os.getenv("DATA_GATEWAY_STANDARD_DICTIONARY")
    dictionary_instructions = (
        " 业务指标取数先查 search_gateway_metric_bindings。命中 resolution 时，使用其固定指标原码"
        "和 resolve_gateway_metric_query 生成参数，再调用授权取数工具；不得用目录物理量分类码替换原指标码。"
        if dictionary_path else ""
    )
    mcp = FastMCP(
        'sgai-grid-data-gateway',
        host=host,
        port=port,
        json_response=True,
        stateless_http=True,
        transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts),
        instructions='任务选中本服务后初始化；复用同版本授权目录与契约缓存。使用握手声明的轻量目录或discover_gateway获取网关公共规则与可见providers的self_description。业务能力、探索入口、流程、预算和引用语义以各provider及工具声明为准，不推断其他provider具有相同能力。按需用describe_gateway_contract读取精确契约，分段读取使用expected_revision。工具完整标识来自发现结果，统一在当前网关会话调用。契约更新使用check_gateway_contract；工具发布不证明源端连通或数据覆盖。' + slice_instructions + dictionary_instructions,
    )
    import sys
    from importlib.metadata import version
    from .instance_identity import data_source_label, installed_source_sha256, instance_identity, published_data_environment
    # data_environment names the data boundary. Capstone v1 still requires data_source.label.
    identity = instance_identity()
    from . import debug_source
    source_digest = installed_source_sha256()
    source_bundle = debug_source.load_bundle(Path(sys.prefix).resolve().parent, source_digest) if source_digest else None

    def source_authorized():
        grant = current_grant.get()
        return grant is not None and grant.debug_source_read

    @mcp.resource(debug_source.DECLARATION['contract_uri'], mime_type='application/json')
    async def debug_source_contract() -> str:
        if not source_authorized():
            return json.dumps(debug_source.error_response('access_denied'))
        return Path(debug_source.__file__).with_name('debug-source-contract.json').read_text(encoding='utf-8')

    @mcp.resource('gateway://debug-source/v1/{source_sha256}/{part}', mime_type='application/json')
    async def debug_source_resource(source_sha256: str, part: str) -> str:
        return json.dumps(debug_source.read_source(source_sha256, part, active_digest=source_digest,
                                                  bundle=source_bundle, authorized=source_authorized()))

    def current_identity():
        visible = visible_runtime(runtime)
        return {**identity, 'data_environment': published_data_environment(visible),
                'data_source': data_source_label(gateway.catalog.settings, visible)}

    from .mcp_identity import attach_server_title
    attach_server_title(mcp._mcp_server, '业务数据网关 · ' + identity['instance_name'])
    mcp._mcp_server.version = version('data-gateway')
    original_capabilities = mcp._mcp_server.get_capabilities

    def capabilities_with_identity(notification_options, experimental_capabilities):
        grant = current_grant.get()
        investigation = ({"data-gateway/investigation": {"version": INVESTIGATION_VERSION,
                           "contract_path": INVESTIGATION_BASE + "/contract"},
                          "data-gateway/investigation-logs": {"version": "gateway-investigation-logs/1",
                           "contract_path": INVESTIGATION_BASE + "/log-contract"}}
                         if grant and grant.investigation_subject else {})
        if investigation:
            from .investigation_evidence import CAPABILITY, DECLARATION
            investigation[CAPABILITY] = DECLARATION
        handshake_identity = current_identity()
        if source_digest is not None:
            handshake_identity['source_sha256'] = source_digest
            if source_authorized():
                investigation[debug_source.CAPABILITY] = debug_source.DECLARATION
        declaration = progressive_snapshot().declaration()
        if dictionary_path:
            import sqlite3
            from .dictionary_tools import snapshot_revision
            try:
                revision = snapshot_revision(Path(dictionary_path))
                if revision:
                    declaration["dictionary_revision"] = revision
            except sqlite3.Error:
                pass  # No revision is more accurate than a stale build identifier.
        return original_capabilities(
            notification_options,
            {**experimental_capabilities, **investigation, 'data-gateway/identity': handshake_identity,
             'data-gateway/progressive-discovery': declaration},
        )

    mcp._mcp_server.get_capabilities = capabilities_with_identity

    from collections import OrderedDict
    from copy import copy, deepcopy
    snapshots = OrderedDict()

    def contract_snapshot():
        """Cache immutable contracts per runtime generation and authorization projection."""
        from mcp.types import Tool
        from .progressive_discovery import Snapshot, fingerprint
        manager = mcp._tool_manager
        grant = current_grant.get()
        tools = manager.platform.list_tools()
        key = (id(runtime), frozenset(runtime.published), tuple((t.name, id(t)) for t in tools),
               grant.providers if grant else None, grant.mcp_services if grant else None)
        if key in snapshots:
            snapshots.move_to_end(key)
            return snapshots[key]
        platform_tools = [Tool(name=t.name, description=t.description, inputSchema=t.parameters,
                               outputSchema=t.output_schema, annotations=t.annotations, _meta=t.meta) for t in tools]
        access_view = fingerprint({'scope': 'instance' if grant is None else 'restricted',
                                  'providers': sorted(grant.providers) if grant else [],
                                  'mcp_services': sorted(grant.mcp_services) if grant else []})
        service = RegisteredContracts(visible_runtime(runtime), platform_tools)
        snapshot = Snapshot(service, current_identity(), access_view)
        snapshots[key] = snapshot
        if len(snapshots) > 32:
            snapshots.popitem(last=False)
        return snapshot

    def progressive_snapshot():
        snapshot = copy(contract_snapshot())
        summary, revision, terms = mcp._tool_manager.view_publication()
        snapshot.verified_view_summary = deepcopy(summary)
        snapshot.views_revision = revision
        snapshot.view_search_aliases = list(terms)
        return snapshot

    @mcp.resource('gateway://discovery/v1/{operation}/{request}', mime_type='application/json')
    async def progressive_resource(operation: str, request: str) -> str:
        from .progressive_discovery import decode_request, ProtocolError, canonical
        snapshot = progressive_snapshot() if operation == "catalog" else contract_snapshot()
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
            return RegisteredContracts(
                visible_runtime(runtime),
                [t for t in await mcp.list_tools() if t.name not in runtime.tools],
                contract_updated_at=read_contract_updated_at(),
            )
        if contracts is None:
            contracts = RegisteredContracts(
                runtime,
                [t for t in await mcp.list_tools() if t.name not in runtime.tools],
                contract_updated_at=read_contract_updated_at(),
            )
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

    if dictionary_path:
        from .dictionary_tools import register_dictionary_tools
        register_dictionary_tools(
            mcp, index=Path(dictionary_path).resolve(),
            annotations=annotations, platform_response=platform_response,
            get_visible_runtime=lambda: visible_runtime(runtime),
            dameng_provider=os.getenv("DATA_GATEWAY_DICTIONARY_DAMENG_PROVIDER"),
        )

    if series_path := os.getenv("DATA_GATEWAY_SERIES_CATALOG"):
        from .series_tools import register_series_tools
        register_series_tools(mcp, path=series_path, root=state_dir / "series-analysis",
                              instance=identity["instance_id"], gateway=gateway, runtime=lambda: runtime,
                              snapshot=contract_snapshot, annotations=annotations)

    if slice_tools_enabled:
        from .slice_tools import register_slice_tools
        register_slice_tools(
            mcp,
            gateway=gateway,
            state_dir=state_dir,
            annotations=annotations,
            get_runtime=lambda: runtime,
            platform_response=platform_response,
        )

    @mcp.tool(annotations=annotations)
    async def discover_gateway() -> Result:
        """发现已发布的提供方、工具集与工具及其组合策略，不读取业务数据。"""
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        return platform_response({**service.discover(), 'instance': current_identity(),
                                  'mcp_services': service_list(), 'mcp_services_revision': services_revision()})

    @mcp.tool(annotations=annotations)
    async def describe_gateway_contract(tool_name: str | None = None, concept: str | None = None,
                                        schema_ref: str | None = None, record_type: str | None = None,
                                        operation: str | None = None, provider_id: str | None = None,
                                        expected_revision: str | None = None,
                                        section: Literal['complete', 'usage', 'input_schema', 'output_schema'] = 'complete') -> Result:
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
    async def discover_data_capabilities(object_name: str | None = None, business_goals: list[str] | None = None,
                                         start_time: str | None = None, end_time: str | None = None,
                                         sample_minutes: int = 1, object_type: str = "电网") -> Result:
        """指定对象、指标原文列表及带时区的起止时间，自动核对授权历史量测并给出同源取数步骤。无参列出已发布能力。"""
        from .measurement_routing import GUIDE, routes, select
        visible = visible_runtime(runtime)
        if any(x is not None for x in (object_name, business_goals, start_time, end_time)):
            if not (object_name and business_goals and start_time and end_time and 1 <= sample_minutes <= 60):
                return as_result(result("partial", gaps=[gap("missing_window_inputs", GUIDE)]))
            return as_result(await select(lambda: runtime, visible, dict(
                object_name=object_name, business_goals=business_goals, start_time=start_time,
                end_time=end_time, sample_minutes=sample_minutes, object_type=object_type)))
        service = await published_contracts()
        if not isinstance(service, RegisteredContracts):
            return service
        data = service.discover()
        if any(routes(visible)):
            data = {"measurement_routing": GUIDE, **data}
        return platform_response(data)

    @mcp.tool(annotations=annotations)
    async def check_gateway_contract() -> Result:
        """读取本实例已发布契约的更新时间。不访问业务数据，不生成完整 Schema，不返回工具目录。读取失败不是契约未变化。"""
        try:
            stamp = read_contract_updated_at()
        except ContractPublicationError as exc:
            return publication_error(exc)
        return platform_response({'instance_id': identity['instance_id'], 'contract_updated_at': stamp,
                                  'mcp_services_revision': services_revision()})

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
        return json.dumps({'services': service_list(), 'revision': services_revision(),
                           'access': 'Optional native service sessions for resources and prompts. Published provider tools are discovered and called through the main gateway.'},
                          ensure_ascii=False)

    @mcp.resource('gateway://directory-facts/v1', mime_type='application/json')
    async def gateway_directory_facts_resource() -> str:
        providers = investigation_providers()
        if 'epri-national-dispatch-bus' in providers:
            try:
                from .instance_profile import national_directory
                visible = visible_runtime(runtime)
                include_metrics = any(
                    (tool := visible.tools.get(name)) is not None
                    and tool.provider_metadata.get('provider_id') == 'epri-national-dispatch-bus'
                    and (tool.definition.tool_id == 'search_national_directory' or name == 'search_national_directory')
                    for name in visible.published
                )
                facts = national_directory(gateway, include_metrics=include_metrics)
                return json.dumps(facts, ensure_ascii=False)
            except Exception:
                pass
        elif 'grid-default' in providers:
            try:
                from .instance_profile import database_directory
                facts = database_directory(gateway, visible_runtime(runtime))
                return json.dumps(facts, ensure_ascii=False)
            except Exception:
                pass
        return json.dumps({'schema': 'gateway-directory-facts/1', 'object_types': []}, ensure_ascii=False)

    @mcp.resource('gateway://source-access/v1', mime_type='application/json')
    async def gateway_source_access_resource() -> str:
        empty = {"schema": "gateway-source-access/1", "protected_tools": []}
        providers = investigation_providers()
        provider = 'epri-national-dispatch-bus'
        if provider in providers:
            settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
            cfg = (getattr(settings, 'tool_connections', {}) or {}).get(provider, {})
            if not cfg.get('url') or cfg.get('private_replay_path') or cfg.get('metadata_only'):
                return json.dumps(empty)
            from epri_national_dispatch_bus.access_guard import PROTECTED, policy
            visible = visible_runtime(runtime)
            protected = sorted(
                name
                for name in visible.published
                if (tool := visible.tools.get(name)) is not None
                and tool.provider_metadata.get('provider_id') == provider
                and (tool.definition.tool_id in PROTECTED or name in PROTECTED)
            )
            return json.dumps({**policy(visible.published), 'protected_tools': protected})
        if 'grid-default' in providers:
            settings = getattr(getattr(gateway, 'catalog', None), 'settings', None)
            db_cfg = getattr(settings, 'database', None)
            if getattr(db_cfg, 'driver', None) != 'dameng':
                return json.dumps(empty)
            from grid_database.access_guard import PROTECTED, policy
            visible = visible_runtime(runtime)
            protected = sorted(
                name
                for name in visible.published
                if (tool := visible.tools.get(name)) is not None
                and tool.provider_metadata.get('provider_id') == 'grid-default'
                and (tool.definition.tool_id in PROTECTED or name in PROTECTED)
            )
            return json.dumps({**policy(visible.published), 'protected_tools': protected})
        return json.dumps(empty)

    @mcp.resource('gateway://instance-profile/v1', mime_type='application/json')
    async def gateway_instance_profile_resource() -> str:
        from .instance_profile import build_instance_profile
        vvs_fn = (
            getattr(mcp._tool_manager, 'view_publication', None)
            or getattr(mcp._tool_manager, 'verified_view_summary', None)
        )
        return json.dumps(
            build_instance_profile(
                gateway=gateway,
                runtime=runtime,
                identity=identity,
                verified_view_summary_fn=vvs_fn,
            ),
            ensure_ascii=False,
        )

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
        snapshots.clear()

    from .admin_routes import register_admin_routes
    register_admin_routes(
        mcp,
        gateway=gateway,
        instance=identity["instance_id"],
        management=management,
        service_registry=service_registry,
        data_maintenance=data_maintenance,
        management_lock=management_lock,
        get_runtime=lambda: runtime,
        bind_runtime=bind_runtime,
        contract_service=contract_service,
    )

    mcp.data_tool_registry = runtime.registry
    mcp.toolset_runtime = runtime
    mcp._tool_manager = RegisteredToolManager(mcp._tool_manager, runtime)
    mcp._tool_manager.progressive_snapshot = progressive_snapshot
    mcp._tool_manager.dispatch_snapshot = contract_snapshot
    management.before_activate = lambda candidate: publish_contract(
        candidate, mcp._tool_manager.platform.list_tools(), mcp.instructions)
    publish_contract(runtime, mcp._tool_manager.platform.list_tools(), mcp.instructions)
    from .mcp_service_proxy import MCPServiceProxy
    from .investigation import BASE as INVESTIGATION_BASE, BindingStore, VERSION as INVESTIGATION_VERSION
    investigation_store = BindingStore(state_dir / "investigations" / "bindings.sqlite",
                                       identity["instance_id"], gateway_version=mcp._mcp_server.version)

    def investigation_tool(name):
        visible = visible_runtime(runtime)
        if name not in visible.published:
            return None
        tool = visible.tools[name]
        annotations = tool.annotations
        if (not annotations or annotations.readOnlyHint is not True or
                annotations.destructiveHint is not False or annotations.openWorldHint is not False):
            return None
        provider = (tool.provider_metadata or {}).get("provider_id")
        if not provider:
            return None
        entry = next((entry for entry in contract_snapshot().entries.values() if entry["name"] == name), None)
        return (provider, entry["tool_contract_revision"]) if entry else None

    def investigation_providers():
        visible = visible_runtime(runtime)
        return frozenset(provider for name in visible.published
            if (provider := (visible.tools[name].provider_metadata or {}).get("provider_id")))

    mcp.investigation_store = investigation_store
    mcp.investigation_tool = investigation_tool
    mcp._tool_manager.investigation_tool = investigation_tool
    original_http_app = mcp.streamable_http_app

    def mounted_http_app(*args, **kwargs):
        def authorized(scope, service_id):
            grant = current_grant.get()
            return grant is None or service_id in grant.mcp_services

        proxy = MCPServiceProxy(original_http_app(*args, **kwargs), service_registry, authorized)
        from mcp.server.transport_security import TransportSecurityMiddleware
        from starlette.requests import HTTPConnection
        security = TransportSecurityMiddleware(TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=allowed_hosts))

        async def secured(scope, receive, send):
            if scope['type'] == 'http' and scope.get('path', '').startswith(INVESTIGATION_BASE + '/'):
                from starlette.requests import Request
                from .investigation import control_request
                rejected = await security.validate_request(HTTPConnection(scope), is_post=scope['method'] == 'POST')
                response = rejected or await control_request(Request(scope, receive), investigation_store,
                                                             mcp.diagnostics.path, investigation_providers)
                return await response(scope, receive, send)
            if scope['type'] == 'http' and scope.get('path', '').startswith('/mcp/services/'):
                rejected = await security.validate_request(HTTPConnection(scope), is_post=scope['method'] == 'POST')
                if rejected is not None:
                    return await rejected(scope, receive, send)
            await proxy(scope, receive, send)

        return secured

    mcp.streamable_http_app = mounted_http_app
    mcp.mcp_services = service_registry
    return mcp


async def _serve_external(gateway, args):
    """Connect the reviewed MCP before publishing tools, and close it when the process stops."""
    from .external_mcp import install_external_mcp
    try:
        async with install_external_mcp(gateway):
            mcp = create_server(gateway, args.host, args.port)
            if args.export_schema:
                tools = await mcp.list_tools()
                args.export_schema.parent.mkdir(parents=True, exist_ok=True)
                args.export_schema.write_text(json.dumps([t.model_dump(mode='json', exclude_none=True) for t in tools], ensure_ascii=False, indent=2) + '\n')
                return
            from .provider_background import start
            start(gateway, mcp)
            if args.transport == 'stdio':
                await mcp.run_stdio_async()
                return
            app = BearerMiddleware(mcp.streamable_http_app(), os.getenv('DATA_GATEWAY_TOKEN'), os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN'))
            await uvicorn.Server(uvicorn.Config(app, host=args.host, port=args.port)).serve()
    finally:
        await POOL.aclose()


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
    start(gateway, mcp)
    try:
        if args.transport == 'stdio':
            mcp.run(transport='stdio')
        else:
            token = os.getenv('DATA_GATEWAY_TOKEN')
            if args.host not in {'127.0.0.1', 'localhost', '::1'} and not token:
                parser.error('Set DATA_GATEWAY_TOKEN before listening on an external interface')
            app = mcp.streamable_http_app()
            uvicorn.run(BearerMiddleware(app, token, os.getenv('DATA_GATEWAY_MANAGEMENT_TOKEN')), host=args.host, port=args.port)
    finally:
        if POOL._lanes:
            asyncio.run(POOL.aclose())
