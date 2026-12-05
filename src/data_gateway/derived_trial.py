"""Bound a source preview independently of any business semantic registry."""
from collections import Counter
from decimal import Decimal, InvalidOperation, localcontext


SLICE_VIEW_GUIDANCE = (
    "记录分析用 prepare_dynamic_slice 构建临时记录视图，再用 analyze_dynamic_slice 引用 plan_ref 聚合，需明细时用 read_dynamic_records。总线记录选择实际 provider_id、已发现的 bus_source 或 model_domain，按本源回执推进分析任务。需要跨任务复用时才保存。临时取数先用 prepare_dynamic_slice，再执行回执动作。数据库时序读取和续页使用 read_dynamic_series。"
    "用户说要清单或对象指标时序时，若需要可复用切片，先用 list_slice_views 检索少量已验证视图，"
    "选中后用 describe_slice_view 取得参数契约，保存 slice_view_id 作为分析输入。按 analysis_actions 调用 summarize_slice_view 直接统计，仅需明细时执行 run_slice_view。"
    "没有合适视图时可直接一次性取数，或用 prepare_slice_view 探索并构建草案；preview_derived_source 可直接预览已确认的来源切片。"
    "要建跨省复用的时序视图，向 prepare_slice_view 传 provincial=true，先确认指标口径，再选一个省网和短窗试读。"
    "按返回的业务选项处理来源差异，无需用户输入原生 ID。获授权后，用 validate_slice_view 试读或检查定义，将返回的引用直接交给 save_slice_view。"
    "视图按当前来源重新取数；样本时间仅为验证证据。工具名以客户端发现结果为准。"
)
SLICE_TOOL_NAMES = frozenset({
    "prepare_dynamic_slice", "read_dynamic_series", "analyze_dynamic_slice", "read_dynamic_records",
    "list_slice_views", "describe_slice_view", "summarize_slice_view", "prepare_slice_view", "preview_derived_source",
    "validate_slice_view", "save_slice_view", "run_slice_view",
})


def slice_usage(name, visible):
    """Expose the shared builder guide only where its tools are published."""
    if name not in SLICE_TOOL_NAMES or not SLICE_TOOL_NAMES <= visible:
        return None
    guide = {"version": "slice-view-construction/1", "tool": "prepare_slice_view", "section": "usage"}
    if name != guide["tool"]:
        return {"guide": guide}
    return {
        "guide": guide,
        "stages": {
            "discuss": "根据用户目标自行选择来源、列和范围。执行分析时先构建任务内引用。",
            "dynamic": "从业务词发现来源，按字段说明的 dynamic_analysis 构建视图。把 plan_ref 传给 actions.count 或按需执行 actions.read。",
            "reuse": "需要后续复用时，执行回执中的 prepare_reuse，沿验证回执保存定义，记录返回的 slice_view_id。",
            "prepare": "按业务对象、指标和来源选择定义。省网时序传 provincial=true。",
            "check": "省网 check_only 核对对象、映射和当前环境，允许保存为待试读。",
            "sample": "短窗取数并返回有期限的 validation_ref。样本只证明该对象、时段及来源。",
            "save": "经用户授权，将 validation_ref 单独交给 save_slice_view，可重复提交。",
            "run": "按详情的参数和当前授权取数。空结果、未声明、歧义、超时和不可访问须分别解释。",
        },
        "shapes": {
            "records": {"row": "一条来源记录。字段语义从已授权来源目录获取。",
                        "fixed": ["来源表", "输出列", "固定筛选"],
                        "variable": ["已声明筛选", "声明后可填写的时间范围", "记录页大小"],
                        "limits": "续页需要稳定排序。旧定义的可选参数省略时可能扩大范围。"},
            **({"provincial_series": {"row": "一个对象、指标、来源和时点的原生量测。单位与粒度从已选映射读取。",
                                  "fixed": ["指标口径", "粒度映射"],
                                  "required": ["province_ref", "start_time", "end_time"],
                                  "resolved": ["对象映射", "当前范围的可用来源"],
                                  "paging": "page_minutes 以 1 至 60 分钟分窗。续页固定首窗选定来源，按 next_page 调用。",
                                  "decision": "无已确认策略且有多个来源时返回候选。可保存用户确认的来源顺序。归属未知保持未知。",
                                  "limits": "样本不证明其他省网或窗口的覆盖。禁止自行合并或把缺测填为零。"},
                "bound_series": {"fixed": ["对象", "指标及来源绑定"], "variable": ["时间范围"]}}
               if "query_object_series" in visible and "get_business_object" in visible else {}),
            **({"national_tasks": {"variable": ["定义声明的筛选与窗口"],
                                    "limits": "使用当前已发布国调原生任务，按任务回执续取。",
                                    "province_series": "确认各省对象、指标及来源绑定后可保存同一视图，运行必填 parameters.province。只有已登记省网可用。"}}
              if "prepare_national_query" in visible or "prepare_national_measurement_query" in visible else {}),
        },
        "invalidation": "按实例、授权视图、publication_revision 和 tool_contract_revision 复用。对象和来源按当前连接重新解析。",
    }


async def preview_source_slice(read, tool, arguments):
    if tool == "query_source_records":
        size_key, page_key, first_page = "limit", "offset", 0
    elif tool in {"query_national_model_records", "query_bus_model_records"}:
        size_key, page_key, first_page = "page_size", "page_index", 1
    else:
        raise ValueError("Unsupported preview source tool")

    params = dict(arguments)
    size = params.setdefault(size_key, 20)
    page = params.get(page_key, first_page)
    if type(size) is not int or not 1 <= size <= 100:
        raise ValueError(f"{size_key} must be an integer between 1 and 100")
    if type(page) is not int or page != first_page:
        raise ValueError(f"{page_key} must select the first page")
    columns = params.get("columns")
    if not isinstance(columns, list) or not 1 <= len(columns) <= 20:
        raise ValueError("Select between 1 and 20 source columns explicitly")
    return await read(tool, params)

def numeric_cell(cell):
    try:
        value = Decimal(str(cell))
    except InvalidOperation:
        return None
    if not value.is_finite() or (value and abs(value.adjusted()) > 300):
        return None
    return value


def summarize_slice(rows, columns):
    """Summarize numeric cells in returned rows, retaining missing and invalid counts."""
    statistics = {}
    for column in columns:
        values = []
        missing = invalid = 0
        for row in rows:
            cell = row.get(column)
            if cell is None:
                missing += 1
                continue
            value = numeric_cell(cell)
            if value is None:
                invalid += 1
                continue
            values.append(value)

        summary = dict(valid=len(values), missing=missing, invalid=invalid,
                       sum=None, min=None, max=None, mean=None)
        if values:
            with localcontext() as context:
                context.prec = 34
                total = sum(values, Decimal(0))
                summary.update(sum=str(total), min=str(min(values)),
                               max=str(max(values)), mean=str(total / len(values)))
        statistics[column] = summary
    return statistics


def profile_slice_values(rows, columns, numeric_columns=()):
    """Report observed frequencies and nearest-rank quantiles for returned rows."""
    profiles = {}
    for column in columns:
        cells = [row.get(column) for row in rows]
        nonnull = [cell for cell in cells if cell is not None]
        profile = {"null_count": len(cells) - len(nonnull)}
        if column in numeric_columns:
            numbers = sorted(number for cell in nonnull if (number := numeric_cell(cell)) is not None)
            profile.update(valid_numeric_count=len(numbers), invalid_numeric_count=len(nonnull) - len(numbers))
            profile["quantiles"] = {
                "min": str(numbers[0]), "max": str(numbers[-1]),
                **{f"p{p}": str(numbers[(p * len(numbers) + 99) // 100 - 1])
                   for p in (25, 50, 75, 95)},
            } if numbers else {}
        else:
            counts = Counter(nonnull)
            profile.update(distinct_count=len(counts),
                           top_values=[{"value": value, "count": count} for value, count in counts.most_common(8)])
        profiles[column] = profile
    return profiles


class SliceViews:
    """Persist immutable slice definitions within the gateway instance."""

    def __init__(self, directory):
        self.directory = directory

    def save(self, definition):
        import json
        from uuid import NAMESPACE_URL, uuid5

        from .metadata import atomic_write

        identity = {key: value for key, value in definition.items()
                    if key not in {"name", "sample_window", "sample_parameters", "validation", "validated_at"}}
        ref = uuid5(NAMESPACE_URL, json.dumps(identity, sort_keys=True, ensure_ascii=False)).hex
        path = self.directory / f"{ref}.json"
        if not path.exists():
            atomic_write(path, json.dumps(definition, ensure_ascii=False))
        return ref

    def load(self, ref):
        import json
        from uuid import UUID

        if UUID(ref).hex != ref:
            raise ValueError("Invalid slice view reference")
        try:
            return json.loads((self.directory / f"{ref}.json").read_text(encoding="utf-8"))
        except FileNotFoundError:
            raise ValueError("Unknown slice view reference") from None

    def list(self):
        for path in sorted(self.directory.glob("*.json")):
            yield path.stem, self.load(path.stem)


def bind_slice_window(arguments, time_column, start_time, end_time):
    """Bind the half-open source window without mutating the saved definition."""
    from datetime import datetime

    if not time_column or not start_time or not end_time:
        raise ValueError("A time column and both window endpoints are required")
    try:
        ordered = datetime.fromisoformat(start_time) < datetime.fromisoformat(end_time)
    except (ValueError, TypeError):
        raise ValueError("Use comparable ISO timestamps in the source time convention") from None
    if not ordered:
        raise ValueError("start_time must precede end_time")
    return {**arguments, "filters": {
        **(arguments.get("filters") or {}),
        time_column: {"op": "range", "value": [start_time, end_time]},
    }}


async def explore_dictionary_classifications(dictionary, value, read):
    """Follow source-declared dictionary keys back to fields that use them."""
    schema, separator, name = dictionary.partition(".")
    if not separator or not name.upper().startswith("SG_DIC_"):
        raise ValueError("Select a qualified dictionary table from the source catalog")
    bindings = schema + ".SG_META_PROPERTY_DIC"
    links = await read(bindings, ["TABLE_NAME", "PROPERTY_NAME", "DIC_CODE", "DIC_NAME"],
                       {"DIC_TABLE_NAME": name})
    if links is None:
        return None

    labels = {}
    candidates = []
    for link in links:
        code, label = link["DIC_CODE"], link["DIC_NAME"]
        if not code or not label or code == label:
            continue
        pair = (code, label)
        if pair not in labels:
            labels[pair] = await read(dictionary, [code, label], {label: value})
        rows = labels[pair]
        if rows is None:
            continue
        for row in rows:
            if row.get(code) is None:
                continue
            field = link["PROPERTY_NAME"]
            candidates.append({
                "table_ref": schema + "." + link["TABLE_NAME"],
                "role": "classified_source",
                "filters": {field: row[code]},
                "classification": {"dictionary": dictionary, "binding_table": bindings,
                                   "field": field, "value": row},
            })
    return candidates

def metric_window(start_time, end_time):
    from datetime import datetime

    try:
        start, end = datetime.fromisoformat(start_time), datetime.fromisoformat(end_time)
        valid = start.utcoffset() is not None and end.utcoffset() is not None and start < end
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("Provide start_time and end_time with timezone and start before end")
    return {"start_time": start_time, "end_time": end_time}


async def prepare_metric_slice(source, action, *, object_type, object_name, object_ref, metric_query,
                               metric_ref, start_time, end_time, offset, source_id=None, source_selected=False, name=None):
    """Guide selection of an object, source metric definition and covered window."""
    from .contracts import result

    window = {"start_time": start_time, "end_time": end_time}
    if metric_ref is not None:
        window = metric_window(start_time, end_time)
        if source_selected or source_id is not None:
            binding = {"metric_ref": metric_ref, "source_id": source_id}
            packet = await source("query_object_series", {**binding, **window})
            if packet["status"] not in {"ok", "partial"}:
                return packet
            data = packet.get("data") or {}
            points = data.get("points") or []
            distribution = profile_slice_values(
                [{"value": point.get("value") if point.get("valid", True) else None} for point in points],
                ["value"], numeric_columns={"value"})
            return {**packet, "data": {**data, "stage": "metric_slice",
                "value_profile": {"scope": "returned_points", "point_count": len(points),
                                  "columns": distribution}, "next_action": ({
                "tool": "validate_slice_view", "arguments": {"tool": "query_object_series",
                    "arguments": binding, **window, "name": name},
            } if data.get("points") else None)}}
        packet = await source("discover_metric_sources", {"metric_ref": metric_ref, **window})
        if packet["status"] not in {"ok", "partial"}:
            return packet
        data = packet.get("data") or {}
        sources = data.get("sources", [])
        return {**packet, "data": {**data, "stage": "choose_metric_source", "metric_ref": metric_ref,
            "next_actions": [action(metric_ref=metric_ref, **window, source_id=item["source_id"],
                                    source_selected=True) for item in sources]}}

    if object_ref is not None:
        parameters = {"object_ref": object_ref, "metric_query": metric_query, **window}
        packet = await source("list_object_metrics", {
            "object_ref": object_ref, "query": metric_query or "", "limit": 8, "offset": offset,
        })
        if packet["status"] not in {"ok", "partial"}:
            return packet
        data = packet.get("data") or {}
        choices = [action(metric_ref=option["metric_ref"], **window)
                   for item in data.get("metrics", []) for option in item.get("query_options", [])]
        return {**packet, "data": {**data, "stage": "choose_metric_definition", "next_actions": choices,
            "next_page": action(**parameters, offset=data["next_offset"])
                         if data.get("next_offset") is not None else None}}

    if not object_type or not object_name:
        return result("ok", {"stage": "specify_object", "required_inputs": ["object_type", "object_name"],
                             "instruction": "填写业务对象类型和对象名称或名称片段。"})
    packet = await source("find_business_objects", {
        "object_type": object_type, "query": object_name, "limit": 8, "offset": offset,
    })
    if packet["status"] not in {"ok", "partial"}:
        return packet
    data = packet.get("data") or {}
    return {**packet, "data": {**data, "stage": "choose_object",
        "next_actions": [action(object_ref=item["object_ref"], metric_query=metric_query, **window)
                         for item in data.get("objects", [])],
        "next_page": action(object_type=object_type, object_name=object_name, metric_query=metric_query,
                            **window, offset=data["next_offset"])
                     if data.get("next_offset") is not None else None}}


NATIONAL_PROVIDER = "epri-national-dispatch-bus"
NATIONAL_OBJECT_TYPES = {
    "grid": "电网", "plant": "电厂", "substation": "变电站", "section": "断面",
    "dc": "直流系统", "converter": "换流器", "generator": "发电机",
    "line": "交流线路", "busbar": "母线", "winding": "变压器绕组",
}


async def prepare_national_slice(read, *, query, object_type=None, object_name=None,
                                 start_time=None, end_time=None, business_scope=None,
                                 sample_minutes=1, table=None, columns=None, filters=None,
                                 model_domain=None):
    """Resolve a national-bus slice through its published native operations."""
    if table is not None:
        if columns is None:
            return await read("search_national_directory", {"kind": "fields", "table": table, "limit": 20})
        if model_domain is None:
            raise ValueError("Select the model_domain declared for this national model table")
        return await preview_source_slice(read, "query_national_model_records", {
            "domain": model_domain, "table": table, "columns": columns, "filters": filters,
        })
    if object_type is None and object_name is None and start_time is None and end_time is None:
        return await read("search_national_directory", {"kind": "tables", "query": query, "limit": 8})
    params = {"business_goal": query, "object_type": NATIONAL_OBJECT_TYPES.get(object_type, object_type),
              "object_name": object_name, "business_scope": business_scope, "sample_minutes": sample_minutes}
    if start_time is not None or end_time is not None:
        params.update(metric_window(start_time, end_time))
    return await read("discover_national_bus", {key: value for key, value in params.items() if value is not None})


def national_measurement_arguments(arguments, start_time, end_time):
    required = {"method", "object_ids", "metric_id", "data_source_id"}
    if not required <= arguments.keys() or arguments.keys() - (required | {"sample_minutes", "max_source_calls"}):
        raise ValueError("Use the native national measurement binding and supply the time window separately")
    window = metric_window(start_time, end_time)
    from datetime import datetime

    if any(value.second or value.microsecond for value in map(datetime.fromisoformat, window.values())):
        raise ValueError("National measurements require minute-aligned endpoints")
    return {**arguments, **window}


def national_record_arguments(arguments, time_column, start_time, end_time):
    """Translate a requested window into the native structured-query conditions."""
    if not time_column:
        if start_time is not None or end_time is not None:
            raise ValueError("Choose the source date or timestamp field for this national table")
        return arguments
    from datetime import datetime
    from zoneinfo import ZoneInfo

    window = metric_window(start_time, end_time)
    zone = ZoneInfo("Asia/Shanghai")
    start, end = (datetime.fromisoformat(value).astimezone(zone).replace(tzinfo=None).isoformat(sep=" ")
                  for value in window.values())
    filters = arguments.get("filters") or []
    if any(item.get("field") == time_column for item in filters):
        raise ValueError("Use the time window arguments for the selected time column")
    return {**arguments, "filters": [*filters, {"field": time_column, "op": "gte", "value": start},
                                    {"field": time_column, "op": "lt", "value": end}]}


def bind_slice_parameters(tool, arguments, declared, supplied):
    """Apply declared equality parameters without replacing fixed constraints."""
    rules = {"string": (str,), "integer": (int,), "number": (int, float), "boolean": (bool,)}
    bound = {}
    for name, value in supplied.items():
        expected = rules.get(declared.get(name), ())
        if type(value) not in expected:
            raise ValueError(f"Undeclared parameter or invalid type: {name}")
        if type(value) is float and numeric_cell(value) is None:
            raise ValueError(f"Non-finite or out-of-range parameter: {name}")
        bound[name] = value
    if tool == "prepare_national_query":
        return {**arguments, "filters": [*(arguments.get("filters") or []),
            *({"field": name, "op": "eq", "value": value} for name, value in bound.items())]}
    if tool == "query_national_model_records":
        bound = {name: str(value) for name, value in bound.items()}
    return {**arguments, "filters": {**(arguments.get("filters") or {}), **bound}}


def bind_provincial_metric(metric_ref, province_ref, attributes):
    """Bind a discovered metric mapping to a verified provincial grid."""
    if not isinstance(province_ref, dict) or set(province_ref) != {"source_instance", "object_type", "object_id"}:
        raise ValueError("请选择目录返回的完整省网引用")
    template = metric_ref.get("object_ref") or {}
    if (template.get("object_type") != "grid" or province_ref["object_type"] != "grid"
            or province_ref["source_instance"] != template.get("source_instance")
            or str(attributes.get("LEVEL")) != "1003"):
        raise ValueError("请选择当前来源中的省级电网")
    return {**metric_ref, "object_ref": province_ref}


def choose_preferred_slice_source(preferences, available):
    """Choose only from the user's ordered, explicitly accepted source IDs."""
    if (not isinstance(preferences, list) or not 1 <= len(preferences) <= 8
            or any(not isinstance(item, str) or not item.strip() for item in preferences)
            or len(set(preferences)) != len(preferences)):
        raise ValueError("来源优先顺序须包含 1 至 8 个不同的目录来源引用")
    source_ids = {item["source_id"] for item in available}
    return next((source for source in preferences if source in source_ids), None)


def slice_time_page(start_time, end_time, minutes):
    """Partition a requested series window without repeating boundary points."""
    from datetime import datetime, timedelta

    metric_window(start_time, end_time)
    if type(minutes) is not int or not 1 <= minutes <= 60:
        raise ValueError("时序分页窗口须为 1 至 60 分钟")
    start, end = datetime.fromisoformat(start_time), datetime.fromisoformat(end_time)
    middle = start + timedelta(minutes=minutes)
    if middle >= end:
        return {"start_time": start_time, "end_time": end_time}, None
    boundary = middle.isoformat()
    return {"start_time": start_time, "end_time": boundary}, boundary


def bind_national_province(definition, province):
    """Resolve a province against an explicitly confirmed national binding."""
    binding = definition["province_bindings"].get(province)
    if binding is None:
        raise ValueError("该省网没有已确认的国调对象及指标来源绑定")
    return {"method": definition["method"], "sample_minutes": definition.get("sample_minutes", 1),
            "object_ids": [binding["object_id"]], "metric_id": binding["metric_id"],
            "data_source_id": binding["data_source_id"]}


def slice_window_contract(view_id, definition):
    """Publish the window syntax and operation selector for this saved view."""
    from .progressive_discovery import fingerprint

    tool = definition["tool"]
    ordered = bool(definition.get("time_column") or
                   tool in {"query_object_series", "prepare_national_measurement_query"})
    offset = tool in {"query_object_series", "prepare_national_measurement_query"} or (
        tool == "prepare_national_query" and ordered)
    syntax = "none"
    fields = {}
    if ordered:
        field = {"type": "string"}
        syntax = "source_local_or_offset"
        if offset:
            syntax = "offset_required"
            seconds = r"(?::[0-5][0-9](?:[.,][0-9]+)?)?"
            if tool == "prepare_national_measurement_query":
                syntax = "minute_aligned_offset_required"
                seconds = r"(?::00(?:[.,]0+)?)?"
            field["pattern"] = (
                r"^[0-9]{4}-(?:0[1-9]|1[0-2])-(?:0[1-9]|[12][0-9]|3[01])[T ]"
                r"(?:[01][0-9]|2[0-3]):[0-5][0-9]" + seconds
                + r"(?:Z|[+-](?:[01][0-9]|2[0-3]):?[0-5][0-9])$"
            )
        fields = {"start_time": dict(field), "end_time": dict(field)}
    continuation = None
    if tool == "query_source_records" or definition.get("provincial"):
        continuation = {"type": "object", "additionalProperties": False,
                        "required": ["slice_view_id", "page_ref"],
                        "properties": {"slice_view_id": {"const": view_id}, "page_ref": {"type": "string"}}}
    contract = {"version": "slice-view-window/1", "operation": "run_slice_view",
                "selector": {"parameter": "slice_view_id", "value": view_id},
                "syntax": syntax, "window_schema": {"type": "object", "properties": fields,
                    "required": list(fields)},
                "order": {"rule": "start_before_end", "enforced_by": "gateway"} if ordered else None,
                "interval": "[start,end)" if ordered else None,
                "continuation_schema": continuation,
                "applies_to_page_ref": False}
    return {**contract, "revision": fingerprint(contract)}
