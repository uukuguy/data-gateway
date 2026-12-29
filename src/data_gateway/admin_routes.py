"""Admin HTTP routes for toolset lifecycle, MCP service registration, and health checks."""
import asyncio
import json
import time
from urllib.parse import urlsplit

from starlette.responses import JSONResponse

from .toolset_management import ActivationConflict


def _reject_cross_origin(request):
    origin = request.headers.get('origin')
    if origin and urlsplit(origin).netloc != request.headers.get('host'):
        return JSONResponse({'error': 'Cross-origin writes are disabled'}, 403)
    return None


def register_admin_routes(
    mcp,
    *,
    gateway,
    instance,
    management,
    service_registry,
    data_maintenance,
    management_lock,
    get_runtime,
    bind_runtime,
    contract_service,
):
    """Attach /admin/mcp-services, /health, and /admin/toolsets routes to FastMCP."""

    @mcp.custom_route('/admin/mcp-services', methods=['POST'])
    async def manage_mcp_services(request):
        rejected = _reject_cross_origin(request)
        if rejected is not None:
            return rejected
        try:
            payload = await request.json()
            if not isinstance(payload, dict):
                raise ValueError('Object payload required')
            outcome = await service_registry.manage(payload)
            if outcome.get('ok') is False:
                return JSONResponse({**outcome, **(await service_registry.manage({'action': 'list'}))}, 502)
            return JSONResponse({**outcome, **(await service_registry.manage({'action': 'list'}))})
        except (ValueError, KeyError, TypeError):
            return JSONResponse({'error': 'Invalid MCP service management request'}, 400)

    @mcp.custom_route('/admin/runtime', methods=['GET'])
    async def runtime_snapshot(request):
        from .runtime_monitor import snapshot
        if request.query_params:
            return JSONResponse({'error': 'Unexpected parameters'}, 400)
        state = await asyncio.to_thread(snapshot, mcp, gateway, instance)
        return JSONResponse(state, headers={'Cache-Control': 'no-store'})

    @mcp.custom_route('/health', methods=['GET'])
    async def health(request):
        return JSONResponse({'status': 'ok', 'service': 'data-gateway', 'source_checked': False})

    def management_catalog():
        runtime = get_runtime()
        body = runtime.catalog()
        if getattr(runtime, "read_admission", None):
            body["read_admission"] = runtime.read_admission
        return body

    def admission_response(new_runtime, documents):
        bind_runtime(new_runtime)
        catalog = management_catalog()
        enabled = {group['id']: group['enabled'] for group in catalog['toolsets']}
        held = sorted({doc['id'] for doc in documents if not enabled.get(doc['id'], False)})
        updated = sorted({doc['id'] for doc in documents if enabled.get(doc['id'], False)})
        return JSONResponse({'status': 'imported' if held else 'updated', 'held_toolsets': held,
                             'updated_toolsets': updated, 'generation': management.generation, **catalog})

    async def handle_upstream_inspection(payload):
        from .mcp_refresh import source_documents
        from .mcp_verification import inspect_tools, verify_tool
        key = payload.get('connection_id')
        sources = source_documents(management.documents().values(), key)
        if not sources:
            raise ValueError('未登记此MCP连接，请先刷新注册目录')
        connection = sources[0]['connections'][key]
        known = {name for doc in sources for name in doc['metadata']['mcp_refresh'].get('observed', {})}
        if payload['action'] == 'inspect_upstream_tools':
            return JSONResponse({'tools': await inspect_tools(connection, known)})
        if payload.get('name') not in known:
            raise ValueError('工具不在已发现目录中，请先刷新提供方')
        return JSONResponse(await verify_tool(
            connection,
            name=payload['name'],
            arguments=payload['arguments'],
            fingerprint=payload['fingerprint'],
        ))

    async def handle_verify_tool(payload):
        name, arguments = payload.get('name'), payload.get('arguments')
        if not isinstance(name, str) or not isinstance(arguments, dict):
            raise ValueError('name必须为工具名称，arguments必须为JSON对象')
        started = time.monotonic()
        from .controlled_read import is_composed
        runtime = get_runtime()
        if is_composed(getattr(runtime, "tools", {}).get(name)):
            if name not in runtime.published:
                raise ValueError("组合工具未发布，请先核对准入回执和启用状态。")
            outcome = await mcp._tool_manager.call_tool(name, arguments)
        else:
            outcome = await runtime.call(name, arguments, include_unpublished=True)
        elapsed = round(time.monotonic() - started, 3)
        return JSONResponse({'status': 'verified', 'response': outcome.model_dump(mode='json', exclude_none=True),
                             'state': {'elapsed_seconds': elapsed}})

    async def handle_import_mcp(payload):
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
            published = await asyncio.to_thread(
                management.publish_contract,
                document,
                allow_removals=payload.get('allow_removals', False),
                expected_generation=generation,
                hold_new_toolsets=True,
            )
            return admission_response(published, incoming)

    async def handle_import_contract(payload):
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
            published = await asyncio.to_thread(
                management.publish_contract,
                document,
                allow_removals=payload.get('allow_removals', False),
                expected_generation=generation,
                hold_new_toolsets=True,
            )
            return admission_response(published, incoming)

    async def handle_register(payload):
        async with management_lock:
            ticket = management.tickets.get(payload.get('ticket'))
            generation = payload.get('generation') or management.generation
        if ticket is not None:
            from .toolset_import import discover
            current = await discover(ticket['connection'])
            for name in payload.get('selections', {}):
                before, after = ticket['tools'].get(name), current.get(name)
                if before is None or after is None or any(
                    before.get(k) != after.get(k) for k in ('inputSchema', 'outputSchema', 'annotations')
                ):
                    raise ValueError('Upstream tool contract changed; discover again')
        async with management_lock:
            request_payload = {**payload, 'hold_new_toolsets': True, 'generation': generation}
            published = await asyncio.to_thread(management.publish, request_payload)
            return admission_response(published, [{'id': payload['toolset_id']}])

    async def handle_apply_mcp_refresh(payload):
        from .mcp_refresh import verify_refresh_snapshot
        from .toolset_import import discover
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
            published = await asyncio.to_thread(
                management.publish_contract,
                document,
                allow_removals=payload.get('allow_removals', False),
                expected_generation=generation,
                hold_new_toolsets=True,
            )
            management.tickets.pop(payload['ticket'], None)
            return admission_response(published, incoming)

    async def handle_discover(payload):
        if gateway.catalog.settings.data_environment is None:
            raise ValueError('Configure the instance data environment before importing data tools')
        from .toolset_import import discover, prepare_mcp_connection
        connection = prepare_mcp_connection(payload, environment_id=gateway.catalog.settings.data_environment, timeout=15)
        tools = await discover(connection)
        async with management_lock:
            ticket = management.remember(connection, tools)
        return JSONResponse({'ticket': ticket, 'environment': get_runtime().environment_id, 'tools': list(tools.values())})

    async def handle_preview_mcp_provider(payload):
        from .mcp_provider_registration import preview_provider
        return JSONResponse(await preview_provider(
            payload,
            registry=service_registry,
            management=management,
            environment_id=gateway.catalog.settings.data_environment,
            lock=management_lock,
        ))

    async def handle_refresh_mcp(payload):
        from .mcp_refresh import refresh_contract, source_documents
        from .toolset_import import connection_identity, inspect_mcp, prepare_mcp_connection
        async with management_lock:
            registered_source = source_documents(management.documents().values(), payload.get('connection_id'))
        if registered_source and registered_source[0].get('metadata', {}).get('provider_type') == 'mcp_service':
            from .mcp_provider_registration import preview_provider
            previous = registered_source[0]
            request_payload = {
                **payload,
                'provider_id': previous['metadata']['provider_id'],
                'provider_name': previous['provider'],
            }
            return JSONResponse(await preview_provider(
                request_payload, registry=service_registry, management=management,
                environment_id=None, lock=management_lock,
            ))
        async with management_lock:
            if gateway.catalog.settings.data_environment is None:
                raise ValueError('Configure the instance data environment before importing data tools')
            preview_generation = management.generation
            connection_id = payload.get('connection_id')
            previous = source_documents(management.documents().values(), connection_id) if connection_id else []
            if previous:
                connection = dict(previous[0]['connections'][connection_id])
            else:
                connection = prepare_mcp_connection(
                    payload, environment_id=gateway.catalog.settings.data_environment, timeout=30
                )
                connection_id = connection_id or connection_identity(connection['url'])
        discovered = await inspect_mcp(connection)
        async with management_lock:
            if management.generation != preview_generation:
                raise ValueError('Registration changed; preview again before publishing')
            document, report = refresh_contract(
                discovered,
                connection_id=connection_id,
                connection=connection,
                environment_id=gateway.catalog.settings.data_environment,
                previous=previous,
                classification=payload.get('classification'),
                overrides=payload.get('overrides'),
            )
            current = management.documents()
            for doc in document['registrations']:
                if doc['registration_id'] in current and not any(old['registration_id'] == doc['registration_id'] for old in previous):
                    raise ValueError('Classification registration identity belongs to another source')
                if any(old['id'] == doc['id'] and old['registration_id'] != doc['registration_id'] for old in current.values()):
                    raise ValueError('Classification toolset identity belongs to another registration')
            ticket = management.remember(connection, discovered['tools'])
            management.tickets[ticket].update(refresh_document=document, connection_id=connection_id, generation=preview_generation)
            return JSONResponse({
                'status': 'preview',
                'ticket': ticket,
                'document': document,
                'preview': management.preview(document),
                'refresh': report,
            })

    async def handle_aggregate(payload):
        body, status = await data_maintenance.aggregate(payload)
        return JSONResponse(body, status)

    async def handle_provider_data(payload):
        return JSONResponse(await data_maintenance.provider_data(payload))

    async def handle_locked_action(action, payload):
        async with management_lock:
            if action == 'catalog':
                body = management_catalog()
                contracts = await contract_service()
                for group in body['toolsets']:
                    group['tool_selection'] = [{'name': name, **contracts.tool_selection(name)} for name in group['tools']]
                body['tool_levels'] = contracts.tool_levels([name for group in body['toolsets'] for name in group['tools']])
                return JSONResponse({**body, 'generation': management.generation})
            if action == 'set_activation':
                if 'generation' in payload and not isinstance(payload['generation'], str):
                    raise ValueError('目录版本无效，请刷新后重新确认。')
                try:
                    updated = await asyncio.to_thread(
                        management.set_activation,
                        enabled=payload['enabled'],
                        toolset_id=payload.get('toolset_id'),
                        tool_name=payload.get('tool_name'),
                        provider_id=payload.get('provider_id'),
                        expected_generation=payload.get('generation'),
                    )
                except ActivationConflict as exc:
                    # A different process may have published while this page was open.
                    if management.runtime is not get_runtime():
                        bind_runtime(management.runtime)
                    return JSONResponse({'error': str(exc)}, 409)
                bind_runtime(updated)
                return JSONResponse({'status': 'active', 'generation': management.generation, **management_catalog()})
            if action == 'export_contract':
                return JSONResponse(management.export_contract(
                    registration_id=payload.get('registration_id'),
                    toolset_id=payload.get('toolset_id'),
                    tool_name=payload.get('tool_name'),
                ))
            if action == 'history':
                return JSONResponse({'revisions': management.history(payload['registration_id'])})
            if action == 'export_revision':
                return JSONResponse(management.revision_document(payload['registration_id'], payload['revision']))
            if action == 'validate_contract':
                from .registration_contract import validate_contract
                document = validate_contract(payload['document'])
                return JSONResponse({'status': 'valid', 'document': document, 'preview': management.preview(document)})
            if action in ('validate_slice_proposal', 'submit_slice_proposal', 'list_slice_proposals', 'review_slice_proposal'):
                from .instance_identity import instance_identity
                from .instance_profile import build_instance_profile
                from .slice_proposals import SliceProposalStore, validate_slice_view_proposal

                store = SliceProposalStore(management.state.parent / 'slice-view-proposals')
                if action == 'list_slice_proposals':
                    return JSONResponse({'proposals': store.list()})
                if action == 'review_slice_proposal':
                    record = store.review(
                        payload['proposal_id'],
                        payload['decision'],
                        payload.get('note'),
                    )
                    return JSONResponse({'status': record['review_status'], 'proposal': record})
                current_rt = get_runtime()
                profile = build_instance_profile(
                    gateway=gateway,
                    runtime=current_rt,
                    identity=instance_identity(),
                    verified_view_summary_fn=(
                        getattr(mcp._tool_manager, 'view_publication', None)
                        or getattr(mcp._tool_manager, 'verified_view_summary', None)
                    ),
                )
                if action == 'validate_slice_proposal':
                    validated = validate_slice_view_proposal(
                        payload['document'],
                        instance_id=instance,
                        catalog_revision=profile['catalog_revision'],
                        published_tools=current_rt.published,
                    )
                    validated.pop('document', None)
                    return JSONResponse(validated)
                record = store.submit(
                    payload['document'],
                    instance_id=instance,
                    catalog_revision=profile['catalog_revision'],
                    published_tools=current_rt.published,
                )
                return JSONResponse({'status': record['review_status'], 'proposal': record})
            raise ValueError('Unknown management action')

    dispatch = {
        'inspect_upstream_tools': handle_upstream_inspection,
        'verify_upstream_tool': handle_upstream_inspection,
        'verify_tool': handle_verify_tool,
        'import_mcp': handle_import_mcp,
        'import_contract': handle_import_contract,
        'register': handle_register,
        'apply_mcp_refresh': handle_apply_mcp_refresh,
        'discover': handle_discover,
        'preview_mcp_provider': handle_preview_mcp_provider,
        'refresh_mcp': handle_refresh_mcp,
        'aggregate_status': handle_aggregate,
        'aggregate_check': handle_aggregate,
        'aggregate_rebuild': handle_aggregate,
        'provider_data': handle_provider_data,
    }

    @mcp.custom_route('/admin/toolsets', methods=['POST'])
    async def manage_toolsets(request):
        rejected = _reject_cross_origin(request)
        if rejected is not None:
            return rejected
        try:
            payload = await request.json()
            action = payload.get('action')
            handler = dispatch.get(action)
            if handler is not None:
                return await handler(payload)
            return await handle_locked_action(action, payload)
        except (ValueError, KeyError, TypeError) as exc:
            return JSONResponse({'error': str(exc)}, 400)
        except Exception:
            return JSONResponse({'error': 'MCP discovery or registration failed; inspect diagnostics'}, 502)
