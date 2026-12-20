"""Execute a saved slice or continue an authorized partition read."""
from .contracts import Result, gap, result
from . import semantic_slice_contract as semantic
from .derived_trial import bind_slice_parameters, bind_slice_window, metric_window, national_measurement_arguments, national_record_arguments
from .platform_execution import invoke_registered
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_reader(mcp, *, annotations, get_runtime, platform_response, slice_views, invalid_views,
                    page_store, slice_source_revision, semantic_query, provincial_arguments,
                    read_provincial_page, read_provincial_slice, read_metric_slice,
                    guard_record_slice, preview_derived_source):
    async def record_partition_plan(view_id, revision, args, page_size, scan_plan):
        if "execute_data_query" not in visible_runtime(get_runtime()).published:
            return None
        filters = args.get("filters") or {}
        # The grouped query and the record reader must cover the same scope.
        if args.get("query"):
            return None
        query_filters = []
        for column, condition in filters.items():
            operation = condition if isinstance(condition, dict) else {"op": "eq", "value": condition}
            if operation.get("op") not in {"eq", "ne", "gt", "gte", "lt", "lte", "range"}:
                return None
            query_filters.append({"field": f"t.{column}", **operation})
        async def query(**request):
            request = {"table": args["table"], "filters": query_filters, **request}
            packet = response_value(await invoke_registered(get_runtime, "execute_data_query", {"request": request}))
            data = packet.get("data") or {}
            if packet["status"] == "ok" and data.get("whole_result_returned"):
                return data.get("rows") or []
            return []

        async def build(column, slices, strategy):
            partitions = []
            for selector, condition, row_count in slices:
                partition_filter = {column: condition}
                # Interactive page size applies to the initiating request. A bounded
                # export partition uses the source-record batch size it can sustain.
                read_size = 1000 if row_count >= 1000 else page_size
                if await guard_record_slice({**args, "limit": read_size,
                        "filters": {**filters, **partition_filter}}) is not None:
                    return None
                ref = page_store.save({"slice_view_id": view_id, "revision": revision,
                    "filters": None, "start_time": None, "end_time": None, "parameters": None,
                    "page_size": read_size, "offset": 0, "page_minutes": None,
                    "partition_filter": partition_filter, "partition_preflighted": True})
                partitions.append({**selector, "row_count": row_count,
                    "action": {"tool": "run_slice_view",
                               "arguments": {"slice_view_id": view_id, "page_ref": ref}}})
            return {"field": column, "strategy": strategy, "coverage": "complete",
                    "partitions": partitions}

        for column in args["columns"][:8]:
            if column in filters:
                continue
            field = f"t.{column}"
            rows = await query(columns=[field], group_by=[field],
                               aggregates=[{"op": "count", "field": "*", "as": "row_count"}],
                               limit=32)
            if len(rows) >= 2:
                partition_plan = await build(column, [
                    ({"value": row[field]}, row[field], row["row_count"]) for row in rows
                ], "values")
                if partition_plan is not None:
                    return partition_plan

        tables = scan_plan.get("tables") or []
        keys = tables[0].get("primary_key") or [] if len(tables) == 1 else []
        if len(keys) != 1:
            return None
        column = keys[0]
        key_filter = filters.get(column)
        if column in filters and (not isinstance(key_filter, dict) or key_filter.get("op") != "gte"):
            return None
        field = f"t.{column}"
        bounds = await query(aggregates=[
            {"op": "min", "field": field, "as": "low"},
            {"op": "max", "field": field, "as": "high"},
            {"op": "count", "field": "*", "as": "total"},
            {"op": "count", "field": field, "as": "key_count"},
        ], limit=1)
        if not bounds or bounds[0]["total"] != bounds[0]["key_count"]:
            return None
        low, high = bounds[0]["low"], bounds[0]["high"]
        text_keys = isinstance(low, str) and isinstance(high, str)
        if text_keys:
            if (len(low) != len(high) or len(low) > 24 or not low.isascii() or not high.isascii()
                    or not low.isdecimal() or not high.isdecimal()):
                return None
            key_width = len(low)
            encode_key = lambda number: str(number).zfill(key_width)
            low, high = int(low), int(high)
            if len(encode_key(high + 1)) != key_width:
                return None
        else:
            if type(low) is not int or type(high) is not int or high >= 2**63 - 1:
                return None
            encode_key = int
        if high <= low:
            return None
        width = max(1, (high - low + 16) // 16)
        count = [{"op": "count", "field": "*", "as": "row_count"}]
        remaining_filters = [item for item in query_filters if item["field"] != field]
        slices = []
        for start in range(low, high + 1, width):
            end = min(start + width, high + 1)
            interval = [encode_key(start), encode_key(end)]
            condition = {"op": "range", "value": interval}
            range_filter = {"field": field, **condition}
            rows = await query(filters=[*remaining_filters, range_filter], aggregates=count, limit=1)
            if not rows:
                return None
            row_count = rows[0]["row_count"]
            if column in filters:
                scoped = await query(filters=[*query_filters, range_filter], aggregates=count, limit=1)
                if not scoped or scoped[0]["row_count"] != row_count:
                    return None
            if row_count:
                slices.append(({"range": interval}, condition, row_count))
        if sum(item[2] for item in slices) != bounds[0]["total"]:
            return None
        return await build(column, slices, "key_ranges")

    @mcp.tool(annotations=annotations)
    async def run_slice_view(slice_view_id: str | None = None, filters: dict | list | None = None,
                             start_time: str | None = None, end_time: str | None = None,
                             parameters: dict | None = None,
                             page_size: int | None = None, page_ref: str | None = None,
                             page_minutes: int | None = None, view_id: str | None = None,
                             substation_id: str | None = None, substation_name: str | None = None) -> Result:
        """调用、重读已保存的数据切片视图。使用 save_slice_view 返回的 slice_view_id，验证视图用 parameters 填入详情声明的筛选参数。时间规则由 describe_slice_view 的 window_contract 和 call_schema 按视图声明。原 page_ref 续页仅提交原动作参数。查询区间左闭右开。返回首屏和分页信息，国调量测返回原生任务准备参数。"""
        if current_grant.get() is not None:
            return as_result(result("error", gaps=[gap("view_storage_unavailable", "此实例仅允许本机管理视图")]))
        if bool(slice_view_id) == bool(view_id):
            return as_result(result("error", gaps=[gap("invalid_slice_view", "请提供一个视图引用")]))
        slice_view_id = slice_view_id or view_id
        station_inputs = {key: value for key, value in (("substation_id", substation_id),
                          ("substation_name", substation_name)) if value is not None}
        if station_inputs:
            if parameters is not None or len(station_inputs) != 1:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", "选择一个站名或站编码输入模式")]))
            parameters = station_inputs
        offset = 0
        revision = None
        page = {}
        try:
            if page_ref is not None:
                if any(value is not None for value in (filters, start_time, end_time, parameters, page_size, page_minutes)):
                    raise ValueError("续页引用已包含筛选和页大小")
                page = page_store.load(page_ref)
                if page["slice_view_id"] != slice_view_id:
                    raise ValueError("续页引用属于另一个视图")
                filters, start_time, end_time, parameters, page_size = (
                    page[key] for key in ("filters", "start_time", "end_time", "parameters", "page_size"))
                offset, revision = page.get("offset", 0), page["revision"]
                page_minutes = page.get("page_minutes")
            limit = 1000 if page.get("partition_preflighted") is True else 100
            if page_size is not None and not 1 <= page_size <= limit:
                raise ValueError("交互页大小须为 1 至 100，请按返回动作读取批量切片")
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_page", str(exc))]))
        try:
            definition = slice_views.load(slice_view_id)
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_view", str(exc))]))
        if station_inputs and definition.get("schema") != semantic.SCHEMA:
            return as_result(result("error", gaps=[gap("invalid_slice_parameters", "此视图未注册站名或站编码输入模式")]))
        if definition.get("schema") == semantic.SCHEMA:
            try:
                if any(v is not None for v in (filters, start_time, end_time, page_size, page_ref, page_minutes)):
                    raise ValueError("注册的语义切片只接受 parameters")
                if definition["source_revision"] not in slice_source_revision(definition["tool"], include_legacy=True):
                    return as_result(result("unavailable", {"code": "revalidation_required", "changed_fields": ["source_revision"]},
                        gaps=[gap("revalidation_required", "来源绑定已变化")]))
                _, data = await semantic_query(definition["arguments"]["table"], parameters, definition["provenance_binding"], tool=definition["tool"])
                if definition["source_revision"] not in slice_source_revision(definition["tool"], include_legacy=True):
                    return as_result(result("unavailable", gaps=[gap("source_binding_changed", "试读期间来源已切换")]))
                if data["status"] == "revalidation_required":
                    slice_views.invalidate(slice_view_id, definition, invalid_views)
                    return as_result(result("unavailable", {**data, "code": "revalidation_required"},
                                            gaps=[gap("revalidation_required", "关联表结构已变化")]))
                if data["status"] in {"error", "unavailable", "partial"}:
                    return as_result(result(data["status"], data, gaps=[
                        gap(data["reason"], "来源读取未完成，不能据此判断对象或关系不存在", request_id=data.get("request_id"))]))
                return platform_response(data)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", str(exc))]))
        if page_minutes is not None and (not definition.get("provincial") or page_size is not None):
            return as_result(result("error", gaps=[gap("invalid_slice_page", "分钟分窗只适用于省网时序视图")]))
        if page_size is not None and definition["tool"] != "query_source_records":
            return as_result(result("error", gaps=[gap("invalid_slice_page", "此视图使用原生取数或任务续接")]))
        if definition.get("source_revision"):
            try:
                if definition["source_revision"] not in slice_source_revision(definition["tool"], include_legacy=True):
                    raise ValueError("视图来源已变化，请从详情重新验证")
            except ValueError as exc:
                return as_result(result("unavailable", {"code": "revalidation_required", "reason": "slice_revalidation_required"},
                    gaps=[gap("slice_revalidation_required", str(exc))]))
        declared = definition.pop("filter_parameters", {})
        if not set(definition.get("required_parameters", [])).issubset(parameters or {}):
            return as_result(result("error", gaps=[gap("invalid_slice_parameters", "请提供视图声明的必填筛选参数")]))
        if definition.get("validation") and filters is not None:
            return as_result(result("error", gaps=[gap("invalid_slice_parameters", "请用 parameters 填写已声明筛选项")]))
        if definition.pop("require_filter_parameters", False) and set(parameters or {}) != set(declared):
            return as_result(result("error", gaps=[gap("invalid_slice_parameters", "请提供全部声明的筛选参数")]))
        if definition.get("provincial"):
            if not parameters or not parameters.get("province_ref") or set(parameters) - {"province_ref", "source_id"}:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", "请选择要查询的省级电网")]))
            try:
                metric_window(start_time, end_time)
                args = await provincial_arguments(definition["arguments"], parameters["province_ref"], parameters.get("source_id"))
                if page_minutes is not None:
                    return await read_provincial_page(definition, slice_view_id, args, parameters,
                                                     start_time, end_time, page_minutes, page)
                response = await read_provincial_slice(
                    args, start_time, end_time, definition.get("source_preferences"))
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", str(exc))]))
            packet = response_value(response)
            if not any(item.get("reason") == "ambiguous_data_source" for item in packet.get("gaps", [])):
                return response
            if "discover_metric_sources" not in visible_runtime(get_runtime()).published:
                return response
            sources = response_value(await invoke_registered(get_runtime, "discover_metric_sources", {
                "metric_ref": args["metric_ref"], "start_time": start_time, "end_time": end_time}))
            choices = (sources.get("data") or {}).get("sources", [])
            return as_result({**packet, "data": {"stage": "choose_metric_source", "sources": choices,
                "next_actions": [{"tool": "run_slice_view", "arguments": {"slice_view_id": slice_view_id,
                    "start_time": start_time, "end_time": end_time,
                    "parameters": {**parameters, "source_id": choice["source_id"]}}} for choice in choices]}})
        if definition["tool"] == "prepare_national_measurement_query" and definition["arguments"].get("province_bindings"):
            from .derived_trial import bind_national_province

            if not parameters or set(parameters) != {"province"} or not isinstance(parameters["province"], str):
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", "请选择要查询的国调省网")]))
            try:
                definition["arguments"] = bind_national_province(definition["arguments"], parameters["province"])
            except ValueError as exc:
                return as_result(result("unavailable", {"next_action": {"tool": "describe_slice_view",
                    "arguments": {"slice_view_id": slice_view_id}}},
                    gaps=[gap("national_province_binding_missing", str(exc))]))
            parameters = None
        if parameters:
            try:
                definition["arguments"] = bind_slice_parameters(
                    definition["tool"], definition["arguments"], declared, parameters)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", str(exc))]))
        if definition["tool"] == "prepare_national_query":
            try:
                if filters is not None:
                    raise ValueError("Use the saved national record filters")
                if definition["tool"] not in visible_runtime(get_runtime()).published:
                    raise ValueError("国调结构化查询未发布")
                params = national_record_arguments(definition["arguments"], definition.get("time_column"),
                                                   start_time, end_time)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_national_slice", str(exc))]))
            return platform_response({"stage": "national_record_job", "provider_id": "epri-national-dispatch-bus",
                "next_action": {"tool": "prepare_national_query", "arguments": params},
                "workflow": ["prepare_national_query", "advance_national_query", "get_national_query",
                             "read_national_result"]})
        if definition["tool"] == "prepare_national_measurement_query":
            tool = definition["tool"]
            try:
                if filters is not None:
                    raise ValueError("国调量测视图的对象及指标由已确认的来源定义指定")
                if tool not in visible_runtime(get_runtime()).published:
                    raise ValueError("国调量测任务工具未发布")
                params = national_measurement_arguments(definition["arguments"], start_time, end_time)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_national_slice", str(exc))]))
            return as_result(result("ok", {"stage": "national_measurement_job", "provider_id": "epri-national-dispatch-bus",
                "next_action": {"tool": tool, "arguments": params},
                "workflow": ["prepare_national_measurement_query", "fetch_national_measurements",
                             "get_national_measurement_query", "read_national_measurements"]},
                provenance={"semantic_notes": {
                    "sample_seconds": (params.get("sample_minutes") or 1) * 60,
                    "timezone": "Asia/Shanghai",
                    "window_semantics": "left_closed_right_open",
                }}))
        if definition["tool"] == "query_object_series":
            try:
                if filters is not None:
                    raise ValueError("时序切片的对象和指标由已确认的 metric_ref 指定")
                return await read_metric_slice(definition["arguments"], start_time, end_time)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_metric_slice", str(exc))]))
        if filters is not None:
            definition["arguments"]["filters"] = filters
        time_column = definition.pop("time_column", None)
        definition.pop("name", None)
        definition.pop("sample_window", None)
        definition.pop("sample_parameters", None)
        definition.pop("source_revision", None)
        definition.pop("validation", None)
        if time_column or start_time is not None or end_time is not None:
            try:
                definition["arguments"] = bind_slice_window(
                    definition["arguments"], time_column, start_time, end_time)
            except (ValueError, TypeError) as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_window", str(exc))]))
        if page_size is not None:
            try:
                current = slice_source_revision("query_source_records")
                if revision is not None and revision != current:
                    raise ValueError("来源已变化，请重新开始查询")
            except ValueError as exc:
                return as_result(result("unavailable", {"code": "revalidation_required", "reason": "slice_revalidation_required"},
                    gaps=[gap("slice_revalidation_required", str(exc))]))
            args = {**definition["arguments"], "limit": page_size, "offset": offset}
            partition_filter = page.get("partition_filter")
            if partition_filter is not None:
                args["filters"] = {**(args.get("filters") or {}), **partition_filter}
            # These opaque actions already passed the identical preflight at
            # issuance. The revision check above still covers every read.
            partition_preflighted = partition_filter is not None and page.get("partition_preflighted") is True
            blocked = None if partition_preflighted else await guard_record_slice(args)
            if blocked is not None:
                if page or start_time is not None or end_time is not None or parameters:
                    return blocked
                packet = response_value(blocked)
                if not any(item["reason"] == "slice_scan_risk" for item in packet["gaps"]):
                    return blocked
                partition_plan = await record_partition_plan(
                    slice_view_id, current, args, page_size, packet["data"].get("plan") or {})
                if partition_plan is None:
                    return blocked
                data = packet["data"]
                return as_result({**packet, "status": "partial",
                    "data": {**data, "partition_plan": partition_plan,
                             "next_actions": [item["action"] for item in partition_plan["partitions"]]}})
            response = await invoke_registered(get_runtime, "query_source_records", args)
            packet = response_value(response)
            data = packet.get("data") or {}
            next_offset = data.get("next_offset")
            if next_offset is None or not data.get("stable_ordering"):
                return response
            ref = page_store.save({"slice_view_id": slice_view_id, "revision": current,
                "filters": filters, "start_time": start_time, "end_time": end_time,
                "parameters": parameters, "page_size": page_size, "offset": next_offset,
                "partition_filter": partition_filter, "partition_preflighted": partition_preflighted})
            return as_result({**packet, "data": {**data, "next_page": {"tool": "run_slice_view",
                "arguments": {"slice_view_id": slice_view_id, "page_ref": ref}}}})
        return await preview_derived_source(**definition)

    mcp._tool_manager.get_tool("run_slice_view").parameters["oneOf"] = [
        {"required": ["slice_view_id"], "properties": {"slice_view_id": {"type": "string", "minLength": 1}}},
        {"required": ["view_id"], "properties": {"view_id": {"type": "string", "minLength": 1}}},
    ]
