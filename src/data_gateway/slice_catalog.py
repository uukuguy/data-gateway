"""Expose verified views and their independent catalog revision."""
from .contracts import Result, gap, result
from . import semantic_slice_contract as semantic
from .platform_execution import invoke_registered
from .provider_access import current_grant, visible_runtime
from .toolset_runtime import as_result, response_value


def register_catalog(mcp, *, annotations, get_runtime, platform_response, slice_views,
                     invalid_views, slice_source_revision, slice_access_error):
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

    summary_cache = {}

    def directory_stamp(path):
        try:
            stat = path.stat()
            return stat.st_ino, stat.st_mtime_ns, stat.st_ctime_ns
        except FileNotFoundError:
            return None

    def verified_view_summary():
        if current_grant.get() is not None:
            return {"version": "verified-view-summary/1", "total_verified": 0, "coverage_by_entity": []}, None, []
        visible = visible_runtime(get_runtime())
        stamp = (directory_stamp(slice_views.directory), directory_stamp(invalid_views),
                 id(visible), frozenset(visible.published))
        if stamp == summary_cache.get("stamp"):
            try:
                if all(slice_source_revision(tool, include_legacy=True) == old for tool, old in summary_cache["sources"].items()):
                    return summary_cache["summary"]
            except ValueError:
                pass
        revisions = {}
        summary = build_view_summary(visible, revisions)
        summary_cache.update(stamp=stamp, sources=revisions, summary=summary)
        return summary

    def build_view_summary(visible, revisions):
        from collections import Counter
        counts = Counter()
        labels = {}
        total = 0
        published_views = []
        discovery_terms = set()
        for ref, definition in slice_views.list():
            tool = definition.get("tool")
            if tool not in visible.published or not definition.get("validation") or (invalid_views / ref).is_file():
                continue
            try:
                if tool not in revisions:
                    revisions[tool] = slice_source_revision(tool, include_legacy=True)
                if definition.get("source_revision") not in revisions[tool]:
                    continue
            except ValueError:
                revisions[tool] = ()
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
                        revisions[tool] = slice_source_revision(tool, include_legacy=True)
                    except ValueError:
                        revisions[tool] = ()
                if definition.get("source_revision") not in revisions[tool]:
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
        summary["first_validation"] = slice_views.load(slice_view_id, first=True).get("validation")
        if definition.get("source_revision"):
            try:
                current = slice_source_revision(definition["tool"], include_legacy=True)
            except ValueError:
                current = ()
            if definition.get("source_revision") not in current:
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
        return as_result(response_value(await invoke_registered(get_runtime, "execute_data_query", {"request": {
            "table": binding["table"], "columns": groups, "group_by": groups,
            "filters": filters, "aggregates": [{"op": "count", "field": "*", "as": "row_count"}],
            "limit": 1000}})))
