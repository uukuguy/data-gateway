"""Translate national source discovery into validation and sample actions."""
from .derived_trial import (
    NATIONAL_PROVIDER, metric_window, national_record_arguments,
    prepare_national_slice, profile_slice_values,
)
from .toolset_runtime import as_result


async def prepare_national_view(
    source, action, platform_response, *, visible, query, table, columns, filters, time_column,
    start_time, end_time, dictionary, dictionary_value, dictionary_query, object_type,
    object_name, metric_query, explore_values, numeric_columns, business_scope, sample_minutes,
    model_domain, national_measurement, national_record_filters, national_province_bindings, sample_province,
):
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
            arguments = {key: value for key, value in target["arguments"].items()
                         if key in {"method", "object_ids", "metric_id", "data_source_id", "sample_minutes", "max_source_calls"}}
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
