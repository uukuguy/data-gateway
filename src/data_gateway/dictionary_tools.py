"""Read-only navigation of the standard declarations snapshot."""

import asyncio
from contextlib import closing
from datetime import datetime, timedelta
import re
from zoneinfo import ZoneInfo
import json
from pathlib import Path
import sqlite3

from .contracts import Result, gap, result
from .dictionary_types import compare_type
from .dictionary_preflight import national_preflight, preflight_route
from .toolset_runtime import as_result, response_value


def standard_entry(database, row):
    entry = dict(row)
    entry["attributes"] = json.loads(entry["attributes"])
    relations = []
    for item in database.execute(
        "SELECT kind,target,target_column FROM relations "
        "WHERE source=? AND table_number=? AND row_number=? ORDER BY kind,target,target_column",
        (entry["source"], entry["table_number"], entry["row_number"]),
    ):
        relation = dict(item)
        kind, target, column = item
        if kind == "object_type":
            search = {"kind": "object_type", "query": target}
        elif kind == "enum_reference":
            search = {"kind": "enum_value", "scope": target}
        else:
            search = {"kind": "field", "scope": target}
            if column:
                search["query"] = column
        relation["search"] = search
        if kind == "object_type":
            predicate = "kind = 'object_type' AND code = ?"
            params = (target,)
        elif kind == "enum_reference":
            predicate = "kind = 'enum_value' AND scope = ?"
            params = (target,)
        elif column:
            predicate = "kind = 'field' AND scope = ? AND code = ?"
            params = (target, column)
        else:
            predicate = "kind = 'field' AND scope = ?"
            params = (target,)
        exists = database.execute(f"SELECT 1 FROM entries WHERE {predicate} LIMIT 1", params).fetchone()
        relation["target_status"] = "present_in_standard" if exists else "missing_in_standard"
        relations.append(relation)
    entry["relations"] = relations
    child_kind = {"object_type": "table", "table": "field", "enum_table": "enum_value"}.get(entry["kind"])
    if child_kind:
        entry["children_search"] = {"kind": child_kind, "scope": entry["code"], "query": ""}
    return entry


def describe_standard(path, source, table_number, row_number, expected_revision=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        database.row_factory = sqlite3.Row
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if expected_revision is not None and expected_revision != revision:
            return {"revision": revision, "changed": True}
        row = database.execute(
            "SELECT * FROM entries WHERE source=? AND table_number=? AND row_number=?",
            (source, table_number, row_number),
        ).fetchone()
        return {"revision": revision, "evidence_scope": "standard_declaration",
                "entry": standard_entry(database, row) if row is not None else None}


def search_standard(path, query, kind, scope, offset, limit, expected_revision=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        database.row_factory = sqlite3.Row
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if expected_revision is not None and expected_revision != revision:
            return {"revision": revision, "changed": True}
        rows = database.execute("""
            SELECT source, table_number, row_number, kind, scope, code, label, attributes, source_sha256
            FROM entries
            WHERE (? IS NULL OR kind = ?) AND (? IS NULL OR scope = ?)
              AND (instr(lower(code), lower(?)) > 0 OR instr(lower(label), lower(?)) > 0)
            ORDER BY (code = ? COLLATE NOCASE) DESC, (label = ?) DESC,
                     source, table_number, row_number
            LIMIT ? OFFSET ?
        """, (kind, kind, scope, scope, query, query, query, query, limit+1, offset)).fetchall()
        entries = [standard_entry(database, row) for row in rows[:limit]]
    return {
        "revision": revision,
        "evidence_scope": "standard_declaration",
        "rows": entries,
        "next_offset": offset + limit if len(rows) > limit else None,
    }


def search_physical(path, query, schema, table, offset, limit, expected_revision=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        database.row_factory = sqlite3.Row
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if expected_revision is not None and revision != expected_revision:
            return {"revision": revision, "changed": True}
        if database.execute("SELECT 1 FROM physical_schemas WHERE schema=?", (schema,)).fetchone() is None:
            return {"revision": revision, "scope_unavailable": True}
        records = database.execute("""
            SELECT p.schema, p.kind, p.table_name, p.column_name, p.attributes
            FROM physical AS p
            WHERE p.schema = :schema AND (:table IS NULL OR p.table_name = :table)
              AND (instr(lower(coalesce(p.table_name, '')), lower(:query)) > 0
                   OR instr(lower(coalesce(p.column_name, '')), lower(:query)) > 0
                   OR (p.kind = 'metric_declarations' AND (
                       instr(coalesce(json_extract(p.attributes, '$.MEAS_ID'), ''), :query) > 0
                       OR instr(coalesce(json_extract(p.attributes, '$.NAME_CHN'), ''), :query) > 0
                   ))
                   OR (p.kind = 'table_comments' AND
                       instr(lower(json_extract(p.attributes, '$.COMMENTS')), lower(:query)) > 0)
                   OR (p.kind = 'columns' AND EXISTS (
                       SELECT 1 FROM entries AS e
                       WHERE e.kind = 'field' AND e.scope = p.table_name AND e.code = p.column_name
                         AND instr(lower(e.label), lower(:query)) > 0
                   ))
                   OR (p.kind IN ('tables', 'views') AND EXISTS (
                       SELECT 1 FROM entries AS e
                       WHERE e.kind = 'table' AND e.code = p.table_name
                         AND instr(lower(e.label), lower(:query)) > 0
                   )))
            ORDER BY p.table_name, p.kind, p.column_name, p.rowid
            LIMIT :limit OFFSET :offset
        """, {"schema": schema, "table": table, "query": query,
              "limit": limit + 1, "offset": offset}).fetchall()
        rows = []
        for record in records[:limit]:
            entry = dict(record)
            entry["attributes"] = json.loads(entry["attributes"])
            if entry["kind"] == "columns":
                decls = database.execute("""
                    SELECT source, table_number, row_number, source_sha256, label,
                           json_extract(attributes, '$.数据类型') AS declared_type
                    FROM entries WHERE kind='field' AND scope=? AND code=?
                    ORDER BY source, table_number, row_number LIMIT 21
                """, (entry["table_name"], entry["column_name"])).fetchall()
                entry["standard_declarations"] = [
                    {**dict(decl), "type_comparison": compare_type(decl["declared_type"], entry["attributes"])}
                    for decl in decls[:20]
                ]
                entry["standard_declarations_truncated"] = len(decls) > 20
            rows.append(entry)
    return {"revision": revision, "evidence_scope": "dameng_catalog_visibility", "rows": rows,
            "next_offset": offset + limit if len(records) > limit else None}


NATIONAL_PROVIDER = "epri-national-dispatch-bus"
NATIONAL_QUERY = "prepare_national_query"
HISTORICAL_GRID = "SG_CON_PWRGRID_H1_MEA_2026"
METRIC_BINDINGS = (
    ("13052001", "接入电网口径风电电力", ("吉林风电", "风电实际", "接入电网口径风电实际出力", "吉林电网接入电网口径风电实际出力"),
     "grid", HISTORICAL_GRID, "historical_sample_verified", "S06：吉林、浙江 2026 年样本"),
    ("12022026", "调度口径新能源受阻电力", ("新能源受阻电力",),
     "grid", HISTORICAL_GRID, "historical_sample_verified", "local-dev 抽蓄分析：浙江、江苏、山西样本"),
    ("13662006", "火电（燃煤）负载率", ("火电负载率", "燃煤负载率"),
     "grid", HISTORICAL_GRID, "multiple_series_unresolved", "local-dev 抽蓄分析：山西双序列，部分值超过 1"),
    ("00002026", "受阻电力", ("省网受阻电力",),
     "grid", None, "binding_unverified", "指标目录未给出适用表"),
    ("00002026", "断面受阻电力", ("断面受阻电力",),
     "section", "SG_CON_SECTION_B", "declaration_only", "达梦字典声明，时序路径待核验"),
)


def find_metric_bindings(query, visible_tools):
    if NATIONAL_QUERY not in visible_tools:
        return []
    query = query.strip().casefold()
    if not query:
        return []
    terms = query.split()
    rows = []
    for code, label, aliases, scope, table, status, evidence in METRIC_BINDINGS:
        names = (code, label, *aliases)
        if all(any(term in value.casefold() for value in names) for term in terms):
            rows.append({
                "code": code, "label": label, "object_scope": scope, "table": table,
                "status": status, "evidence": evidence,
                "tool": NATIONAL_QUERY if status in {
                    "historical_sample_verified", "multiple_series_unresolved",
                } else None,
                "resolution": {
                    "tool": "resolve_gateway_metric_query",
                    "arguments": {"metric_id": code},
                    "requires": ["object_id", "source_id", "start_time", "end_time"],
                    "metric_field": "MEAS_TYPE",
                    "metric_value": code,
                    "instruction": "固定使用此指标原码生成查询参数；源显示值和物理量分类码不能替换它。",
                } if code in {"13052001", "12022026"} else None,
            })
    return rows


def search_metric_declarations(path, query, route_codes, offset, limit, expected_revision=None,
                               visible_tools=frozenset()):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if expected_revision is not None and expected_revision != revision:
            return {"revision": revision, "changed": True}
        if database.execute("SELECT 1 FROM national_manifest").fetchone() is None:
            return {"scope_unavailable": True, "revision": revision, "rows": []}
        methods, declared_scopes = national_preflight(database)
        query = query.strip().casefold()
        terms = query.split()
        case_codes = None
        if re.fullmatch(r"[sq][0-9]{2}", query):
            case = database.execute(
                "SELECT payload FROM business_evidence WHERE case_id = ?",
                (query.upper(),),
            ).fetchone()
            if case:
                evidence = json.loads(case[0])
                route = evidence.get("route_evidence", "")
                case_codes = sorted(evidence["metric_mentions"], key=route.find)
                route_codes = set(case_codes)
        matches = []
        for page, position, attrs, original in database.execute(
                "SELECT page,position,attributes,source_codes FROM national_entries "
                "WHERE kind='metrics' ORDER BY page,position"):
            row, codes = json.loads(attrs), json.loads(original)
            metric = str(codes.get("MEAS_ID") or row.get("MEAS_ID") or "")
            label = str(row.get("NAME_CHN") or "")
            description = str(row.get("DESCR") or "")
            if metric not in route_codes:
                if case_codes is not None:
                    continue
                if query.isascii() and query.isdecimal():
                    matched = metric == query
                else:
                    names = (metric.casefold(), label.casefold(), description.casefold())
                    matched = all(any(term in name for name in names) for term in terms)
                if not matched:
                    continue
            object_type = codes.get("OBJ_ID") or row.get("OBJ_ID") or None
            table = codes.get("TABLE_NAME_ENG") or row.get("TABLE_NAME_ENG") or None
            gap_reason, action = preflight_route(metric, object_type, table, methods, declared_scopes)
            if "discover_national_measurements" not in visible_tools:
                action = None
            matches.append({
                "metric_id": metric, "label": label, "object_type_code": object_type,
                "declared_table": table, "physical_quantity_code": row.get("MEAS_TYPE"),
                "source_page": page, "source_position": position,
                "binding_status": gap_reason, "native_preflight": action,
                "requested_window_verified": False,
            })
        if case_codes:
            order = {code: position for position, code in enumerate(case_codes)}
            matches.sort(key=lambda row: (
                row["binding_status"] != "source_scope_window_not_verified",
                order[row["metric_id"]],
            ))
    return {
        "revision": revision, "evidence_scope": "national_catalog_declaration",
        "rows": matches[offset:offset + limit],
        "next_offset": offset + limit if len(matches) > offset + limit else None,
    }


def metric_navigation(query, visible_tools):
    query = query.strip()
    if not query:
        return []
    actions = []
    if "search_national_directory" in visible_tools:
        actions.append({
            "tool": "search_national_directory", "arguments": {"kind": "metrics", "query": query},
            "requires": ["object_table"], "requested_window_verified": False,
            "purpose": "compare_source_declarations",
        })
    if "discover_national_bus" in visible_tools and not re.fullmatch(r"[0-9]+", query):
        actions.append({
            "tool": "discover_national_bus", "arguments": {"business_goal": query},
            "requires": ["object_type", "object_name", "start_time", "end_time"],
            "requested_window_verified": False, "purpose": "resolve_business_scope",
        })
    return actions


def metric_dictionary_navigation(query, kind, scope, visible_tools):
    query = query.strip()
    if not query or kind or scope or "search_national_directory" not in visible_tools:
        return []
    return [{
        "tool": "search_gateway_metric_bindings",
        "arguments": {"query": query},
        "purpose": "find_business_case_or_measurement_route",
        "requested_window_verified": False,
    }]


def annual_field_navigation(query, kind, scope, has_rows, visible_tools):
    if (kind != "field" or has_rows or "search_national_directory" not in visible_tools
            or not re.fullmatch(r"SG_[A-Z0-9_]+_20[0-9]{2}", scope or "", re.IGNORECASE)):
        return []
    return [{
        "tool": "search_gateway_national_catalog",
        "arguments": {"kind": "fields", "table": scope, "query": query},
        "purpose": "inspect_exact_partition_fields",
        "requested_window_verified": False,
    }]


def historical_metric_arguments(metric_id, object_id, source_id, start_time, end_time):
    if metric_id not in {"13052001", "12022026"}:
        raise ValueError("No verified wide-table route for this metric")
    if not all(re.fullmatch(r"[0-9]{10}", code) for code in (object_id, source_id)):
        raise ValueError("Explicit grid and data source codes are required")
    start, end = map(datetime.fromisoformat, (start_time, end_time))
    if start.utcoffset() is None or end.utcoffset() is None:
        raise ValueError("The requested timestamps must include time zones")
    china = ZoneInfo("Asia/Shanghai")
    start, end = start.astimezone(china), end.astimezone(china)
    if (start.year != 2026 or end > datetime(2027, 1, 1, tzinfo=china)
            or not timedelta(0) < end - start <= timedelta(days=1)
            or any(t.minute or t.second or t.microsecond for t in (start, end))):
        raise ValueError("Use an hour-aligned window of at most one day in the verified 2026 partition")
    filters = [
        {"field": field, "op": op, "value": value}
        for field, op, value in (
            ("ID", "eq", object_id), ("DATASOURCE_ID", "eq", source_id),
            ("MEAS_TYPE", "eq", metric_id), ("CREATE_TIME", "gte", start.isoformat(sep=" ")[:19]),
            ("CREATE_TIME", "lt", end.isoformat(sep=" ")[:19]),
        )
    ]
    return {"table": HISTORICAL_GRID, "columns": ["ID", "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE",
            *(f"V{minute:02}" for minute in range(60))], "filters": filters,
            "page_size": 200, "max_source_calls": 10}


def find_business_evidence(path, query, metric_codes=()):
    query = query.strip()
    codes = sorted({query, *metric_codes})
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        if re.fullmatch(r"[SQ][0-9]{2}", query.upper()):
            row = database.execute(
                "SELECT payload FROM business_evidence WHERE case_id = ?",
                (query.upper(),),
            ).fetchone()
            return [json.loads(row[0])] if row else []
        rows = database.execute("""
            WITH candidates AS (
                SELECT payload, case_id,
                    length(?) >= 4 AND instr(lower(json_extract(payload, '$.route_evidence')), lower(?)) > 0
                    AS phrase_match
                FROM business_evidence
            )
            SELECT payload FROM candidates
            WHERE phrase_match OR EXISTS (
                SELECT 1 FROM json_each(candidates.payload, '$.metric_mentions')
                WHERE value IN (SELECT value FROM json_each(?))
            )
            ORDER BY phrase_match DESC, case_id LIMIT 20
        """, (query, query, json.dumps(codes)))
        return [json.loads(payload) for (payload,) in rows]


def business_table_navigation(evidence, catalog_tables, revision):
    rows = []
    for case in evidence:
        for table in case.get("table_mentions", ()):
            if table == "SG_META_TABLE" or table.endswith("_"):
                continue
            available = table in catalog_tables
            rows.append({
                "case": case["case"], "table": table,
                "status": "listed_in_catalog_snapshot" if available else "not_listed_in_catalog_snapshot",
                "requested_window_verified": False,
                "navigation": {
                    "tool": "search_gateway_national_catalog",
                    "arguments": {"kind": "fields", "table": table, "expected_revision": revision},
                } if available else None,
            })
    return rows


def catalog_table_names(path, expected_revision):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if revision != expected_revision:
            return None
        return {name for (name,) in database.execute("""
            SELECT COALESCE(NULLIF(json_extract(source_codes, '$.TABLE_NAME_ENG'), ''),
                            json_extract(attributes, '$.TABLE_NAME_ENG'))
            FROM national_entries WHERE kind = 'tables'
        """)}


def search_national(path, query, kind, offset, limit, expected_revision=None, table=None):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        if expected_revision is not None and revision != expected_revision:
            return {"revision": revision, "changed": True}
        manifest = database.execute("SELECT payload FROM national_manifest").fetchone()
        if manifest is None:
            return {"revision": revision, "scope_unavailable": True}
        records = database.execute("""
            SELECT kind, page, position, attributes, source_codes FROM national_entries
            WHERE kind = ?
            AND (? IS NULL OR COALESCE(NULLIF(json_extract(source_codes, '$.TABLE_NAME_ENG'), ''),
                json_extract(attributes, '$.TABLE_NAME_ENG')) = ? COLLATE NOCASE)
            AND (? = '' OR EXISTS (
                SELECT 1 FROM json_each(attributes) WHERE instr(lower(value), lower(?)) > 0
            ) OR EXISTS (
                SELECT 1 FROM json_each(source_codes) WHERE instr(lower(value), lower(?)) > 0
            ))
            ORDER BY page, position LIMIT ? OFFSET ?
        """, (kind, table, table, query, query, query, limit + 1, offset)).fetchall()
    return {
        "revision": revision, "evidence_scope": "national_catalog_visibility",
        "snapshot": json.loads(manifest[0]),
        "rows": [{"kind": k, "page": page, "position": position,
                  "attributes": json.loads(attrs), "source_codes": json.loads(codes)}
                 for k, page, position, attrs, codes in records[:limit]],
        "next_offset": offset + limit if len(records) > limit else None,
    }


def merged_search_pages(pages, limit):
    rows = {}
    hits = []
    for query, page in pages:
        hits.append({"query": query, "returned": len(page["rows"]), "next_offset": page.get("next_offset")})
        for row in page["rows"]:
            rows.setdefault(json.dumps(row, sort_keys=True, ensure_ascii=False), row)
    return {"rows": list(rows.values())[:limit], "query_hits": hits, "truncated": len(rows) > limit}


def register_dictionary_tools(mcp, *, index: Path, annotations, platform_response, get_visible_runtime, dameng_provider=None):
    platform_tools = mcp._tool_manager

    async def batch_search(queries, limit, search):
        if not 1 <= len(queries) <= 8 or any(not word.strip() or len(word) > 128 for word in queries):
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "请输入 1 至 8 个有效关键词。")]))
        pages = []
        for word in dict.fromkeys(queries):
            response = await search(word)
            packet = response_value(response)
            if packet["status"] != "ok":
                return response
            pages.append((word, packet["data"]))
        revisions = {page.get("revision") for _, page in pages}
        if len(revisions) > 1:
            return as_result(result("error", gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        return platform_response({**merged_search_pages(pages, limit), "revision": revisions.pop()})

    @mcp.tool(annotations=annotations)
    async def search_gateway_dictionary(query: str = "", kind: str | None = None,
                                        scope: str | None = None, offset: int = 0,
                                        limit: int = 20, expected_revision: str | None = None,
                                        queries: list[str] | None = None) -> Result:
        """检索标准字典编码、名称和作用域。关系目标可作为下一次检索作用域。查询业务案例或量测路径时，使用返回的 navigation 跳转指标字典。"""
        if queries is not None:
            return await batch_search(queries, limit, lambda word: search_gateway_dictionary(
                word, kind, scope, offset, limit, expected_revision))
        if len(query) > 128 or not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "字典关键词或分页参数超出范围。")]))
        try:
            data = await asyncio.to_thread(search_standard, index, query, kind, scope,
                                           offset, limit, expected_revision)
        except sqlite3.Error:
            return as_result(result("error", gaps=[gap("dictionary_snapshot_unavailable", "字典快照暂不可读。")]))
        if data.get("changed"):
            return as_result(result("error", data, gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        runtime = get_visible_runtime()
        source_tool = "search_national_directory"
        if (source_tool in runtime.published
                and (runtime.tools[source_tool].provider_metadata or {}).get("provider_id") == NATIONAL_PROVIDER):
            navigation = metric_dictionary_navigation(query, kind, scope, {source_tool})
            if offset == 0:
                navigation += annual_field_navigation(query, kind, scope, bool(data["rows"]), {source_tool})
            if navigation:
                data["navigation"] = navigation
        return platform_response(data)

    @mcp.tool(annotations=annotations)
    async def describe_gateway_dictionary_entry(source: str, table_number: int, row_number: int,
                                                expected_revision: str | None = None) -> Result:
        """读取标准字典中指定来源、表号和行号的原始属性及声明关系。关系的 search 参数可直接交给字典检索。"""
        if not source or len(source) > 512 or not 1 <= table_number <= 100000 or not 1 <= row_number <= 100000:
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "来源或表行位置超出范围。")]))
        try:
            data = await asyncio.to_thread(describe_standard, index, source, table_number,
                                           row_number, expected_revision)
        except sqlite3.Error:
            return as_result(result("error", gaps=[gap("dictionary_snapshot_unavailable", "字典快照暂不可读。")]))
        if data.get("changed"):
            return as_result(result("error", data, gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        if data["entry"] is None:
            return as_result(result("error", data, gaps=[gap("dictionary_entry_not_found", "此版本没有指定的表行记录。")]))
        return platform_response(data)

    @mcp.tool(annotations=annotations, meta={"data-gateway/capability": {"semantics": {
        "search_aliases": ["指标字典", "业务指标", "指标原码", "历史宽表", "接入电网口径风电", "新能源受阻电力"],
        "companion_tools": ["resolve_gateway_metric_query"],
    }}})
    async def search_gateway_metric_bindings(query: str, offset: int = 0, limit: int = 20,
                                             expected_revision: str | None = None) -> Result:
        """检索已登记的指标取数路径和口径歧义。历史样本仅验证所述范围，当前窗口需实际查询。"""
        if not query.strip() or len(query) > 128 or not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "关键词或分页超出限制。")]))
        runtime = get_visible_runtime()
        national_tools = {
            name for name in runtime.published
            if (runtime.tools[name].provider_metadata or {}).get("provider_id") == NATIONAL_PROVIDER
        }
        rows = find_metric_bindings(query, national_tools)
        evidence = []
        tables = []
        declarations = {"scope_unavailable": True, "rows": []}
        codes = {row["code"] for row in rows}
        try:
            if "search_national_directory" in national_tools:
                declarations = await asyncio.to_thread(search_metric_declarations, index, query,
                                                       codes, offset, limit, expected_revision, national_tools)
                if declarations.get("changed"):
                    return as_result(result("error", declarations, gaps=[
                        gap("dictionary_revision_changed", "字典版本已更新，请重新检索。"),
                    ]))
            if NATIONAL_QUERY in national_tools:
                codes.update(row["metric_id"] for row in declarations["rows"])
                evidence = await asyncio.to_thread(find_business_evidence, index, query.strip(), codes)
                if evidence and not declarations.get("scope_unavailable"):
                    revision = declarations["revision"]
                    catalog_tables = await asyncio.to_thread(catalog_table_names, index, revision)
                    if catalog_tables is None:
                        return as_result(result("error", gaps=[
                            gap("dictionary_revision_changed", "字典版本已更新，请重新检索。"),
                        ]))
                    tables = business_table_navigation(evidence, catalog_tables, revision)
        except sqlite3.Error:
            return as_result(result("error", gaps=[gap("dictionary_snapshot_unavailable", "字典快照暂不可读。")]))
        return platform_response({"rows": rows, "historical_evidence": evidence,
                                  "structured_tables": tables,
                                  "declarations": declarations,
                                  "navigation": metric_navigation(query, national_tools),
                                  "coverage": "registered_bindings_and_authorized_catalog"})

    @mcp.tool(annotations=annotations)
    async def search_gateway_national_catalog(kind: str, query: str = "", offset: int = 0,
                                             limit: int = 20, expected_revision: str | None = None,
                                             table: str | None = None, queries: list[str] | None = None) -> Result:
        """检索已采集的国调目录快照。kind 支持 types、tables、fields、metrics。字段可按 table 精确限定物理分表。"""
        if queries is not None:
            return await batch_search(queries, limit, lambda word: search_gateway_national_catalog(
                kind, word, offset, limit, expected_revision, table))
        runtime = get_visible_runtime()
        name = "search_national_directory"
        if (name not in runtime.published
                or (runtime.tools[name].provider_metadata or {}).get("provider_id") != NATIONAL_PROVIDER):
            return as_result(result("error", gaps=[gap("dictionary_source_unavailable", "当前会话未开放国调目录。")]))
        invalid_table = table is not None and (
            kind != "fields" or len(table) > 128 or not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", table)
        )
        if (kind not in {"types", "tables", "fields", "metrics"} or len(query) > 128
                or not 1 <= limit <= 100 or not 0 <= offset <= 100000 or invalid_table):
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "字典类型、关键词或分页超出范围。")]))
        try:
            data = await asyncio.to_thread(search_national, index, query, kind, offset, limit,
                                           expected_revision, table)
        except sqlite3.Error:
            return as_result(result("error", gaps=[gap("dictionary_snapshot_unavailable", "字典快照暂不可读。")]))
        if data.get("changed"):
            return as_result(result("error", data, gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        if data.get("scope_unavailable"):
            return as_result(result("error", data, gaps=[gap("dictionary_scope_unavailable", "当前索引没有国调目录快照。")]))
        return platform_response(data)

    @mcp.tool(annotations=annotations)
    async def resolve_gateway_metric_query(metric_id: str, object_id: str, source_id: str,
                                           start_time: str, end_time: str) -> Result:
        """为已验证的国调宽表路径生成取数参数。须指定省网 ID、数据来源、带时区的整小时窗口。返回调用参数，当前窗口覆盖待调用确认。"""
        runtime = get_visible_runtime()
        if (NATIONAL_QUERY not in runtime.published or
                (runtime.tools[NATIONAL_QUERY].provider_metadata or {}).get("provider_id") != NATIONAL_PROVIDER):
            return as_result(result("error", gaps=[gap("dictionary_source_unavailable", "当前会话未开放国调结构化查询。")]))
        try:
            arguments = historical_metric_arguments(metric_id, object_id, source_id, start_time, end_time)
        except (ValueError, OverflowError) as exc:
            return as_result(result("error", gaps=[gap("dictionary_binding_unresolved", str(exc))]))
        return platform_response({"tool": NATIONAL_QUERY, "arguments": arguments,
                                  "evidence_scope": "historical_sample_verified",
                                  "requested_window_verified": False})

    @mcp.tool(annotations=annotations)
    async def resolve_gateway_metadata(queries: list[str], include_dictionary: bool = True,
                                       include_national_catalog: bool = True, include_metric_bindings: bool = True,
                                       include_slice_views: bool = True, limit_per_section: int = 15) -> Result:
        """一次检索本地字典、国调目录快照、指标绑定和已验证切片视图。"""
        if (not 1 <= len(queries) <= 8 or any(not word.strip() or len(word) > 128 for word in queries)
                or not 1 <= limit_per_section <= 50):
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "关键词或分段行数超出限制。")]))
        sections = {}
        actions = []
        searches = {}
        if include_dictionary:
            searches["dictionary"] = (search_gateway_dictionary, "rows")
        if include_national_catalog:
            for kind in ("types", "tables", "fields", "metrics"):
                searches[f"national_catalog_{kind}"] = (
                    lambda **kwargs: search_gateway_national_catalog(kind=kwargs.pop("kind"), **kwargs), "rows")
        if include_metric_bindings:
            searches["metric_bindings"] = (search_gateway_metric_bindings, "rows")
        if include_slice_views:
            tool = platform_tools.get_tool("list_slice_views")
            if tool is not None:
                searches["slice_views"] = (tool.fn, "views")
        for section, (search, row_key) in searches.items():
            pages, gaps = [], []
            options = {"kind": section.removeprefix("national_catalog_")} if section.startswith("national_catalog_") else {}
            for word in dict.fromkeys(queries):
                packet = response_value(await search(query=word, limit=limit_per_section, **options))
                gaps.extend(item for item in packet.get("gaps", []) if item not in gaps)
                data = packet.get("data") or {}
                if packet["status"] == "ok":
                    pages.append((word, {"rows": data[row_key], "next_offset": data.get("next_offset")}))
                    for action in data.get("navigation", []):
                        if action not in actions:
                            actions.append(action)
            sections[section] = {**merged_search_pages(pages, limit_per_section), "gaps": gaps}
        return platform_response({"sections": sections, "next_actions": actions[:limit_per_section]})

    if not dameng_provider:
        return

    @mcp.tool(annotations=annotations)
    async def search_gateway_dameng_catalog(schema: str, query: str = "", table: str | None = None,
                                           offset: int = 0, limit: int = 20,
                                           expected_revision: str | None = None) -> Result:
        """检索指定达梦 schema 快照中的表、字段、注释、约束及量测定义。快照可见性与实时取数能力独立。"""
        runtime = get_visible_runtime()
        if not any((runtime.tools[name].provider_metadata or {}).get("provider_id") == dameng_provider
                   for name in runtime.published):
            return as_result(result("error", gaps=[gap("dictionary_source_unavailable", "当前会话未开放达梦目录。")]))
        if not schema or len(schema) > 128 or len(query) > 128 or not 1 <= limit <= 100 or not 0 <= offset <= 100000:
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "字典范围或分页参数超出限制。")]))
        try:
            data = await asyncio.to_thread(search_physical, index, query, schema, table, offset, limit, expected_revision)
        except sqlite3.Error:
            return as_result(result("error", gaps=[gap("dictionary_snapshot_unavailable", "字典快照暂不可读。")]))
        if data.get("changed"):
            return as_result(result("error", data, gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        if data.get("scope_unavailable"):
            return as_result(result("error", data, gaps=[gap("dictionary_scope_unavailable", "当前快照未采集该 schema。")]))
        return platform_response(data)
