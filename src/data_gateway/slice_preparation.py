"""Resolve business terms and preview source-bound slices."""
from .contracts import Result, gap, result
from .derived_trial import bind_slice_window, explore_dictionary_classifications, metric_window, preview_source_slice, profile_slice_values, summarize_slice
from .platform_execution import invoke_registered
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_preparation(mcp, *, annotations, get_runtime, platform_response, draft_store, slice_access_error):
    async def guard_record_slice(arguments):
        visible = visible_runtime(get_runtime())
        if "prepare_data_query" not in visible.published:
            return None
        conditions = arguments.get("filters") or {}
        if not isinstance(conditions, dict):
            raise ValueError("记录试读须使用字段筛选对象")
        filters = []
        for column, condition in conditions.items():
            operation = condition if isinstance(condition, dict) else {"op": "eq", "value": condition}
            if operation.get("op") not in {"eq", "ne", "gt", "gte", "lt", "lte", "range"}:
                return None
            filters.append({"field": f"t.{column}", **operation})
        request = {"table": arguments["table"], "columns": [f"t.{c}" for c in arguments["columns"]],
                   "filters": filters, "limit": arguments.get("limit", 20)}
        plan_result = response_value(await invoke_registered(get_runtime, "prepare_data_query", {"request": request}))
        plan = plan_result.get("data") or {}
        if plan_result["status"] not in {"ok", "partial"}:
            return as_result(plan_result)
        if plan.get("scan_risk") == "high":
            return as_result(result("unavailable", {"plan": plan, "next_actions": plan.get("next_actions", [])},
                gaps=[gap("slice_scan_risk", "当前条件可能扫描大表，请先指定可用的对象或时间索引条件")]))
        return None

    @mcp.tool(annotations=annotations)
    async def preview_derived_source(tool: str, arguments: dict, statistics: list[str] | None = None) -> Result:
        """构建数据切片视图的预览入口。先用目录和字段说明确定来源工具及参数，再读首屏和可选列统计。需要保存电站清单、量测等切片时，预览后将同一参数传给 save_slice_view。"""
        visible = visible_runtime(get_runtime())

        async def read(name, params):
            if name not in visible.published:
                raise ValueError("Preview source tool is unavailable")
            return await invoke_registered(get_runtime, name, params)

        try:
            columns = arguments.get("columns")
            if statistics and (len(statistics) > 20 or not isinstance(columns, list) or
                               any(column not in columns for column in statistics)):
                raise ValueError("Statistics must reference explicitly selected columns")
            if tool == "query_source_records" and arguments.get("table") and isinstance(columns, list) and columns:
                blocked = await guard_record_slice(arguments)
                if blocked is not None:
                    return blocked
            response = await preview_source_slice(read, tool, arguments)
            if not statistics or getattr(response, "isError", False):
                return response
            packet = response_value(response)
            data = (packet or {}).get("data") or {}
            rows = data.get("rows")
            if not isinstance(rows, list):
                return response
            return as_result({
                **packet,
                "data": {**data, "slice_statistics": {
                    "scope": "returned_rows",
                    "row_count": len(rows),
                    "columns": summarize_slice(rows, statistics),
                }},
            })
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_source_preview", str(exc))]))

    @mcp.tool(annotations=annotations, meta={"data-gateway/capability": {"semantics": {
        "companion_tools": ["preview_derived_source", "validate_slice_view"],
    }}})
    async def prepare_slice_view(query: str = "", table: str | None = None,
                                 columns: list[str] | None = None, filters: dict | None = None,
                                 time_column: str | None = None, start_time: str | None = None,
                                 end_time: str | None = None, dictionary: str | None = None,
                                 dictionary_value: str | None = None, dictionary_query: str | None = None,
                                 object_type: str | None = None, object_name: str | None = None,
                                 object_ref: dict[str, str] | None = None, metric_query: str | None = None,
                                 metric_ref: dict | None = None, offset: int = 0, source_id: str | None = None,
                                 source_selected: bool = False, explore_values: bool = False,
                                 numeric_columns: list[str] | None = None, provider_id: str | None = None,
                                 business_scope: str | None = None, sample_minutes: int = 1,
                                 model_domain: str | None = None,
                                 national_measurement: dict | None = None,
                                 national_record_filters: list[dict] | None = None,
                                 provincial: bool = False, draft_ref: str | None = None,
                                 source_preferences: list[str] | None = None,
                                 national_province_bindings: dict | None = None,
                                 sample_province: str | None = None) -> Result:
        """构建可复用切片视图的业务入口；一次性即席探索请直接使用 query_source_records。请提供非空 query、table 或 draft_ref；table 可直接选表，draft_ref 恢复草稿。时序先传对象类型、对象名称、指标词和时间窗，再按回执选择对象、指标口径及来源。基础清单用业务关键词找来源和字典。提供 dictionary 与 dictionary_value 时，按来源字典反查分类字段，给出筛选条件。选表后核对字段，选列后取得预览和保存视图的调用参数。explore_values 可在保存前查看字段样本分布；numeric_columns 指定需要分位统计的列。provider_id 可选 grid-default、epri-national-dispatch-bus 或 epri-service-bus。国调与内网总线各自使用本源业务地图、目录和持久取数任务。"""
        if draft_ref is not None:
            if current_grant.get() is not None:
                return slice_access_error()
            try:
                proposal = draft_store.load(draft_ref)["proposal"]
                return platform_response({**proposal, "resume": {
                    "tool": "prepare_slice_view", "arguments": {"draft_ref": draft_ref}}})
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_draft", str(exc))]))
        if (not query.strip() and not (table and table.strip())) or len(query) > 128:
            return as_result(result("error", gaps=[gap("invalid_slice_query", "请提供简短业务关键词或表名")]))
        visible = visible_runtime(get_runtime())

        async def source(name, params):
            if name not in visible.published:
                raise ValueError("当前授权目录未发布所需来源工具")
            return response_value(await invoke_registered(get_runtime, name, params))

        async def bounded_records(table_ref, fields, conditions=None):
            from mcp.server.fastmcp.exceptions import ToolError

            try:
                packet = await source("query_source_records", {
                    "table": table_ref, "columns": fields, "filters": conditions, "limit": 100,
                })
            except (ToolError, ValueError):
                return None
            data = (packet or {}).get("data") or {}
            rows = data.get("rows")
            if packet and packet["status"] == "ok" and isinstance(rows, list):
                if "next_offset" in data and data["next_offset"] is None:
                    return rows
            return None

        def action(**params):
            return {"tool": "prepare_slice_view", "arguments": {**({"query": query} if query else {}), **({"provincial": True} if provincial else {}), **params}}

        from .derived_trial import NATIONAL_PROVIDER

        national = "discover_national_bus" in visible.published
        database = "search_data_catalog" in visible.published

        try:
            if provider_id == "epri-service-bus" or (provider_id is None and not national and not database
                                                    and "discover_bus_models" in visible.published):
                packet = await source("discover_bus_models", {})
                if packet["status"] not in {"ok", "partial"}:
                    return as_result(packet)
                candidates = []
                actions = []
                searches = []
                for source_name, description in (packet.get("data") or {}).get("sources", {}).items():
                    if description.get("enabled") is False or (source_id and source_id != source_name):
                        continue
                    if "search_bus_directory" in visible.published:
                        searches.append({"tool": "search_bus_directory", "arguments": {
                            "source": source_name, "kind": "tables", "query": query}})
                    for name, spec in description.get("tables", {}).items():
                        if not table and query.casefold() not in (name + " " + str(spec.get("label", ""))).casefold():
                            continue
                        if table and name != table:
                            continue
                        candidates.append({"source": source_name, "table": name,
                            "columns": spec.get("columns", [])})
                        if table and columns:
                            actions.append({"tool": "prepare_dynamic_slice", "arguments": {
                                "kind": "records", "provider_id": "epri-service-bus", "bus_source": source_name,
                                "table": name, "columns": columns, "filters": filters}})
                        else:
                            actions.append(action(provider_id="epri-service-bus", source_id=source_name,
                                table=name, columns=spec.get("columns", [])[:20], filters=filters))
                return platform_response({"stage": "choose_bus_binding", "candidates": candidates,
                    "next_actions": actions or searches, "instruction": "选择匹配来源，并按分析目标填写已声明的列。"})
            if provider_id not in (None, "grid-default", "grid-database", NATIONAL_PROVIDER):
                raise ValueError("Choose a supported provider_id from the current gateway catalog")
            if provider_id == NATIONAL_PROVIDER or (provider_id is None and national and not database):
                from .slice_national import prepare_national_view
                return await prepare_national_view(
                    source, action, platform_response, visible=visible, query=query, table=table,
                    columns=columns, filters=filters, time_column=time_column, start_time=start_time,
                    end_time=end_time, dictionary=dictionary, dictionary_value=dictionary_value,
                    dictionary_query=dictionary_query, object_type=object_type, object_name=object_name,
                    metric_query=metric_query, explore_values=explore_values, numeric_columns=numeric_columns,
                    business_scope=business_scope, sample_minutes=sample_minutes, model_domain=model_domain,
                    national_measurement=national_measurement, national_record_filters=national_record_filters,
                    national_province_bindings=national_province_bindings, sample_province=sample_province)
            if provincial and metric_ref is not None:
                sample = metric_ref.get("object_ref")
                proposed = {"tool": "query_object_series", "arguments": {"metric_ref": metric_ref},
                    "provincial": True, "name": query, "sample_parameters": {"province_ref": sample}}
                if source_id is not None:
                    proposed["sample_parameters"]["source_id"] = source_id
                if source_preferences is not None:
                    proposed["source_preferences"] = source_preferences
                proposal = {"check_definition": {"tool": "validate_slice_view",
                    "arguments": {**proposed, "check_only": True}}}
                if not start_time or not end_time:
                    proposal.update(stage="choose_sample_window",
                        prompt="请选择一个用于试读的短时间段。正式取数时可以另选范围。",
                        next_action=action(metric_ref=metric_ref, source_id=source_id, source_preferences=source_preferences))
                else:
                    metric_window(start_time, end_time)
                    proposal.update(stage="definition_ready", required_parameters=[
                        {"name": "province_ref", "label": "省级电网", "lookup": {
                            "tool": "find_business_objects", "arguments": {"object_type": "grid"}}},
                        {"name": "start_time", "label": "开始时间"}, {"name": "end_time", "label": "结束时间"}],
                        next_action={"tool": "save_slice_view", "arguments": {
                            **proposed, "start_time": start_time, "end_time": end_time}})
                if current_grant.get() is None:
                    ref = draft_store.save({"proposal": proposal})
                    proposal["resume"] = {"tool": "prepare_slice_view", "arguments": {"draft_ref": ref}}
                return platform_response(proposal)
            if provincial and not any((object_name, object_ref, metric_ref)):
                return platform_response({"stage": "choose_sample_province",
                    "prompt": "选择一个省网作为试读样本。保存后可以用同一个视图查询其他省网。",
                    "lookup": {"tool": "find_business_objects", "arguments": {"object_type": "grid"}},
                    "continuation": action(object_type="grid", metric_query=metric_query or query),
                    "required_input": "object_ref"})
            if any(value is not None for value in
                   (object_type, object_name, object_ref, metric_query, metric_ref)):
                from .derived_trial import prepare_metric_slice

                packet = await prepare_metric_slice(
                    source, action, object_type=object_type, object_name=object_name,
                    object_ref=object_ref, metric_query=metric_query, metric_ref=metric_ref,
                    start_time=start_time, end_time=end_time, offset=offset, source_id=source_id,
                    source_selected=source_selected, name=query,
                )
                return as_result(packet)
            if table is None:
                if dictionary:
                    classified = await explore_dictionary_classifications(
                        dictionary, dictionary_value or query, bounded_records)
                    return platform_response({"stage": "choose_classified_source",
                        "candidates": classified or [],
                        "classification_status": ("binding_unavailable" if classified is None
                                                  else "matched" if classified else "no_verified_match"),
                        "next_actions": [action(table=item["table_ref"], filters=item["filters"])
                                         for item in classified or []]})
                packet = await source("search_data_catalog", {
                    "query": dictionary_query or query, "readable_only": True, "limit": 20 if dictionary_query else 8,
                })
                if packet["status"] not in {"ok", "partial"}:
                    return as_result(packet)
                candidates = (packet.get("data") or {}).get("tables", [])
                if dictionary_query is not None:
                    dictionaries = {item["table_ref"]: item for item in candidates
                                    if item["table_ref"].split(".")[-1].upper().startswith("SG_DIC_")}
                    tables = [item for item in candidates if item["table_ref"] not in dictionaries]
                    if "describe_data_table" in visible.published:
                        for item in tables[:4]:
                            description = await source("describe_data_table", {"table": item["table_ref"], "include_column_details": True})
                            for field in (description.get("data") or {}).get("columns", []):
                                for link in field.get("declared_links", []):
                                    ref = link["target_table"]
                                    if link["target_readable"] and ref.split(".")[-1].upper().startswith("SG_DIC_"):
                                        dictionaries.setdefault(ref, {"table_ref": ref,
                                            "linked_from": item["table_ref"] + "." + field["name"]})
                    return platform_response({"stage": "choose_dictionary",
                        "candidates": list(dictionaries.values()),
                        "next_actions": [action(dictionary=ref, dictionary_value=dictionary_value or query)
                                         for ref in dictionaries],
                        "search_truncated": (len(tables) > 4 or
                                             (packet.get("data") or {}).get("next_offset") is not None)})
                return platform_response({"stage": "choose_source", "candidates": candidates,
                    "next_actions": [action(table=item["table_ref"]) for item in candidates],
                    "classification_hint": "如需按对象类型筛选，用 dictionary_query 搜索字典名称，或从候选字段的 declared_links 查字典，"
                                           "再传 dictionary 和字典中的名称 dictionary_value 反查实际分类字段。"})

            if columns is None:
                description_tool = ("describe_data_table" if "describe_data_table" in visible.published
                                    else "describe_source_table")
                packet = await source(description_tool, {"table": table, **({"include_column_details": True} if description_tool == "describe_data_table" else {})})
                if packet["status"] not in {"ok", "partial"}:
                    return as_result(packet)
                return platform_response({"stage": "choose_columns", "source": packet["data"],
                    "continuation": action(table=table, filters=filters), "required_input": "columns",
                    "dynamic_analysis": {"tool": "prepare_dynamic_slice", "arguments": {
                        "kind": "records", "table": table, "filters": filters}, "required_input": "columns"},
                    "exploration": {"call": action(table=table, filters=filters, explore_values=True),
                                    "required_input": "columns"},
                    "instruction": "从来源字段说明选择 1 至 20 列。可选填对象筛选和时间范围。"})

            arguments = {"table": table, "columns": columns, "filters": filters, "limit": 5}
            sample = arguments
            parameters = {"tool": "query_source_records", "arguments": arguments, "name": query}
            if any(value is not None for value in (time_column, start_time, end_time)):
                sample = bind_slice_window(arguments, time_column, start_time, end_time)
                parameters.update(time_column=time_column, start_time=start_time, end_time=end_time)
            if explore_values:
                if any(column not in columns for column in numeric_columns or []):
                    raise ValueError("numeric_columns must be selected in columns")
                packet = response_value(await preview_derived_source(
                    "query_source_records", {**sample, "limit": 100}))
                if packet["status"] not in {"ok", "partial"}:
                    return as_result(packet)
                data = packet["data"]
                rows = data["rows"]
                return as_result({**packet, "data": {"stage": "explore_values", "table": data["table"],
                    "profile": {"scope": "returned_rows", "row_count": len(rows),
                                "next_offset": data.get("next_offset"),
                                "columns": profile_slice_values(rows, columns, numeric_columns or [])},
                    "next_action": action(table=table, columns=columns, filters=filters,
                        time_column=time_column, start_time=start_time, end_time=end_time)}})

            packet = response_value(await preview_derived_source("query_source_records", sample))
            if packet["status"] not in {"ok", "partial"}:
                data = packet.get("data") or {}
                tables = (data.get("plan") or {}).get("tables") or []
                keys = tables[0].get("primary_key") or [] if len(tables) == 1 else []
                if (keys and "query_source_records" in visible_runtime(get_runtime()).published
                        and any(item["reason"] == "slice_scan_risk" for item in packet["gaps"])):
                    read = {"tool": "query_source_records", "arguments": {
                        **sample, "order_by": keys, "limit": 1000, "offset": 0}}
                    return as_result({**packet, "status": "partial", "data": {**data,
                        "stage": "continue_source_read", "next_actions": [read],
                        "coverage": {"scope": "original_request", "complete": False},
                        "instruction": "执行返回的同源读取动作，按每页 next_page 原样续接，保持原数据范围。"
                                       "如任务明确限定切片视图，说明当前动作是同源直读。"}})
                return as_result(packet)
            return as_result({**packet, "data": {
                **packet["data"], "stage": "preview",
                "explore_action": action(table=table, columns=columns, filters=filters,
                    time_column=time_column, start_time=start_time, end_time=end_time, explore_values=True),
                "next_action": {"tool": "save_slice_view", "arguments": parameters},
            }})
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("slice_preparation_failed", str(exc))]))

    # The wizard has three independent entry points; publish them explicitly.
    prepare_schema = mcp._tool_manager.get_tool("prepare_slice_view").parameters
    prepare_schema["anyOf"] = [
        {"required": ["query"], "properties": {"query": {"type": "string", "minLength": 1, "pattern": "\\S"}}},
        {"required": ["table"], "properties": {"table": {"type": "string", "minLength": 1, "pattern": "\\S"}}},
        {"required": ["draft_ref"], "properties": {"draft_ref": {"type": "string", "minLength": 1}}},
    ]

    # National catalogs use source-defined object types; grid types come from the
    # currently registered object lookup contract.
    runtime = visible_runtime(get_runtime())
    lookup = runtime.tools.get("find_business_objects") if "find_business_objects" in runtime.published else None
    if lookup:
        object_schema = lookup.definition.input_schema.get("properties", {}).get("object_type", {})
        if object_schema.get("enum"):
            prepare_schema["allOf"] = [{
                "if": {"properties": {"provider_id": {"const": "epri-national-dispatch-bus"}}, "required": ["provider_id"]},
                "else": {"properties": {"object_type": {"anyOf": [object_schema, {"type": "null"}]}}},
            }]

    return guard_record_slice, preview_derived_source
