"""Resolve business requests into bounded reads without persistent views."""
from .derived_trial import metric_window, prepare_national_slice, slice_time_page


NATIONAL_DICTIONARY_OBJECTS = {
    "grid": ("container", "SG_CON_PWRGRID_B", ["ID", "NAME", "PARENT_ID", "LEVEL"]),
    "电网": ("container", "SG_CON_PWRGRID_B", ["ID", "NAME", "PARENT_ID", "LEVEL"]),
    "plant": ("container", "SG_CON_PLANT_B", ["ID", "NAME"]),
    "电厂": ("container", "SG_CON_PLANT_B", ["ID", "NAME"]),
    "substation": ("container", "SG_CON_SUBSTATION_B", ["ID", "NAME", "PG_ID", "REGION"]),
    "变电站": ("container", "SG_CON_SUBSTATION_B", ["ID", "NAME", "PG_ID", "REGION"]),
    "section": ("container", "SG_CON_SECTION_B", ["ID", "NAME"]),
    "断面": ("container", "SG_CON_SECTION_B", ["ID", "NAME"]),
    "dc": ("container", "SG_CON_HVDCSYS_B", ["ID", "NAME"]),
    "直流系统": ("container", "SG_CON_HVDCSYS_B", ["ID", "NAME"]),
    "converter": ("container", "SG_CON_CONVERTER_B", ["ID", "NAME"]),
    "换流器": ("container", "SG_CON_CONVERTER_B", ["ID", "NAME"]),
    "generator": ("generation", "SG_DEV_GENERATOR_B", ["ID", "NAME"]),
    "发电机": ("generation", "SG_DEV_GENERATOR_B", ["ID", "NAME"]),
    "line": ("transmission", "SG_DEV_ACLINE_B", ["ID", "NAME"]),
    "交流线路": ("transmission", "SG_DEV_ACLINE_B", ["ID", "NAME"]),
    "busbar": ("transformation", "SG_DEV_BUSBAR_B", ["ID", "NAME"]),
    "母线": ("transformation", "SG_DEV_BUSBAR_B", ["ID", "NAME"]),
    "winding": ("transformation", "SG_DEV_TRANSFMWD_B", ["ID", "NAME"]),
    "变压器绕组": ("transformation", "SG_DEV_TRANSFMWD_B", ["ID", "NAME"]),
}


def prepare_national_dictionary(object_type, province_only=False):
    if object_type not in NATIONAL_DICTIONARY_OBJECTS:
        raise ValueError("请选择受支持的国调对象类型")
    domain, table, columns = NATIONAL_DICTIONARY_OBJECTS[object_type]
    if province_only and table != "SG_CON_PWRGRID_B":
        raise ValueError("省级电网清单需要电网对象目录")
    arguments = {"domain": domain, "table": table, "columns": columns, "page_index": 1, "page_size": 100}
    if province_only:
        arguments["filters"] = {"LEVEL": "1003"}
    return {"reads": [{"tool": "query_national_model_records", "arguments": arguments}], "issues": []}


class DynamicSlice:
    def __init__(self, read):
        self.read = read

    async def prepare(self, kind, metric, object_type, names, start, end, sample_seconds=None):
        if kind == "dictionary":
            return {"reads": [{"tool": "find_business_objects", "arguments": {
                "object_type": object_type, "limit": 50, "offset": 0}}], "issues": []}
        window = metric_window(start, end)
        reads, issues = [], []
        for name in names:
            packet = await self.read("find_business_objects", {"object_type": object_type, "name": name})
            data = packet.get("data") or {}
            objects = data.get("objects", [])
            if not objects and object_type == "grid" and not name.endswith("电网"):
                packet = await self.read("find_business_objects", {"object_type": object_type, "name": name + "电网"})
                objects = (packet.get("data") or {}).get("objects", [])
            if len(objects) != 1:
                issues.append({"object": name, "reason": "object_unresolved", "receipt": packet})
                continue
            packet = await self.read("list_object_metrics", {
                "object_ref": objects[0]["object_ref"], "query": metric, "limit": 50})
            data = packet.get("data") or {}
            options = [(item, option) for item in data.get("metrics", []) for option in item.get("query_options", [])
                       if sample_seconds is None or option.get("sample_seconds") == sample_seconds]
            if len(options) != 1:
                issues.append({"object": name, "reason": "metric_selection_required", "receipt": packet})
            for item, option in options:
                reads.append({"object": name, "requires_choice": len(options) > 1,
                              "metric": item.get("name"), "unit": item.get("unit"),
                              "sample_seconds": option.get("sample_seconds"),
                              "arguments": {"metric_ref": option["metric_ref"], **window}})
        return {"reads": reads, "issues": issues}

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
            if packet["status"] not in {"ok", "partial"}:
                return packet
            sources = (packet.get("data") or {}).get("sources", [])
            args = {"metric_ref": metric_ref, "start_time": start, "end_time": end}
            options = [{"source": item, "action": {"tool": "read_dynamic_series",
                        "arguments": {**args, "source_id": item["source_id"]}}}
                       for item in sources if item.get("source_id") is not None]
            if len(sources) != 1 or len(options) != 1:
                return {"status": "ok", "data": {"stage": "choose_source" if options else "source_unresolved",
                                                "options": options, "window": window}}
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
