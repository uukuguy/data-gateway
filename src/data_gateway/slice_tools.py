"""Optional derived slice-view tools registered when DATA_GATEWAY_ENABLE_DERIVED_PREVIEW=1."""
from time import time
from typing import Literal

from mcp.types import ToolAnnotations

from .contracts import Result, gap, result
from . import semantic_slice_contract as semantic
from .derived_trial import (
    SliceViews,
    bind_slice_parameters,
    bind_slice_window,
    explore_dictionary_classifications,
    metric_window,
    national_measurement_arguments,
    national_record_arguments,
    preview_source_slice,
    profile_slice_values,
    summarize_slice,
)
from .dynamic_slice import DynamicSlice, bus_count_request, bus_record_binding, prepare_national_dictionary
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_slice_tools(mcp, *, gateway, state_dir, annotations, get_runtime, platform_response):
    """Register dynamic and persistent slice-view tools on FastMCP."""
    from .derived_trial import (SliceViews, bind_slice_parameters, bind_slice_window, explore_dictionary_classifications, metric_window, national_measurement_arguments, national_record_arguments,
                                preview_source_slice, profile_slice_values, summarize_slice)
    from .toolset_runtime import response_value

    from .dynamic_slice import DynamicSlice, bus_record_binding, bus_count_request

    from time import time

    dynamic_plans = SliceViews(state_dir / "dynamic-slice-plans")

    def dynamic_scope():
        grant = current_grant.get()
        return [sorted(grant.providers), grant.investigation_subject] if grant else None

    def dynamic_action(arguments):
        ref = dynamic_plans.save({"scope": dynamic_scope(), "expires": int(time()) + 1800,
                                  "revision": slice_source_revision("query_object_series"),
                                  "arguments": arguments})
        return {"tool": "read_dynamic_series", "arguments": {"plan_ref": ref}}

    async def dynamic_read(name, args):
        if name not in visible_runtime(get_runtime()).published:
            raise ValueError(f"当前连接未发布 {name}")
        return response_value(await get_runtime().call(name, args))

    def aggregate_tools(reader):
        if reader == "query_bus_model_records":
            return {"prepare_bus_query", "execute_bus_query", "read_measurement_result"}
        return {"prepare_national_query", "advance_national_query", "read_national_result"}

    @mcp.tool(annotations=annotations)
    async def prepare_dynamic_slice(kind: Literal["dictionary", "series", "records"], object_type: str = "",
                                    metric: str = "", province_only: bool = False, sample_seconds: int | None = None, names: list[str] | None = None,
                                    start_time: str | None = None, end_time: str | None = None,
                                    provider_id: Literal["grid-default", "epri-national-dispatch-bus", "epri-service-bus"] = "grid-default",
                                    bus_source: str | None = None, model_domain: str | None = None,
                                    table: str | None = None, columns: list[str] | None = None,
                                    filters: dict | None = None) -> Result:
        """构建任务内动态切片。记录分析先按业务关键词用 prepare_slice_view 发现表和字段，再传 kind=records、table、columns 和可选 filters。返回可引用的定义及分析、按需读取动作。时序用 kind=series。"""
        try:
            if kind == "records":
                if provider_id != "grid-default":
                    if start_time or end_time or metric or names or province_only or sample_seconds is not None:
                        raise ValueError("总线模型清单支持固定等值条件；时间范围请使用本源时序工具")
                    reader, args = bus_record_binding(provider_id, table, columns, filters or {}, bus_source, model_domain)
                    visible = visible_runtime(get_runtime()).published
                    if reader not in visible:
                        raise ValueError(f"当前连接未发布 {reader}")
                    if reader == "query_bus_model_records":
                        model_sources = gateway.catalog.settings.service_bus_models or {}
                        if model_sources.get(bus_source, {}).get("enabled") is False:
                            raise ValueError("所选内网总线来源已停用")
                    ref = dynamic_plans.save({"kind": "records", "reader": reader, "scope": dynamic_scope(),
                        "expires": int(time()) + 1800, "revision": slice_source_revision(reader), "arguments": args})
                    actions = {"read": {"tool": "read_dynamic_records", "arguments": {"plan_ref": ref}}}
                    if aggregate_tools(reader) <= visible:
                        actions["count"] = {"tool": "analyze_dynamic_slice", "arguments": {"plan_ref": ref}}
                    return platform_response({"provider_id": provider_id, "plan_ref": ref, "actions": actions,
                        "expires_in_seconds": 1800, "group_by_choices": columns, "source_read_verified": False,
                        "prepare_reuse": {"tool": "validate_slice_view", "arguments": {
                            "tool": reader, "arguments": args}} if current_grant.get() is None else None})
                if provider_id != "grid-default" or not table or not columns:
                    raise ValueError("记录视图需要数据库来源、已发现的表和字段")
                if start_time or end_time or metric or names or province_only or sample_seconds is not None:
                    raise ValueError("记录视图的时间和对象范围请通过 filters 绑定")
                request = record_analysis_request(table, filters or {})
                checked = await dynamic_read("prepare_data_query", {"request": {
                    **request, "columns": [f"t.{column}" for column in columns], "limit": 1}})
                if checked["status"] not in {"ok", "partial"}:
                    return as_result(checked)
                ref = dynamic_plans.save({"kind": "records", "scope": dynamic_scope(),
                    "expires": int(time()) + 1800, "revision": slice_source_revision("query_source_records"),
                    "arguments": {"table": table, "columns": columns, "filters": filters or {}}})
                actions = {"read": {"tool": "read_dynamic_records", "arguments": {"plan_ref": ref}}}
                if "execute_data_query" in visible_runtime(get_runtime()).published:
                    actions["count"] = {"tool": "analyze_dynamic_slice", "arguments": {"plan_ref": ref}}
                if "query_source_records" not in visible_runtime(get_runtime()).published:
                    actions.pop("read")
                return platform_response({"plan_ref": ref, "expires_in_seconds": 1800,
                    "actions": actions, "group_by_choices": columns,
                    "usage": "本次分析直接引用 plan_ref。需要跨任务复用时才执行 prepare_reuse。",
                    "prepare_reuse": ({"tool": "validate_slice_view", "arguments": {
                        "tool": "query_source_records", "arguments": {
                            "table": table, "columns": columns, "filters": filters or {}, "limit": 5}}}
                        if current_grant.get() is None and "read" in actions else None)})
            if provider_id == "epri-service-bus":
                visible = visible_runtime(get_runtime()).published
                if kind == "dictionary":
                    name, params = ("search_bus_catalog", {"source": bus_source, "query": metric or object_type}) if bus_source else ("discover_bus_models", {})
                    workflow = ["discover_bus_models", "search_bus_catalog"]
                elif bus_source:
                    name, params = ("search_bus_directory", {"source": bus_source, "kind": "metrics", "query": metric})
                    workflow = ["discover_production_measurements", "discover_production_measurement_keys", "prepare_production_measurement_query", "fetch_production_measurements", "calculate_measurement_features"]
                elif "discover_production_measurements" in visible:
                    name, params = ("discover_production_measurements", {})
                    workflow = ["discover_production_measurements", "discover_production_measurement_keys", "prepare_production_measurement_query", "fetch_production_measurements", "calculate_measurement_features"]
                else:
                    name, params = ("discover_measurement_services", {})
                    workflow = ["prepare_measurement_query", "fetch_measurements", "calculate_measurement_features"]
                if name not in visible:
                    raise ValueError(f"当前连接未发布 {name}")
                return platform_response({"stage": "discover_bus_binding",
                    "next_actions": [{"tool": name, "arguments": params}],
                    "workflow": workflow,
                    "instruction": "用源目录返回的对象、指标和服务键绑定原请求范围；量测先准备 query_ref，按需取值并按 dataset_ref 分析。"})
            if kind == "series" and (not metric.strip() or not names or len(names) > 20):
                raise ValueError("请填写指标和 1 至 20 个对象名称")
            if provider_id == "epri-national-dispatch-bus":
                if kind == "dictionary":
                    if "query_national_model_records" not in visible_runtime(get_runtime()).published:
                        raise ValueError("当前连接未发布国调模型记录查询")
                    return platform_response(prepare_national_dictionary(object_type, province_only))
                if kind != "series":
                    raise ValueError("当前动态入口的国调路径支持时序或对象目录")
                return platform_response(await DynamicSlice(dynamic_read).prepare_national(
                    metric, object_type, names, start_time, end_time))
            if kind == "dictionary" and "find_business_objects" not in visible_runtime(get_runtime()).published:
                raise ValueError("当前连接未发布业务对象目录")
            if kind == "dictionary" and province_only:
                if object_type != "grid" or "query_source_records" not in visible_runtime(get_runtime()).published:
                    raise ValueError("省级电网清单需要当前数据库对象目录")
                return platform_response({"reads": [{"tool": "query_source_records", "arguments": {
                    "table": "SG_DATACENTER.SG_CON_PWRGRID_B", "columns": ["ID", "NAME"],
                    "filters": {"LEVEL": 1003}, "order_by": ["ID"], "limit": 50, "offset": 0}}], "issues": []})
            plan = await DynamicSlice(dynamic_read).prepare(kind, metric, object_type, names or [],
                                                           start_time, end_time, sample_seconds)
            if kind == "series":
                for action in plan["reads"]:
                    action.update(dynamic_action(action["arguments"]))
            return platform_response(plan)
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("dynamic_slice_input", str(exc))]))

    def record_analysis_request(table, filters):
        conditions = []
        for column, condition in filters.items():
            operation = condition if isinstance(condition, dict) else {"op": "eq", "value": condition}
            conditions.append({**operation, "field": f"t.{column}"})
        return {"table": table, "filters": conditions}

    def dynamic_record_arguments(plan_ref):
        plan = dynamic_plans.load(plan_ref)
        if (plan.get("kind") != "records" or plan["scope"] != dynamic_scope()
                or plan["expires"] <= time() or plan["revision"] != slice_source_revision(plan.get("reader", "query_source_records"))):
            raise ValueError("请按当前来源重新准备临时记录视图")
        return plan.get("reader", "query_source_records"), plan["arguments"]

    @mcp.tool(annotations=annotations)
    async def read_dynamic_records(plan_ref: str, offset: int = 0, page_index: int = 1) -> Result:
        """需要明细时按临时记录引用读取一页。用返回的 next_page 续接。"""
        try:
            reader, args = dynamic_record_arguments(plan_ref)
            if reader != "query_source_records":
                if offset or page_index < 1:
                    raise ValueError("请使用总线回执返回的 page_index")
                packet = await dynamic_read(reader, {**args, "page_index": page_index, "page_size": 200})
                data = packet.get("data") or {}
                next_index = data.get("next_page")
                if type(next_index) is int and next_index > page_index:
                    data["next_page"] = {"tool": "read_dynamic_records", "arguments": {
                        "plan_ref": plan_ref, "page_index": next_index}}
                return as_result(packet)
            packet = await dynamic_read("query_source_records", {**args, "offset": offset, "limit": 1000})
            data = packet.get("data") or {}
            if data.get("next_page"):
                data["next_page"] = {"tool": "read_dynamic_records", "arguments": {
                    "plan_ref": plan_ref, "offset": data["next_offset"]}}
            return as_result(packet)
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("dynamic_slice_input", str(exc))]))

    @mcp.tool(annotations=annotations)
    async def analyze_dynamic_slice(plan_ref: str, group_by: str | None = None) -> Result:
        """直接引用临时记录视图计数。可按视图字段分组，只返回统计结果。"""
        try:
            reader, args = dynamic_record_arguments(plan_ref)
            if group_by is not None and group_by not in args["columns"]:
                raise ValueError("分组字段须选自视图列")
            if reader != "query_source_records":
                missing = aggregate_tools(reader) - visible_runtime(get_runtime()).published
                if missing:
                    raise ValueError("当前连接未发布 " + ", ".join(sorted(missing)))
                prepare, params = bus_count_request(reader, args, group_by)
                packet = await dynamic_read(prepare, params)
                data = packet.get("data") or {}
                if data.get("job_id"):
                    data["next_action"] = {"tool": "advance_national_query", "arguments": {"job_id": data["job_id"]}}
                elif data.get("query_ref"):
                    data["next_action"] = {"tool": "execute_bus_query", "arguments": {"query_ref": data["query_ref"]}}
                return as_result(packet)
            groups = [f"t.{group_by}"] if group_by else []
            request = record_analysis_request(args["table"], args["filters"])
            return as_result(await dynamic_read("execute_data_query", {"request": {
                **request, "columns": groups, "group_by": groups, "limit": 1000,
                "aggregates": [{"op": "count", "field": "*", "as": "row_count"}]}}))
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("dynamic_slice_input", str(exc))]))

    @mcp.tool(annotations=annotations)
    async def read_dynamic_series(plan_ref: str) -> Result:
        """按临时计划取时序。使用返回的选择或续页动作继续。"""
        try:
            plan = dynamic_plans.load(plan_ref)
            if plan.get("kind") == "records" or plan["scope"] != dynamic_scope() or plan["expires"] <= time():
                raise ValueError("临时计划已过期或授权范围已变化，请重新准备")
            if plan["revision"] != slice_source_revision("query_object_series"):
                raise ValueError("来源修订已变化，请重新准备临时切片")
            args = plan["arguments"]
            packet = await DynamicSlice(dynamic_read).series_page(
                args["metric_ref"], args["start_time"], args["end_time"], args.get("source_id"))
            data = packet.get("data")
            if data:
                for option in data.get("options", []):
                    option["action"] = dynamic_action(option["action"]["arguments"])
                if data.get("next_page"):
                    data["next_page"] = dynamic_action(data["next_page"]["arguments"])
            return as_result(result(packet["status"], data, gaps=packet.get("gaps"),
                                    provenance=packet.get("provenance")))
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("dynamic_slice_input", str(exc))]))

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
        plan_result = response_value(await get_runtime().call("prepare_data_query", {"request": request}))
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
            return await get_runtime().call(name, params)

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
            return response_value(await get_runtime().call(name, params))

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

        from .derived_trial import NATIONAL_PROVIDER, prepare_national_slice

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
                if national_province_bindings is not None:
                    if "prepare_national_measurement_query" not in visible.published:
                        raise ValueError("当前连接未发布国调量测任务")
                    if not national_province_bindings:
                        raise ValueError("请先发现并确认各省网的对象、指标与来源绑定")
                    if sample_province is None or not start_time or not end_time:
                        return platform_response({"stage": "choose_sample_window",
                            "provincial_options": sorted(national_province_bindings),
                            "prompt": "请选择一个已确认的省网及一小时以内的试读时段。",
                            "continuation": action(provider_id=NATIONAL_PROVIDER,
                                national_province_bindings=national_province_bindings, sample_minutes=sample_minutes),
                            "required_inputs": ["sample_province", "start_time", "end_time"]})
                    window = metric_window(start_time, end_time)
                    return platform_response({"stage": "definition_ready", "provider_id": NATIONAL_PROVIDER,
                        "province_options": sorted(national_province_bindings), "next_action": {
                            "tool": "validate_slice_view", "arguments": {
                                "tool": "prepare_national_measurement_query", "name": query, **window,
                                "arguments": {"method": "PwrgridConMeasure", "sample_minutes": sample_minutes,
                                              "province_bindings": national_province_bindings},
                                "sample_parameters": {"province": sample_province}}}})

                if dictionary is not None:
                    native_dictionary = dictionary.removeprefix("SG_DATACENTER.")
                    packet = await source("lookup_national_dictionary", {
                        "dictionary": native_dictionary, "value": dictionary_value or query,
                    })
                    if packet["status"] not in {"ok", "partial"}:
                        return as_result(packet)
                    data = packet.get("data") or {}
                    return as_result({**packet, "data": {**data, "provider_id": NATIONAL_PROVIDER,
                        "stage": "choose_classified_source",
                        "next_actions": [action(provider_id=NATIONAL_PROVIDER, table=item["table"],
                            filters={item["field"]: str(item["code"])}) for item in data.get("candidates", [])]}})
                if dictionary_query is not None:
                    packet = await source("search_national_directory", {
                        "kind": "tables", "query": dictionary_query, "limit": 20,
                    })
                    if packet["status"] not in {"ok", "partial"}:
                        return as_result(packet)
                    data = packet.get("data") or {}
                    refs = [row["TABLE_NAME_ENG"] for row in data.get("rows", [])
                            if str(row.get("TABLE_NAME_ENG", "")).startswith("SG_DIC_")]
                    return as_result({**packet, "data": {**data, "provider_id": NATIONAL_PROVIDER,
                        "stage": "choose_dictionary", "next_actions": [
                            action(provider_id=NATIONAL_PROVIDER, dictionary=ref,
                                   dictionary_value=dictionary_value or query) for ref in refs]}})
                if table and columns and any(value is not None for value in
                                                 (time_column, start_time, end_time, national_record_filters)):
                    if filters is not None and national_record_filters is not None:
                        raise ValueError("Choose equality filters or national_record_filters")
                    conditions = national_record_filters if national_record_filters is not None else [
                        {"field": field, "op": "eq", "value": value} for field, value in (filters or {}).items()]
                    args = {"table": table, "columns": columns, "filters": conditions}
                    params = national_record_arguments(args, time_column, start_time, end_time)
                    if "prepare_national_query" not in visible.published:
                        raise ValueError("当前授权目录未发布国调结构化查询")
                    return platform_response({"provider_id": NATIONAL_PROVIDER, "stage": "national_record_slice",
                        "next_action": {"tool": "prepare_national_query", "arguments": params},
                        "validation_action": {"tool": "validate_slice_view", "arguments": {"tool": "prepare_national_query",
                            "arguments": args, "time_column": time_column, "start_time": start_time,
                            "end_time": end_time, "name": query}}})
                if national_measurement is not None:
                    binding_inputs = {"method", "object_ids", "metric_id", "sample_minutes"}
                    if not {"method", "object_ids", "metric_id"} <= national_measurement.keys() or (
                        national_measurement.keys() - binding_inputs
                    ):
                        raise ValueError("Use method, object_ids, metric_id and optional sample_minutes")
                    window = metric_window(start_time, end_time)
                    packet = await source("discover_national_measurements",
                        {**national_measurement, **window, "lookup_source": True})
                    if packet["status"] not in {"ok", "partial"}:
                        return as_result(packet)
                    data = packet.get("data") or {}
                    choices, sample_choices = [], []
                    for target in (packet.get("provenance", {}).get("next_actions") or data.get("next_actions", [])):
                        if target.get("tool") != "prepare_national_measurement_query":
                            continue
                        arguments = {key: value for key, value in target["arguments"].items() if key not in window}
                        choices.append({"tool": "validate_slice_view", "arguments": {
                            "tool": target["tool"], "arguments": arguments, **window, "name": query,
                        }})
                        if arguments["method"] == "PwrgridConMeasure" and len(arguments["object_ids"]) == 1:
                            choices[-1]["province_binding"] = {"object_id": arguments["object_ids"][0],
                                "metric_id": arguments["metric_id"], "data_source_id": arguments["data_source_id"]}
                        if "sample_national_measurement_windows" in visible.published and len(arguments["object_ids"]) == 1:
                            sample_choices.append({"tool": "sample_national_measurement_windows",
                                "arguments": {**{key: arguments[key] for key in
                                              ("method", "metric_id", "data_source_id", "sample_minutes")},
                                              "object_id": arguments["object_ids"][0]},
                                "required_input": "windows"})
                    return as_result({**packet, "data": {**data, "provider_id": NATIONAL_PROVIDER,
                        "validation_actions": choices, "sample_choices": sample_choices}})
                supports_metric = any(value is not None for value in (object_type, object_name, metric_query))
                packet = await prepare_national_slice(
                    source, query=(metric_query or query) if supports_metric else query, object_type=object_type,
                    object_name=object_name, start_time=start_time, end_time=end_time,
                    business_scope=business_scope, sample_minutes=sample_minutes, table=table,
                    columns=columns, filters=filters, model_domain=model_domain,
                )
                if packet["status"] not in {"ok", "partial"}:
                    return as_result(packet)
                data = packet.get("data") or {}
                if not table:
                    continuation = []
                    for target in (packet.get("provenance", {}).get("next_actions") or data.get("next_actions", [])):
                        if target.get("tool") == "discover_national_measurements":
                            args = target["arguments"]
                            binding = {key: args[key] for key in ("method", "object_ids", "metric_id", "sample_minutes")}
                            continuation.append(action(provider_id=NATIONAL_PROVIDER, national_measurement=binding,
                                start_time=args["start_time"], end_time=args["end_time"]))
                    if continuation:
                        data = {**data, "slice_next_actions": continuation}
                if table and columns is None:
                    data = {**data, "dynamic_analysis": {"tool": "prepare_dynamic_slice", "arguments": {
                        "kind": "records", "provider_id": NATIONAL_PROVIDER, "model_domain": model_domain,
                        "table": table, "filters": filters}, "required_input": "columns"}, "stage": "choose_columns", "continuation": action(
                        provider_id=NATIONAL_PROVIDER, table=table, filters=filters, model_domain=model_domain)}
                if table and columns and isinstance(data.get("rows"), list):
                    arguments = {"domain": model_domain, "table": table, "columns": columns,
                                 "filters": filters}
                    data = {**data, "stage": "preview", "next_action": {"tool": "save_slice_view",
                        "arguments": {"tool": "query_national_model_records", "arguments": arguments,
                                      "name": query}}}
                    if explore_values:
                        if any(column not in columns for column in numeric_columns or []):
                            raise ValueError("numeric_columns must be selected in columns")
                        data["value_profile"] = {"scope": "returned_rows", "row_count": len(data["rows"]),
                            "columns": profile_slice_values(data["rows"], columns, numeric_columns or [])}
                return as_result({**packet, "data": {**data, "provider_id": NATIONAL_PROVIDER}})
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

    slice_views = SliceViews(state_dir / "slice-views")
    invalid_views = state_dir / "slice-view-invalidations"

    async def read_metric_slice(arguments, start_time, end_time):
        if "query_object_series" not in visible_runtime(get_runtime()).published:
            raise ValueError("当前授权目录未发布对象时序查询")
        window = metric_window(start_time, end_time)
        return await get_runtime().call("query_object_series", {**arguments, **window})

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
        detail = response_value(await get_runtime().call("get_business_object", {"object_ref": province_ref}))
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
        sources = await get_runtime().call("discover_metric_sources", {"metric_ref": args["metric_ref"], **window})
        packet = response_value(sources)
        if packet["status"] not in {"ok", "partial"}:
            return sources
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
            return as_result(result("unavailable", gaps=[gap("slice_revalidation_required", "来源已变化，请重新开始查询")]))
        preferences = definition.get("source_preferences")
        if preferences and args["source_id"] is not None:
            raise ValueError("此视图已有确认的来源策略，不能同时指定临时来源")
        chosen = previous["pinned_source"] if previous else args["source_id"]
        if not previous and chosen is None:
            if "discover_metric_sources" not in visible_runtime(get_runtime()).published:
                raise ValueError("当前连接未发布量测来源发现")
            found = await get_runtime().call("discover_metric_sources", {"metric_ref": args["metric_ref"], **window})
            discovered = response_value(found)
            if discovered["status"] not in {"ok", "partial"}:
                return found
            candidates = (discovered.get("data") or {}).get("sources", [])
            if preferences:
                chosen = choose_preferred_slice_source(preferences, candidates)
            elif len(candidates) == 1:
                chosen = candidates[0]["source_id"]
            if chosen is None:
                choices = [] if preferences else candidates
                actions = [{"tool": "run_slice_view", "arguments": {"slice_view_id": view_id,
                    "start_time": start_time, "end_time": end_time, "page_minutes": minutes,
                    "parameters": {**parameters, "source_id": item["source_id"]}}}
                    for item in choices if item.get("source_id") is not None]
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

    def jurisdiction_view(definition):
        return definition.get("semantic_view") == "substation_jurisdiction" and definition.get("schema") == semantic.SCHEMA

    def slice_summary(ref, definition):
        args = definition["arguments"]
        tool = definition["tool"]
        metric = args.get("metric_ref") or {}
        table = args.get("table")
        metric_id = args.get("metric_id") or metric.get("measurement_id")
        time_column = definition.get("time_column")
        timed = bool(time_column or tool in {"query_object_series", "prepare_national_measurement_query"})
        provider = ("epri-national-dispatch-bus" if "national" in tool else
                    "epri-service-bus" if tool == "query_bus_model_records" else "grid-default")
        invalidated = (invalid_views / ref).is_file()
        name = definition.get("name") or table or str(metric_id or ref)
        if jurisdiction_view(definition):
            capabilities = semantic.JURISDICTION_CAPABILITIES["substation"]
            aliases = [*semantic.JURISDICTION_ALIASES, *semantic.PROFILE["synonyms"]]
        else:
            capabilities = ["指标时序查询" if metric_id or metric else "按时间查询记录" if timed else "记录查询"]
            aliases = [value for value in (name, table, metric_id) if isinstance(value, str) and value]
        return {"slice_view_id": ref, "name": name,
                "capabilities": capabilities, "search_aliases": list(dict.fromkeys(aliases)),
                "provider_id": provider, "source_tool": tool, "table": table, "metric_id": metric_id,
                "time_column": time_column, "required_parameters": ["start_time", "end_time"] if timed else [],
                "verification_status": ("revalidation_required" if invalidated else "sample_verified" if definition.get("validation") else
                                        definition.get("verification_status", "legacy_unverified")),
                "sample_window": definition.get("sample_window")}

    def verified_view_summary():
        from collections import Counter
        counts = Counter()
        labels = {}
        total = 0
        published_views = []
        discovery_terms = set()
        if current_grant.get() is None:
            visible = visible_runtime(get_runtime())
            revisions = {}
            for ref, definition in slice_views.list():
                tool = definition.get("tool")
                if tool not in visible.published or not definition.get("validation") or (invalid_views / ref).is_file():
                    continue
                try:
                    if tool not in revisions:
                        revisions[tool] = slice_source_revision(tool)
                    if revisions[tool] != definition.get("source_revision"):
                        continue
                except ValueError:
                    continue
                total += 1
                published_views.append((ref, definition))
                item = slice_summary(ref, definition)
                for term in [item["name"], *item["capabilities"], *item["search_aliases"]]:
                    if isinstance(term, str) and 0 < len(term) <= 100:
                        discovery_terms.add(term)
                profile = definition.get("semantic_profile") or {}
                # Previously saved v2 views predate the optional labels.
                capabilities = profile.get("capabilities_by_entity", {})
                if jurisdiction_view(definition):
                    capabilities = semantic.JURISDICTION_CAPABILITIES
                for entity in set(profile.get("entity_types", [])):
                    if isinstance(entity, str) and 0 < len(entity) <= 100 and not any(ord(c) < 32 for c in entity):
                        counts[entity] += 1
                        labels.setdefault(entity, set()).update(capabilities.get(entity, []))
        from .progressive_discovery import fingerprint, canonical
        summary = {"version": "verified-view-summary/1", "total_verified": min(total, 100000), "coverage_by_entity": []}
        for key, count in sorted(counts.items())[:64]:
            summary["coverage_by_entity"].append({"entity_type": key, "count": min(count, 100000)})
            if len(canonical(summary)) > 4096:
                summary["coverage_by_entity"].pop()
                break
        for entry in summary["coverage_by_entity"]:
            for label in sorted(labels[entry["entity_type"]])[:3]:
                previous = entry.get("capabilities", [])
                entry["capabilities"] = [*previous, label]
                if len(canonical(summary)) > 4096:
                    if previous:
                        entry["capabilities"] = previous
                    else:
                        del entry["capabilities"]
                    break
        return summary, fingerprint(sorted(published_views)), sorted(discovery_terms)[:32]

    mcp._tool_manager.verified_view_summary = verified_view_summary

    def slice_access_error():
        return as_result(result("error", gaps=[gap("view_storage_unavailable", "此实例仅允许主访问凭据管理视图")]))

    @mcp.tool(annotations=annotations, meta={"data-gateway/capability": {"semantics": {
        "search_aliases": ["查找切片视图", "已验证视图", "verified slice views"],
    }}})
    async def list_slice_views(query: str = "", limit: int = 5, offset: int = 0,
                               provider_id: str | None = None, include_unverified: bool = False,
                               entity_type: str | None = None, domain: str | None = None) -> Result:
        """检索已验证切片视图（slice views），优先复用业务清单、实体归属或对象指标时序切片视图。可按名称、来源表、指标编码和提供方筛选。默认返回至多五条已验证摘要；选中后调用 describe_slice_view。无匹配可一次性取数或探索构建。"""
        if current_grant.get() is not None:
            return slice_access_error()
        if not 1 <= limit <= 50 or offset < 0:
            return as_result(result("error", gaps=[gap("invalid_view_page", "limit 为 1 至 50，offset 至少为 0")]))
        visible = visible_runtime(get_runtime())
        views = []
        revisions = {}
        for ref, definition in slice_views.list():
            if definition["tool"] not in visible.published:
                continue
            summary = slice_summary(ref, definition)
            tool = definition["tool"]
            if summary["verification_status"] == "sample_verified":
                if tool not in revisions:
                    try:
                        revisions[tool] = slice_source_revision(tool)
                    except ValueError:
                        revisions[tool] = None
                if revisions[tool] != definition.get("source_revision"):
                    summary["verification_status"] = "revalidation_required"
            if not include_unverified and summary["verification_status"] != "sample_verified":
                continue
            if provider_id is not None and provider_id != summary["provider_id"]:
                continue
            profile = definition.get("semantic_profile") or {}
            if entity_type and entity_type not in profile.get("entity_types", []):
                continue
            if domain and domain != profile.get("domain"):
                continue
            import re
            def tokens(value):
                parts = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]+", value.casefold())
                return [token for part in parts for token in
                        ([part[i:i+2] for i in range(len(part)-1)] if len(part) > 1 and "\u4e00" <= part[0] <= "\u9fff" else [part])]
            fields = [(" ".join(summary["search_aliases"]), 6), (" ".join(summary["capabilities"]), 4),
                      (summary["name"], 5), (str(summary.get("metric_id") or ""), 5), (str(profile), 4),
                      (str(summary["table"] or ""), 2),
                      (" ".join(definition["arguments"].get("columns", [])), 1)]
            terms = tokens(query)
            score = sum(weight for term in terms for value, weight in fields if term in value.casefold())
            if terms and not score:
                continue
            views.append((score, {**summary, "companion_tools": (["describe_slice_view", "run_slice_view"]
                          if summary["verification_status"] == "sample_verified" else ["describe_slice_view"]), "input_modes": definition.get("input_modes", []),
                "output_semantics": profile.get("output_semantics", {}),
                "detail": {"tool": "describe_slice_view", "arguments": {"slice_view_id": ref}}}))
        views.sort(key=lambda item: -item[0])
        views = [item for _, item in views]
        from collections import Counter

        end = offset + limit
        explore_args = {"query": query}
        if provider_id:
            explore_args["provider_id"] = provider_id
        return platform_response({"views": views[offset:end], "total_matches": len(views),
            "providers": dict(Counter(item["provider_id"] for item in views)),
            "next_offset": end if end < len(views) else None,
            "explore": {"tool": "prepare_slice_view", "arguments": explore_args} if query and not views else None})

    @mcp.tool(annotations=annotations)
    async def describe_slice_view(slice_view_id: str) -> Result:
        """读取已验证切片视图（slice view）的来源、语义口径、输入模式、验证证据及调用示例。"""
        if current_grant.get() is not None:
            return slice_access_error()
        try:
            definition = slice_views.load(slice_view_id)
            if definition["tool"] not in visible_runtime(get_runtime()).published:
                raise ValueError("View source tool is unavailable")
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_view", str(exc))]))
        summary = slice_summary(slice_view_id, definition)
        if definition.get("source_revision"):
            try:
                current = slice_source_revision(definition["tool"])
            except ValueError:
                current = None
            if current != definition.get("source_revision"):
                summary["verification_status"] = "revalidation_required"
        summary["companion_tools"] = ["describe_slice_view"]
        if summary["verification_status"] == "sample_verified":
            summary["companion_tools"].append("run_slice_view")
        from .derived_trial import slice_window_contract

        if definition.get("schema") == semantic.SCHEMA:
            return platform_response({**summary, **definition, "call_schema": semantic.call_schema(slice_view_id),
                "sample_call": {"tool": "run_slice_view", "arguments": {"slice_view_id": slice_view_id,
                               "parameters": definition["sample_parameters"]}}})
        window_contract = slice_window_contract(slice_view_id, definition)
        window = definition.get("sample_window") or {}
        required = summary["required_parameters"]
        parameter_fields = {field: {"type": kind} for field, kind in definition.get("filter_parameters", {}).items()}
        properties = {"slice_view_id": {"const": slice_view_id},
                      **window_contract["window_schema"]["properties"]}
        if definition["tool"] == "query_source_records":
            properties["page_size"] = {"type": "integer", "minimum": 1, "maximum": 100}
        if parameter_fields:
            properties["parameters"] = {"type": "object", "properties": parameter_fields,
                                        "additionalProperties": False}
            mandatory = definition.get("required_parameters", sorted(parameter_fields) if definition.get("require_filter_parameters") else [])
            if mandatory:
                properties["parameters"]["required"] = mandatory
                required = [*required, "parameters"]
        draft = {key: definition[key] for key in
                 ("tool", "arguments", "time_column", "statistics", "name", "filter_parameters", "sample_parameters", "provincial", "source_preferences")
                 if definition.get(key) is not None}
        call_arguments = {"slice_view_id": slice_view_id, **window}
        national_provinces = definition["arguments"].get("province_bindings")
        if national_provinces:
            properties["parameters"] = {"type": "object", "properties": {
                "province": {"type": "string", "enum": sorted(national_provinces)}},
                "required": ["province"], "additionalProperties": False}
            required = [*required, "parameters"]
            call_arguments["parameters"] = definition["sample_parameters"]
        if definition.get("provincial"):
            properties["page_minutes"] = {"type": "integer", "minimum": 1, "maximum": 60}
            properties["parameters"] = {"type": "object", "properties": {
                "province_ref": {"type": "object"}, "source_id": {"type": "string"}},
                "required": ["province_ref"], "additionalProperties": False}
            if definition.get("source_preferences"):
                properties["parameters"]["properties"].pop("source_id")
            required = [*required, "parameters"]
            call_arguments["parameters"] = {"province_ref": definition["sample_parameters"]["province_ref"]}
            if window and "source_id" in definition["sample_parameters"]:
                call_arguments["parameters"]["source_id"] = definition["sample_parameters"]["source_id"]
        elif definition.get("require_filter_parameters"):
            call_arguments["parameters"] = definition["sample_parameters"]
        analysis_actions = []
        binding = definition["arguments"]
        if (definition["tool"] == "query_source_records" and not required
                and not definition.get("require_filter_parameters") and not binding.get("query")
                and summary["verification_status"] == "sample_verified"
                and "execute_data_query" in visible_runtime(get_runtime()).published):
            analysis_actions.append({"tool": "summarize_slice_view",
                "arguments": {"slice_view_id": slice_view_id}})
        if (definition["tool"] in {"query_bus_model_records", "query_national_model_records"}
                and not required and not definition.get("filter_parameters")
                and summary["verification_status"] == "sample_verified"):
            native = definition["tool"] == "query_bus_model_records"
            fixed = binding.get("filters") or ([] if native else {})
            if not native or (all(f.get("op") == "eq" for f in fixed)
                              and len({f["field"] for f in fixed}) == len(fixed)):
                analysis_actions.append({"tool": "prepare_dynamic_slice", "arguments": {
                    "kind": "records", "provider_id": summary["provider_id"], "table": binding["table"],
                    "columns": binding["columns"], "filters": {f["field"]: f["value"] for f in fixed} if native else fixed,
                    **({"bus_source": binding["source"]} if native else {"model_domain": binding["domain"]})}})
        return platform_response({**summary, "binding": binding,
            "analysis_actions": analysis_actions,
            "usage": "分析计划可保存 slice_view_id。按目标选择分析动作；需要明细时再按 call_schema 组装 call。",
            "validation": definition.get("validation"),
            "sample_parameters": definition.get("sample_parameters"),
            "source_preferences": definition.get("source_preferences"),
            "revalidate": {"tool": "validate_slice_view", "arguments": {**draft, **window}},
            "window_contract": window_contract,
            "call_schema": {"type": "object", "additionalProperties": False,
                            "properties": properties, "required": ["slice_view_id", *required]},
            "call": (None if definition.get("verification_status") == "pending_sample"
                     else {"tool": "run_slice_view", "arguments": call_arguments})})

    @mcp.tool(annotations=annotations)
    async def summarize_slice_view(slice_view_id: str, group_by: str | None = None) -> Result:
        """按已保存的记录视图引用统计行数，可按一个视图字段分组。沿用原来源和筛选，返回聚合结果。"""
        detail = response_value(await describe_slice_view(slice_view_id))
        if not any(a["tool"] == "summarize_slice_view" for a in (detail.get("data") or {}).get("analysis_actions", [])):
            if detail["status"] != "ok":
                return as_result(detail)
            return platform_response({"stage": "inspect_view", "next_action": {
                "tool": "describe_slice_view", "arguments": {"slice_view_id": slice_view_id}},
                "instruction": "按视图契约选择时间窗和参数后执行，使用返回的指标引用或切片值继续分析。"})
        binding = detail["data"]["binding"]
        if group_by is not None and group_by not in (binding.get("columns") or []):
            return as_result(result("error", gaps=[gap("invalid_group_field", "请从视图已选列选择分组字段")]))
        groups = [f"t.{group_by}"] if group_by else []
        filters = []
        for column, condition in (binding.get("filters") or {}).items():
            operation = condition if isinstance(condition, dict) else {"op": "eq", "value": condition}
            filters.append({**operation, "field": f"t.{column}"})
        return as_result(response_value(await get_runtime().call("execute_data_query", {"request": {
            "table": binding["table"], "columns": groups, "group_by": groups,
            "filters": filters, "aggregates": [{"op": "count", "field": "*", "as": "row_count"}],
            "limit": 1000}})))

    receipt_store = SliceViews(state_dir / "slice-view-validation")
    page_store = SliceViews(state_dir / "slice-view-pages")
    draft_store = SliceViews(state_dir / "slice-view-drafts")

    def slice_source_revision(tool):
        from .progressive_discovery import fingerprint

        registered = visible_runtime(get_runtime()).tools.get(tool)
        if registered is None:
            raise ValueError("View source tool is unavailable")
        binding_store = getattr(gateway.data_sources, "binding_store", None)
        binding = {}
        if binding_store is not None and tool in {"query_source_records", "query_object_series"}:
            from grid_database.binding import BindingError

            try:
                binding = binding_store.capture()
            except BindingError as exc:
                raise ValueError("当前数据库绑定无法验证") from exc
            if not binding.get("available"):
                raise ValueError("当前数据库绑定不可用")
        return fingerprint({"tool": tool,
            "schema": registered.definition.input_schema, "contract": registered.contract,
            "provider": registered.provider_metadata, "binding": binding.get("generation"),
            "connections": gateway.catalog.settings.tool_connections})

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
            return await evaluate_national(dynamic_read, table, parameters, binding)
        if "query_source_records" not in source.published:
            raise ValueError("当前连接未开通记录查询")
        target = source.tools["query_source_records"].definition.execution.target
        if target != "data_gateway.default_toolsets.table_access.implementation:query_source_records":
            raise ValueError("语义视图需要本实例的数据库记录工具")
        return await anyio.to_thread.run_sync(evaluate, provider_context(gateway), table, parameters, binding)

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                          idempotentHint=False, openWorldHint=False))
    async def validate_slice_view(tool: str, arguments: dict, statistics: list[str] | None = None,
                                  time_column: str | None = None, start_time: str | None = None,
                                  end_time: str | None = None, name: str | None = None,
                                  filter_parameters: dict[str, Literal["string", "integer", "number", "boolean"]] | None = None,
                                  sample_parameters: dict | None = None,
                                  provincial: bool = False, check_only: bool = False,
                                  source_preferences: list[str] | None = None,
                                  semantic_view: Literal["substation_jurisdiction"] | None = None,
                                  required_parameters: list[str] | None = None) -> Result:
        """实际试读待保存的切片，验证非空样本和来源，再签发短效验证引用。变电站行政省份与调度省网归属可选择 semantic_view=substation_jurisdiction，sample_parameters 提供 substation_name 或 substation_id。国调会运行有界原生试读任务。"""
        if current_grant.get() is not None:
            return slice_access_error()
        from datetime import datetime, timezone

        try:
            revision = slice_source_revision(tool)
            if required_parameters is not None and (semantic_view or not filter_parameters
                    or len(set(required_parameters)) != len(required_parameters)
                    or not set(required_parameters).issubset(filter_parameters)):
                raise ValueError("required_parameters 只可选择声明过的筛选参数")
            if semantic_view is not None:
                valid_tools = {"query_source_records", "query_national_model_records"}
                allowed_keys = {"table", "domain"} if tool == "query_national_model_records" else {"table"}
                if tool not in valid_tools or "table" not in arguments or set(arguments) - allowed_keys or not isinstance(arguments["table"], str):
                    raise ValueError("语义切片须指定 query_source_records 或 query_national_model_records 及注册的变电站基表")
                if tool == "query_national_model_records" and arguments.get("domain") not in (None, "container"):
                    raise ValueError("国调变电站基表语义切片仅支持 container 模型域")
                if provincial or any(v is not None for v in (statistics, time_column, start_time, end_time, filter_parameters, source_preferences)):
                    raise ValueError("语义切片只接受已注册的输入模式和投影")
                binding, sample = await semantic_query(arguments["table"], sample_parameters, tool=tool)
                if sample.get("status") != "ok" or not all(sample.get(k) for k in semantic.PROFILE["output_semantics"]):
                    return as_result(result("unavailable", sample, gaps=[gap("slice_sample_unverified", "需要唯一且双口径完整的验证样本")]))
                if revision != slice_source_revision(tool):
                    raise ValueError("试读期间来源绑定已变更")
                checked_at = time()
                definition = {"schema": semantic.SCHEMA, "semantic_view": semantic_view,
                    "name": name or "变电站行政省份与调度省网归属", "tool": tool, "arguments": arguments,
                    "semantic_profile": semantic.PROFILE, "input_modes": semantic.INPUT_MODES,
                    "declared_projections": semantic.PROJECTIONS, "provenance_binding": binding,
                    "source_revision": revision, "sample_window": {}, "sample_parameters": sample_parameters,
                    "validation": {"sample_count": 1, "checked_at": checked_at, "sample_kind": "rows"}}
                if check_only:
                    return platform_response({"sample": sample, "verification": definition["validation"]})
                ref = receipt_store.save({"definition": definition, "expires_at": checked_at + 1800})
                return platform_response({"validation_ref": ref, "sample": sample, "next_action": {
                    "tool": "save_slice_view", "arguments": {"validation_ref": ref}}})
            if source_preferences is not None:
                from .derived_trial import choose_preferred_slice_source

                if not provincial or (sample_parameters or {}).get("source_id") is not None:
                    raise ValueError("来源策略仅用于省网视图，且不能同时指定临时来源")
                choose_preferred_slice_source(source_preferences, [])
            if filter_parameters:
                if tool not in {"query_source_records", "query_national_model_records", "prepare_national_query"}:
                    raise ValueError("当前时序视图固定对象和指标引用，只开放时间窗")
                conditions = arguments.get("filters") or {}
                fixed = ({item["field"] for item in conditions} if isinstance(conditions, list) else set(conditions))
                if set(filter_parameters) & (fixed | {time_column}):
                    raise ValueError("可变筛选不能覆盖固定筛选或时间约束")
                if tool in {"query_national_model_records", "prepare_national_query"} and "boolean" in filter_parameters.values():
                    raise ValueError("国调筛选不支持布尔参数")
            sample_arguments = arguments
            national_provinces = tool == "prepare_national_measurement_query" and "province_bindings" in arguments
            if national_provinces:
                from .derived_trial import bind_national_province

                bindings = arguments["province_bindings"]
                if (provincial or filter_parameters or set(arguments) - {"method", "sample_minutes", "province_bindings"}
                        or arguments.get("method") != "PwrgridConMeasure"
                        or not isinstance(bindings, dict) or not 1 <= len(bindings) <= 40):
                    raise ValueError("国调省网视图需要电网量测方法和 1 至 40 条已确认绑定")
                for label, binding in bindings.items():
                    if (not isinstance(label, str) or not label.strip() or not isinstance(binding, dict)
                            or set(binding) != {"object_id", "metric_id", "data_source_id"}
                            or any(not isinstance(v, str) or not v.strip() for v in binding.values())):
                        raise ValueError("每条省网绑定需要名称和已发现的对象、指标及来源引用")
                if set(sample_parameters or {}) != {"province"} or not isinstance(sample_parameters["province"], str):
                    raise ValueError("请选择一个已登记省网作为试读参数")
                sample_arguments = bind_national_province(arguments, sample_parameters["province"])
            elif provincial:
                if tool != "query_object_series" or filter_parameters or set(sample_parameters or {}) - {"province_ref", "source_id"}:
                    raise ValueError("省网时序试读需要省网引用及可选样本来源")
            elif sample_parameters is not None:
                required_keys = set(filter_parameters or {}) if required_parameters is None else set(required_parameters)
                if not filter_parameters or not required_keys.issubset(sample_parameters) or not set(sample_parameters).issubset(filter_parameters):
                    raise ValueError("试读须提供必填筛选参数，且只可使用已声明字段")
                sample_arguments = bind_slice_parameters(tool, arguments, filter_parameters, sample_parameters)
            if check_only:
                if not provincial or "list_object_metrics" not in visible_runtime(get_runtime()).published:
                    raise ValueError("仅支持已经选择指标口径的省网视图定义检查")
                if set(arguments) != {"metric_ref"} or not isinstance(arguments["metric_ref"], dict):
                    raise ValueError("请选择目录返回的指标口径")
                sample = sample_parameters or {}
                bound = await provincial_arguments(arguments, sample.get("province_ref"))
                metric = bound["metric_ref"]
                catalog = response_value(await get_runtime().call("list_object_metrics", {
                    "object_ref": metric["object_ref"], "measurement_id": metric["measurement_id"]}))
                if not any(option["metric_ref"] == metric
                           for entry in (catalog.get("data") or {}).get("metrics", [])
                           for option in entry.get("query_options", [])):
                    raise ValueError("指标映射已变更，请重新选择")
                template = {**metric, "object_ref": {key: value for key, value in metric["object_ref"].items()
                                                     if key != "object_id"}}
                definition = {"tool": tool, "arguments": {"metric_ref": template}, "name": name,
                    "source_revision": revision, "provincial": True, "sample_parameters": sample,
                    "sample_window": {}, "verification_status": "pending_sample"}
                if source_preferences is not None:
                    definition["source_preferences"] = source_preferences
                ref = receipt_store.save({"definition": definition,
                    "expires_at": datetime.now(timezone.utc).timestamp() + 1800})
                return platform_response({"validation_ref": ref, "verification_status": "pending_sample",
                    "next_action": {"tool": "save_slice_view", "arguments": {"validation_ref": ref}}})
            window = {"start_time": start_time, "end_time": end_time} if start_time is not None or end_time is not None else {}
            native_job = {
                "prepare_national_query": ("advance_national_query", "read_national_result", "rows"),
                "prepare_national_measurement_query": ("fetch_national_measurements", "read_national_measurements", "points"),
            }.get(tool)
            if native_job:
                if statistics:
                    raise ValueError("国调视图的统计由原生任务提供")
                if tool == "prepare_national_measurement_query":
                    params = national_measurement_arguments(sample_arguments, start_time, end_time)
                    elapsed = datetime.fromisoformat(end_time) - datetime.fromisoformat(start_time)
                    if elapsed.total_seconds() > 3600 or len(params["object_ids"]) != 1:
                        raise ValueError("国调保存验证须用单对象一小时内的试读窗口")
                else:
                    if set(arguments) - {"table", "columns", "filters", "domain", "page_size", "max_source_calls"}:
                        raise ValueError("国调记录视图仅接受原生明细查询参数")
                    params = national_record_arguments(sample_arguments, time_column, start_time, end_time)
                advance, read, key = native_job
                if not {tool, advance, read} <= visible_runtime(get_runtime()).published:
                    raise ValueError("国调试读任务链未发布")
                prepared = response_value(await get_runtime().call(tool, {**params, "max_source_calls": 2}))
                job_id = (prepared.get("data") or {}).get("job_id")
                if not job_id:
                    return as_result(prepared)
                cap = {"max_calls": 2} if key == "points" else {"max_pages": 2}
                advanced = response_value(await get_runtime().call(advance, {"job_id": job_id, **cap}))
                if advanced["status"] not in {"ok", "partial"}:
                    return as_result(advanced)
                preview = response_value(await get_runtime().call(read, {"job_id": job_id, "limit": 20}))
            elif tool == "query_object_series":
                if set(arguments) - {"metric_ref", "source_id"} or "metric_ref" not in arguments:
                    raise ValueError("时序定义使用已选 metric_ref 和 source_id")
                key = "points"
                metric_args = arguments
                if provincial:
                    if (datetime.fromisoformat(metric_window(start_time, end_time)["end_time"])
                            - datetime.fromisoformat(start_time)).total_seconds() > 3600:
                        raise ValueError("省网视图试读请选择一小时以内的时间段")
                    sample = sample_parameters or {}
                    metric_args = await provincial_arguments(arguments, sample.get("province_ref"), sample.get("source_id"))
                preview = response_value(await read_provincial_slice(
                    metric_args, start_time, end_time, source_preferences))
            else:
                if statistics is not None and len(statistics) > 20:
                    raise ValueError("Select at most twenty statistics columns")
                args = sample_arguments
                if time_column or window:
                    if tool != "query_source_records":
                        raise ValueError("在当前模型预览路径不能应用时间参数")
                    args = bind_slice_window(sample_arguments, time_column, start_time, end_time)
                key = "rows"
                preview = response_value(await preview_derived_source(tool, args, statistics))

            if provincial and any(item.get("reason") == "ambiguous_data_source" for item in preview.get("gaps", [])):
                discovery = {"metric_ref": metric_args["metric_ref"], **window}
                if "discover_metric_sources" not in visible_runtime(get_runtime()).published:
                    return as_result(preview)
                found = response_value(await get_runtime().call("discover_metric_sources", discovery))
                choices = (found.get("data") or {}).get("sources", [])
                return as_result({**preview, "data": {"stage": "choose_metric_source", "sources": choices,
                    "prompt": "这个省网和时段有多个数据来源。请选择本次试读要用的来源。",
                    "next_actions": [{"tool": "validate_slice_view", "arguments": {
                        "tool": tool, "arguments": arguments, **window, "name": name,
                        "provincial": True, "sample_parameters": {
                            **sample, "source_id": choice["source_id"]}}} for choice in choices]}})
            data = (preview or {}).get("data") or {}
            samples = data.get(key)
            if not preview or preview["status"] not in {"ok", "partial"} or not samples:
                return as_result(result("unavailable", {"source_receipt": preview},
                    gaps=[gap("slice_sample_unverified", "未取得可验证样本，可调整样本条件后重试")]))
            if key == "points" and not any(point.get("value") is not None and point.get("valid") is not False
                                           for point in samples):
                return as_result(result("unavailable", {"source_receipt": preview},
                    gaps=[gap("slice_sample_unverified", "试读未取得非空量测值")]))
            if revision != slice_source_revision(tool):
                raise ValueError("试读期间来源绑定已变更，请重新验证")
            checked_at = datetime.now(timezone.utc).timestamp()
            definition = {"tool": tool, "arguments": arguments, "statistics": statistics,
                "time_column": time_column, "name": name, "sample_window": window,
                "source_revision": revision, "filter_parameters": dict(filter_parameters or {}),
                "validation": {"sample_count": len(samples), "sample_kind": key,
                               "request_id": (preview.get("provenance") or {}).get("request_id"),
                               "job_id": data.get("job_id"), "checked_at": checked_at}}
            if provincial:
                metric_template = dict(arguments["metric_ref"])
                object_template = dict(metric_template["object_ref"])
                object_template.pop("object_id", None)
                metric_template["object_ref"] = object_template
                definition["arguments"] = {"metric_ref": metric_template}
                definition["provincial"] = True
                if source_preferences is not None:
                    definition["source_preferences"] = source_preferences
                definition["sample_parameters"] = sample_parameters
            elif national_provinces:
                definition["sample_parameters"] = sample_parameters
            elif required_parameters is not None:
                if not set(required_parameters).issubset(sample_parameters or {}):
                    raise ValueError("试读缺少必填筛选参数")
                definition["required_parameters"] = required_parameters
                definition["sample_parameters"] = sample_parameters or {}
            elif sample_parameters is not None:
                definition["require_filter_parameters"] = True
                definition["sample_parameters"] = sample_parameters
            ref = receipt_store.save({"definition": definition, "expires_at": checked_at + 1800})
            return platform_response({"validation_ref": ref, "verification": definition["validation"],
                "sample_window": window, "next_action": {"tool": "save_slice_view",
                    "arguments": {"validation_ref": ref}}})
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_validation", str(exc))]))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                          idempotentHint=False, openWorldHint=False))
    async def save_slice_view(tool: str | None = None, arguments: dict | None = None,
                              statistics: list[str] | None = None, time_column: str | None = None,
                              start_time: str | None = None, end_time: str | None = None,
                              name: str | None = None, validation_ref: str | None = None,
                              filter_parameters: dict[str, Literal["string", "integer", "number", "boolean"]] | None = None,
                              sample_parameters: dict | None = None,
                              provincial: bool = False, source_preferences: list[str] | None = None,
                              semantic_view: Literal["substation_jurisdiction"] | None = None,
                              required_parameters: list[str] | None = None) -> Result:
        """授权保存经过实际试读的数据切片。优先提交 validate_slice_view 的验证引用；旧调用形式会先执行同等验证。相同定义复用已有 ID。"""
        if current_grant.get() is not None:
            return slice_access_error()
        from time import time

        if validation_ref is None:
            if tool is None or arguments is None:
                return as_result(result("error", gaps=[gap("invalid_slice_validation", "请提交验证引用或完整切片定义")]))
            checked = await validate_slice_view(
                tool, arguments, statistics, time_column, start_time, end_time, name,
                filter_parameters, sample_parameters, provincial, source_preferences=source_preferences,
                semantic_view=semantic_view, required_parameters=required_parameters)
            packet = response_value(checked)
            validation_ref = (packet.get("data") or {}).get("validation_ref")
            if validation_ref is None:
                return checked
        elif any(value is not None for value in (tool, arguments, statistics, time_column, start_time, end_time,
                                                  filter_parameters, sample_parameters, source_preferences,
                                                  semantic_view, required_parameters)) or provincial:
            return as_result(result("error", gaps=[gap("invalid_slice_validation", "验证引用须单独使用")]))
        try:
            receipt = receipt_store.load(validation_ref)
            definition = receipt["definition"]
            if receipt["expires_at"] <= time() or definition["source_revision"] != slice_source_revision(definition["tool"]):
                raise ValueError("验证已过期或来源已变化，请重新试读")
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_validation", str(exc))]))
        if name is not None:
            definition = {**definition, "name": name}
        ref = slice_views.save(definition)
        (invalid_views / ref).unlink(missing_ok=True)
        example = {"slice_view_id": ref, **definition["sample_window"]}
        if definition.get("verification_status") == "pending_sample":
            return platform_response({"slice_view_id": ref, "verification_status": "pending_sample",
                "next_action": {"tool": "describe_slice_view", "arguments": {"slice_view_id": ref}}})
        if definition.get("schema") == semantic.SCHEMA or definition.get("provincial") or definition.get("require_filter_parameters") or definition["arguments"].get("province_bindings"):
            return platform_response({"slice_view_id": ref, "sample_call": {
                "tool": "run_slice_view",
                "arguments": {**example, "parameters": definition["sample_parameters"]}}})
        return platform_response({"slice_view_id": ref, "analysis_entry": {
            "tool": "describe_slice_view", "arguments": {"slice_view_id": ref}},
            "usage": "分析计划保存引用，按 analysis_entry 发现分析动作。仅需要原始值时执行读取动作。",
            "next_action": {"tool": "run_slice_view", "arguments": example}})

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
            packet = response_value(await get_runtime().call("execute_data_query", {"request": request}))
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
                if definition["source_revision"] != slice_source_revision(definition["tool"]):
                    return as_result(result("unavailable", {"code": "revalidation_required", "changed_fields": ["source_revision"]},
                        gaps=[gap("revalidation_required", "来源绑定已变化")]))
                _, data = await semantic_query(definition["arguments"]["table"], parameters, definition["provenance_binding"], tool=definition["tool"])
                if data["status"] == "revalidation_required":
                    invalid_views.mkdir(parents=True, exist_ok=True)
                    (invalid_views / slice_view_id).touch()
                    return as_result(result("unavailable", {**data, "code": "revalidation_required"},
                                            gaps=[gap("revalidation_required", "关联表结构已变化")]))
                return platform_response(data)
            except ValueError as exc:
                return as_result(result("error", gaps=[gap("invalid_slice_parameters", str(exc))]))
        if page_minutes is not None and (not definition.get("provincial") or page_size is not None):
            return as_result(result("error", gaps=[gap("invalid_slice_page", "分钟分窗只适用于省网时序视图")]))
        if page_size is not None and definition["tool"] != "query_source_records":
            return as_result(result("error", gaps=[gap("invalid_slice_page", "此视图使用原生取数或任务续接")]))
        if definition.get("source_revision"):
            try:
                if definition["source_revision"] != slice_source_revision(definition["tool"]):
                    raise ValueError("视图来源已变化，请从详情重新验证")
            except ValueError as exc:
                return as_result(result("unavailable", gaps=[gap("slice_revalidation_required", str(exc))]))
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
            sources = response_value(await get_runtime().call("discover_metric_sources", {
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
            return platform_response({"stage": "national_measurement_job", "provider_id": "epri-national-dispatch-bus",
                "next_action": {"tool": tool, "arguments": params},
                "workflow": ["prepare_national_measurement_query", "fetch_national_measurements",
                             "get_national_measurement_query", "read_national_measurements"]})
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
                return as_result(result("unavailable", gaps=[gap("slice_revalidation_required", str(exc))]))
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
            response = await get_runtime().call("query_source_records", args)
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
