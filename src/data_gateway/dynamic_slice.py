"""Resolve business requests into bounded reads without persistent views."""
from .derived_trial import metric_window, prepare_national_slice, slice_time_page
from .platform_execution import bounded_map
from epri_national_dispatch_bus.dictionary_rules import prepare_national_dictionary as prepare_national_dictionary


class DynamicSlice:
    def __init__(self, read):
        self.read = read

    async def prepare(self, kind, metric, object_type, names, start, end, sample_seconds=None):
        if kind == "dictionary":
            return {"reads": [{"tool": "find_business_objects", "arguments": {
                "object_type": object_type, "limit": 50, "offset": 0}}], "issues": []}
        window = metric_window(start, end)
        async def resolve(name):
            reads, issues = [], []
            packet = await self.read("find_business_objects", {"object_type": object_type, "name": name})
            data = packet.get("data") or {}
            objects = data.get("objects", [])
            if (packet.get("status") in {"ok", "no_data"} and data.get("next_offset") is None
                    and not data.get("truncated") and not objects and object_type == "grid" and not name.endswith("电网")):
                packet = await self.read("find_business_objects", {"object_type": object_type, "name": name + "电网"})
                objects = (packet.get("data") or {}).get("objects", [])
            data = packet.get("data") or {}
            if (packet.get("status") != "ok" or data.get("next_offset") is not None
                    or data.get("truncated") or len(objects) != 1):
                issues.append({"object": name, "reason": "object_unresolved", "receipt": packet})
                return reads, issues
            packet = await self.read("list_object_metrics", {
                "object_ref": objects[0]["object_ref"], "query": metric, "limit": 50})
            data = packet.get("data") or {}
            options = [(item, option) for item in data.get("metrics", []) for option in item.get("query_options", [])
                       if sample_seconds is None or option.get("sample_seconds") == sample_seconds]
            offset = data.get("next_offset")
            incomplete = packet.get("status") != "ok" or offset is not None or data.get("truncated")
            if incomplete or len(options) != 1:
                issue = {"object": name, "reason": "metric_selection_required", "receipt": packet}
                if offset is not None:
                    issue["next_page"] = {"tool": "list_object_metrics", "arguments": {
                        "object_ref": objects[0]["object_ref"], "query": metric, "limit": 50, "offset": offset}}
                issues.append(issue)
            for item, option in options:
                reads.append({"object": name, "requires_choice": bool(incomplete or len(options) > 1),
                              "metric": item.get("name"), "unit": item.get("unit"),
                              "sample_seconds": option.get("sample_seconds"),
                              "arguments": {"metric_ref": option["metric_ref"], **window}})
            return reads, issues

        resolved = await bounded_map(list(dict.fromkeys(names)), resolve)
        return {"reads": [item for reads, _ in resolved for item in reads],
                "issues": [item for _, issues in resolved for item in issues]}

    async def prepare_national(self, metric, object_type, names, start, end):
        metric_window(start, end)
        reads, issues = [], []
        for name in names:
            packet = await prepare_national_slice(self.read, query=metric, object_type=object_type,
                                                   object_name=name, start_time=start, end_time=end)
            data = packet.get("data") or {}
            actions = (packet.get("provenance") or {}).get("next_actions") or data.get("next_actions", [])
            actions = [action for action in actions if action["tool"] == "discover_national_measurements"]
            if (len(actions) != 1 and object_type in {"grid", "电网"}
                    and not name.endswith("电网")
                    and not (data.get("business_resolution") or {}).get("object")):
                packet = await prepare_national_slice(self.read, query=metric, object_type=object_type,
                                                       object_name=name + "电网", start_time=start, end_time=end)
                data = packet.get("data") or {}
                actions = (packet.get("provenance") or {}).get("next_actions") or data.get("next_actions", [])
                actions = [action for action in actions if action["tool"] == "discover_national_measurements"]
            if len(actions) != 1:
                issues.append({"object": name, "reason": "national_binding_unresolved", "receipt": packet})
                continue
            reads.append({**actions[0], "object": name})
        return {"reads": reads, "issues": issues}

    async def series_page(self, metric_ref, start, end, source_id):
        window, following = slice_time_page(start, end, 30)
        if source_id is None:
            packet = await self.read("discover_metric_sources", {"metric_ref": metric_ref, **window})
            if packet["status"] not in {"ok", "no_data"}:
                return packet
            data = packet.get("data") or {}
            sources = data.get("sources", [])
            args = {"metric_ref": metric_ref, "start_time": start, "end_time": end}
            if not sources:
                empty = {"stage": "empty_window", "page_window": window}
                if following:
                    empty["next_page"] = {"tool": "read_dynamic_series",
                                          "arguments": {**args, "start_time": following}}
                return {**packet, "status": "no_data", "data": empty}
            options = [{"source": item, "action": {"tool": "read_dynamic_series",
                        "arguments": {**args, "source_id": item["source_id"]}}}
                       for item in sources if item.get("source_id") not in (None, "")]
            no_selector = data.get("has_source_column") is False and len(sources) == 1 and not options
            if data.get("truncated") or data.get("next_offset") is not None or len(sources) != 1 or (not options and not no_selector):
                return {**packet, "data": {"stage": "choose_source" if options else "source_unresolved",
                                          "options": options, "window": window,
                                          "unselectable_sources": len(sources) - len(options)}}
            if options:
                source_id = options[0]["action"]["arguments"]["source_id"]
        packet = await self.read("query_object_series", {"metric_ref": metric_ref, "source_id": source_id, **window})
        if packet["status"] in {"ok", "partial", "no_data"}:
            data = {**(packet.get("data") or {}), "page_window": window, "source_id": source_id}
            if following:
                data["next_page"] = {"tool": "read_dynamic_series", "arguments": {
                    "metric_ref": metric_ref, "source_id": source_id, "start_time": following, "end_time": end}}
            packet = {**packet, "data": data}
        return packet


def bus_record_binding(provider_id, table, columns, filters, source, domain):
    """Bind a model-record slice using the provider's own addressing contract."""
    if not table or not columns or len(columns) > 20 or len(columns) != len(set(columns)):
        raise ValueError("请从总线表目录选择表和 1 至 20 个不同字段")
    if any(not isinstance(value, str) for value in filters.values()) or len(filters) > 10:
        raise ValueError("总线模型视图使用最多十个字段与原始字符串编码的等值筛选")
    args = {"table": table, "columns": columns}
    if provider_id == "epri-service-bus":
        if not source or domain:
            raise ValueError("请用 discover_bus_models 选择内网总线来源和已配置表")
        return "query_bus_model_records", {**args, "source": source, "filters": [
            {"field": key, "op": "eq", "value": value} for key, value in filters.items()]}
    if source or domain not in {"container", "generation", "transformation", "transmission", "dc", "distribution"}:
        raise ValueError("请从国调模型目录选择表所属的 model_domain")
    return "query_national_model_records", {**args, "domain": domain, "filters": filters}


def bus_count_request(reader, args, group_by):
    groups = [group_by] if group_by else []
    if reader == "query_national_model_records":
        return "prepare_national_query", {
            "table": args["table"], "domain": args["domain"], "columns": groups, "group_by": groups,
            "filters": [{"field": k, "op": "eq", "value": v} for k, v in args["filters"].items()],
            "aggregates": [{"function": "count", "column": "*", "alias": "ROW_COUNT"}]}
    fields = [f"t.{field}" for field in groups]
    return "prepare_bus_query", {
        "source": args["source"], "tables": {"t": args["table"]},
        "query": {"from": "t", "select": [*fields, {"aggregate": "count", "column": "*", "as": "ROW_COUNT"}],
                  "where": [{"column": "t." + f["field"], "op": "eq", "value": f["value"]}
                            for f in args["filters"]], "group_by": fields}}
