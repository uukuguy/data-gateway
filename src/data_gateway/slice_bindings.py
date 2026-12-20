"""Bind a projection to provider identity, source generation and metric scope."""
from .contracts import gap, result
from .derived_trial import metric_window
from .platform_execution import bind_source, invoke_registered
from .provider_access import visible_runtime
from .toolset_runtime import as_result, response_value


def _incomplete_sources(packet):
    data = packet.get("data") or {}
    if packet.get("status") == "partial" or data.get("truncated") or data.get("next_offset") is not None:
        return as_result(result("partial", {"stage": "source_unresolved", "discovery": data},
            gaps=packet.get("gaps") or [gap("source_candidates_incomplete", "来源候选尚未读完，暂不固定来源")],
            provenance=packet.get("provenance")))


def bind_readers(*, gateway, get_runtime, page_store, slice_source_revision, dynamic_read):
    async def read_metric_slice(arguments, start_time, end_time):
        if "query_object_series" not in visible_runtime(get_runtime()).published:
            raise ValueError("当前授权目录未发布对象时序查询")
        window = metric_window(start_time, end_time)
        return await invoke_registered(get_runtime, "query_object_series", {**arguments, **window})

    async def provincial_arguments(arguments, province_ref, source_id=None):
        from .derived_trial import bind_provincial_metric

        if not isinstance(province_ref, dict) or set(province_ref) != {"source_instance", "object_type", "object_id"}:
            raise ValueError("请选择目录返回的完整省级电网引用")
        if not all(isinstance(value, str) and value for value in province_ref.values()):
            raise ValueError("省级电网引用无效")
        if source_id is not None and (not isinstance(source_id, str) or not source_id):
            raise ValueError("请选择目录返回的来源")
        metric = arguments.get("metric_ref")
        if not isinstance(metric, dict) or not all(
                isinstance(metric.get(field), str) and metric[field]
                for field in ("measurement_id", "measurement_object_type", "mapping_id", "revision")):
            raise ValueError("请选择目录返回的指标口径")
        if "get_business_object" not in visible_runtime(get_runtime()).published:
            raise ValueError("当前连接未发布电网对象目录")
        detail = response_value(await invoke_registered(get_runtime, "get_business_object", {"object_ref": province_ref}))
        attributes = (detail.get("data") or {}).get("source_attributes") or {}
        metric_ref = bind_provincial_metric(arguments["metric_ref"], province_ref, attributes)
        return {"metric_ref": metric_ref, "source_id": source_id}

    async def read_provincial_slice(args, start_time, end_time, preferences):
        from .derived_trial import choose_preferred_slice_source

        if not preferences:
            return await read_metric_slice(args, start_time, end_time)
        if args.get("source_id") is not None:
            raise ValueError("此视图已有确认的来源策略，不能同时指定临时来源")
        if "discover_metric_sources" not in visible_runtime(get_runtime()).published:
            raise ValueError("当前连接未发布量测来源发现")
        window = metric_window(start_time, end_time)
        sources = await invoke_registered(get_runtime, "discover_metric_sources", {"metric_ref": args["metric_ref"], **window})
        packet = response_value(sources)
        if packet["status"] not in {"ok", "partial"}:
            return sources
        if incomplete := _incomplete_sources(packet):
            return incomplete
        available = (packet.get("data") or {}).get("sources", [])
        chosen = choose_preferred_slice_source(preferences, available)
        if chosen is None:
            return as_result(result("unavailable", {"sources": available, "source_preferences": preferences},
                gaps=[gap("slice_preferred_source_unavailable", "此省网和时段没有符合已确认策略的来源")]))
        return await read_metric_slice({**args, "source_id": chosen}, start_time, end_time)

    async def read_provincial_page(definition, view_id, args, parameters, start_time, end_time,
                                   minutes, previous):
        from .derived_trial import choose_preferred_slice_source, slice_time_page

        window, next_start = slice_time_page(start_time, end_time, minutes)
        revision = slice_source_revision("query_object_series")
        if previous and previous["revision"] != revision:
            return as_result(result("unavailable", {"code": "revalidation_required", "reason": "slice_revalidation_required"},
                gaps=[gap("slice_revalidation_required", "来源已变化，请重新开始查询")]))
        preferences = definition.get("source_preferences")
        if preferences and args["source_id"] is not None:
            raise ValueError("此视图已有确认的来源策略，不能同时指定临时来源")
        chosen = previous["pinned_source"] if previous else args["source_id"]
        if chosen is None:
            if "discover_metric_sources" not in visible_runtime(get_runtime()).published:
                raise ValueError("当前连接未发布量测来源发现")
            found = await invoke_registered(get_runtime, "discover_metric_sources", {"metric_ref": args["metric_ref"], **window})
            discovered = response_value(found)
            if discovered["status"] not in {"ok", "no_data"}:
                return found
            if incomplete := _incomplete_sources(discovered):
                return incomplete
            candidates = (discovered.get("data") or {}).get("sources", [])
            if preferences:
                chosen = choose_preferred_slice_source(preferences, candidates)
            elif len(candidates) == 1:
                chosen = candidates[0].get("source_id") or None
            if not candidates and next_start:
                ref = page_store.save({"slice_view_id": view_id, "revision": revision, "filters": None,
                    "start_time": next_start, "end_time": end_time, "parameters": parameters,
                    "page_size": None, "page_minutes": minutes, "pinned_source": None})
                return as_result(result("no_data", {"page_window": window, "stage": "empty_window",
                    "next_page": {"tool": "run_slice_view", "arguments": {"slice_view_id": view_id,
                                                                            "page_ref": ref}}}))
            no_selector = (not preferences and len(candidates) == 1
                           and discovered["data"].get("has_source_column") is False)
            if chosen is None and not no_selector:
                choices = [] if preferences else candidates
                actions = [{"tool": "run_slice_view", "arguments": {"slice_view_id": view_id,
                    "start_time": start_time, "end_time": end_time, "page_minutes": minutes,
                    "parameters": {**parameters, "source_id": item["source_id"]}}}
                    for item in choices if item.get("source_id") not in (None, "")]
                reason = ("slice_preferred_source_unavailable" if preferences else
                          "ambiguous_data_source" if candidates else "slice_page_source_unavailable")
                return as_result(result("unavailable", {"stage": "choose_metric_source", "window": window,
                    "sources": candidates, "next_actions": actions},
                    gaps=[gap(reason, "分页前须从当前窗口确定可固定的量测来源")]))
        response = await read_metric_slice({**args, "source_id": chosen}, **window)
        packet = response_value(response)
        if packet["status"] not in {"ok", "partial", "no_data"}:
            return response
        result_data = {**(packet.get("data") or {}), "page_window": window, "pinned_source": chosen}
        if next_start is not None:
            ref = page_store.save({"slice_view_id": view_id, "revision": revision, "filters": None,
                "start_time": next_start, "end_time": end_time, "parameters": parameters,
                "page_size": None, "page_minutes": minutes, "pinned_source": chosen})
            result_data["next_page"] = {"tool": "run_slice_view",
                "arguments": {"slice_view_id": view_id, "page_ref": ref}}
        return as_result({**packet, "data": result_data})

    async def semantic_query(table, parameters, binding=None, tool="query_source_records"):
        import anyio
        from .default_toolsets.facade import provider_context
        from .semantic_slice_source import evaluate, evaluate_national

        source = visible_runtime(get_runtime())
        if not isinstance(parameters, dict) or set(parameters) not in ({"substation_id"}, {"substation_name"}):
            raise ValueError("选择一个输入模式：substation_id 或 substation_name")
        value = next(iter(parameters.values()))
        if not isinstance(value, str) or not value.strip() or len(value) > 256:
            raise ValueError("站名和编码必须为 1 至 256 字符")
        if tool == "query_national_model_records":
            if not {"query_national_model_records", "search_national_directory"} <= source.published:
                raise ValueError("当前连接未开通国调变电站语义视图所需的目录与模型查询")
            return await evaluate_national(dynamic_read, table, parameters, binding, published=source.published)
        if "query_source_records" not in source.published:
            raise ValueError("当前连接未开通记录查询")
        target = source.tools["query_source_records"].definition.execution.target
        if target != "data_gateway.default_toolsets.table_access.implementation:query_source_records":
            raise ValueError("语义视图需要本实例的数据库记录工具")
        return await anyio.to_thread.run_sync(evaluate, provider_context(gateway), table, parameters, binding)

    return semantic_query, provincial_arguments, read_metric_slice, read_provincial_slice, read_provincial_page


def source_revision_reader(gateway, get_runtime):
    def slice_source_revision(tool, *, include_legacy=False):
        from .progressive_discovery import fingerprint

        registered = visible_runtime(get_runtime()).tools.get(tool)
        if registered is None:
            raise ValueError("View source tool is unavailable")
        binding_store = getattr(gateway.data_sources, "binding_store", None)
        binding = {}
        if binding_store is not None and tool in {"query_source_records", "query_object_series", "query_database_series"}:
            from grid_database.binding import BindingError

            try:
                binding = binding_store.capture()
            except BindingError as exc:
                raise ValueError("当前数据库绑定无法验证") from exc
            if not binding.get("available"):
                raise ValueError("当前数据库绑定不可用")
        if binding:
            bind_source("database", binding["generation"])
        connections = gateway.catalog.settings.tool_connections
        keys = {(registered.provider_metadata or {}).get("provider_id"),
                registered.definition.execution.target.partition("/")[0],
                registered.definition.toolset_id, registered.provider}
        identity = {"tool": tool, "schema": registered.definition.input_schema,
                    "contract": registered.contract, "provider": registered.provider_metadata,
                    "binding": binding.get("generation")}
        relevant = {key: value for key, value in connections.items() if key in keys}
        # Domain-separate scoped fingerprints from old configurations that just
        # happened to have no unrelated connections. Do not revive stale views.
        revision = fingerprint({**identity, "revision_format": "slice-source/2", "connections": relevant})
        if not include_legacy:
            return revision
        # Prior releases included every connection. Accept that exact digest only
        # when the current binding, contract and all original connections match.
        return revision, fingerprint({**identity, "connections": connections})

    return slice_source_revision
