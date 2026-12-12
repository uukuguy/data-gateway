"""Task-local slice planning, scoped references and bounded reads."""
from time import time
from typing import Literal
from .contracts import Result, gap, result
from .dynamic_slice import DynamicSlice, bus_count_request, bus_record_binding, prepare_national_dictionary
from .slice_store import TemporarySlices
from .platform_execution import invoke_registered
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_dynamic_tools(mcp, *, gateway, state_dir, annotations, get_runtime, platform_response,
                           slice_source_revision):
    dynamic_plans = TemporarySlices(state_dir / "dynamic-slice-plans")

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
        return response_value(await invoke_registered(get_runtime, name, args))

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

    return dynamic_read
