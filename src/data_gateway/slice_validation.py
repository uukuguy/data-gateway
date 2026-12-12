"""Validate bounded samples and publish immutable validation history."""
from time import time
from typing import Literal
from mcp.types import ToolAnnotations
from .contracts import Result, gap, result
from . import semantic_slice_contract as semantic
from .derived_trial import bind_slice_parameters, bind_slice_window, metric_window, national_measurement_arguments, national_record_arguments
from .platform_execution import invoke_registered
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_validation(mcp, *, get_runtime, platform_response, slice_views, invalid_views, receipt_store,
                        slice_source_revision, slice_access_error, semantic_query, provincial_arguments,
                        read_provincial_slice, preview_derived_source):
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
                if sample.get("status") in {"partial", "error", "unavailable"}:
                    return as_result(result(sample["status"], sample, gaps=[
                        gap(sample["reason"], "来源暂时无法完成验证", request_id=sample.get("request_id"))]))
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
                catalog = response_value(await invoke_registered(get_runtime, "list_object_metrics", {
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
                prepared = response_value(await invoke_registered(get_runtime, tool, {**params, "max_source_calls": 2}))
                job_id = (prepared.get("data") or {}).get("job_id")
                if not job_id:
                    return as_result(prepared)
                cap = {"max_calls": 2} if key == "points" else {"max_pages": 2}
                advanced = response_value(await invoke_registered(get_runtime, advance, {"job_id": job_id, **cap}))
                if advanced["status"] not in {"ok", "partial"}:
                    return as_result(advanced)
                preview = response_value(await invoke_registered(get_runtime, read, {"job_id": job_id, "limit": 20}))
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
                found = response_value(await invoke_registered(get_runtime, "discover_metric_sources", discovery))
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
        try:
            ref = slice_views.save(definition, invalidations=invalid_views)
        except ValueError as exc:
            return as_result(result("error", gaps=[gap("invalid_slice_validation", str(exc))]))
        saved = {"slice_view_id": ref, "validation": definition.get("validation")}
        example = {"slice_view_id": ref, **definition["sample_window"]}
        if definition.get("verification_status") == "pending_sample":
            return platform_response({"slice_view_id": ref, "verification_status": "pending_sample",
                "next_action": {"tool": "describe_slice_view", "arguments": {"slice_view_id": ref}}})
        if definition.get("schema") == semantic.SCHEMA or definition.get("provincial") or definition.get("require_filter_parameters") or definition["arguments"].get("province_bindings"):
            return platform_response({**saved, "sample_call": {
                "tool": "run_slice_view",
                "arguments": {**example, "parameters": definition["sample_parameters"]}}})
        return platform_response({**saved, "analysis_entry": {
            "tool": "describe_slice_view", "arguments": {"slice_view_id": ref}},
            "usage": "分析计划保存引用，按 analysis_entry 发现分析动作。仅需要原始值时执行读取动作。",
            "next_action": {"tool": "run_slice_view", "arguments": example}})
