"""Read-only navigation of the standard declarations snapshot."""

import asyncio
from contextlib import closing
import re
import json
from pathlib import Path
import sqlite3

from .contracts import Result, gap, result
from .dictionary_types import compare_type
from .platform_execution import bounded_map, local_read
from .dictionary_preflight import national_preflight, preflight_route
from .toolset_runtime import as_result


def standard_entry(database, row, relation_cache=None):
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
        cache_key = (predicate, params)
        if relation_cache is None:
            exists = database.execute(f"SELECT 1 FROM entries WHERE {predicate} LIMIT 1", params).fetchone()
        else:
            if cache_key not in relation_cache:
                relation_cache[cache_key] = database.execute(
                    f"SELECT 1 FROM entries WHERE {predicate} LIMIT 1", params).fetchone()
            exists = relation_cache[cache_key]
        relation["target_status"] = "present_in_standard" if exists else "missing_in_standard"
        relations.append(relation)
    entry["relations"] = relations
    child_kind = {"object_type": "table", "table": "field", "enum_table": "enum_value"}.get(entry["kind"])
    if child_kind:
        entry["children_search"] = {"kind": child_kind, "scope": entry["code"], "query": ""}
    return entry


def snapshot_revision(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=0.1)) as db:
        row = db.execute("SELECT revision FROM snapshot").fetchone()
        return row[0] if row else None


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
        relation_cache = {}
        entries = [standard_entry(database, row, relation_cache) for row in rows[:limit]]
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
# Compatibility exports for existing gateway callers. Business route ownership
# lives with the national provider and is versioned with its implementation.
from epri_national_dispatch_bus.dictionary_rules import (
    HISTORICAL_GRID as HISTORICAL_GRID, METRIC_BINDINGS as METRIC_BINDINGS,
    find_metric_bindings, historical_metric_arguments,
)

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
                row["binding_status"] not in {"source_scope_window_not_verified", "source_scope_window_not_verified_with_table_mismatch"},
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



def find_business_evidence(path, query, metric_codes=(), expected_revision=None):
    query = query.strip()
    ticket = re.fullmatch(r"(?:历史验收台账|验收用例|业务用例)\s*([SQ]\d{2})", query, re.IGNORECASE)
    if ticket:
        query = ticket[1]
    codes = sorted({query, *metric_codes})
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        if expected_revision is not None:
            current, = database.execute("SELECT revision FROM snapshot").fetchone()
            if current != expected_revision:
                raise ValueError("dictionary_revision_changed")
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
    matched = {}
    hits = []
    for query, page in pages:
        keys = []
        for row in page["rows"]:
            key = json.dumps(row, sort_keys=True, ensure_ascii=False)
            for fields in (("source", "table_number", "row_number"), ("kind", "page", "position"),
                           ("slice_view_id",), ("code", "object_scope", "table", "label")):
                if all(field in row for field in fields):
                    key = tuple(row[field] for field in fields)
                    break
            rows.setdefault(key, row)
            matched.setdefault(key, {})[query] = None
            keys.append(row)
        hits.append({"query": query, "returned": len(keys), "next_offset": page.get("next_offset"),
                     "rows": keys})
    return {"rows": list(rows.values()), "query_hits": hits, "matched_queries": [list(matched[key]) for key in rows],
            "truncated": any(hit["next_offset"] is not None for hit in hits),
            "limit_per_query": limit}


def dameng_dictionary_navigation(
    query: str,
    rows: list[dict],
    published_grid_tools: set[str],
    *,
    dameng_catalog_available: bool = False,
    default_schema: str = "SG_DATACENTER",
) -> list[dict]:
    """Build bounded navigation hints from standard dictionary hits for grid-default."""
    from grid_database.domain.business import OBJECTS

    table_to_slug = {table_name.upper(): slug for slug, (_label, table_name, _rels) in OBJECTS.items()}
    actions: list[dict] = []
    seen_tables: list[str] = []
    seen_slugs: list[str] = []
    for row in rows or ():
        if not isinstance(row, dict) or row.get("kind") != "table":
            continue
        code = row.get("code")
        if not isinstance(code, str) or not code.strip():
            continue
        upper = code.strip().upper()
        if upper not in seen_tables and len(seen_tables) < 3:
            seen_tables.append(upper)
            if "describe_data_table" in published_grid_tools:
                actions.append({
                    "tool": "describe_data_table",
                    "arguments": {"table": f"{default_schema}.{code.strip()}"},
                })
            if dameng_catalog_available:
                actions.append({
                    "tool": "search_gateway_dameng_catalog",
                    "arguments": {"schema": default_schema, "table": code.strip(), "query": ""},
                })
        slug = table_to_slug.get(upper)
        if slug and slug not in seen_slugs and len(seen_slugs) < 2:
            seen_slugs.append(slug)
            if "find_business_objects" in published_grid_tools:
                actions.append({
                    "tool": "find_business_objects",
                    "arguments": {"object_type": slug},
                })
    term = query.strip()
    if term and "search_data_catalog" in published_grid_tools:
        actions.append({"tool": "search_data_catalog", "arguments": {"query": term}})

    deduped: list[dict] = []
    seen_keys: set[str] = set()
    for action in actions:
        key = json.dumps(action, sort_keys=True, ensure_ascii=False)
        if key not in seen_keys:
            seen_keys.add(key)
            deduped.append(action)
            if len(deduped) >= 6:
                break
    return deduped


def register_dictionary_tools(mcp, *, index: Path, annotations, platform_response, get_visible_runtime, dameng_provider=None):
    platform_tools = mcp._tool_manager

    async def batch_search(queries, limit, search):
        if not 1 <= len(queries) <= 8 or any(not word.strip() or len(word) > 128 for word in queries):
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "请输入 1 至 8 个有效关键词。")]))
        pages = []
        words = list(dict.fromkeys(queries))
        packets = await bounded_map(words, lambda word: local_read(search, word=word))
        for word, packet in zip(words, packets):
            if packet["status"] != "ok":
                return as_result(packet)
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
        """检索标准字典编码、名称和作用域。queries 模式下 limit 是每个关键词的上限，query_hits 保留各自结果和 next_offset，可按单词续查并传 expected_revision。"""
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
        if not data.get("navigation"):
            grid_tools = {
                name for name in runtime.published
                if (runtime.tools[name].provider_metadata or {}).get("provider_id") == "grid-default"
            }
            if grid_tools:
                dameng_nav = dameng_dictionary_navigation(
                    query,
                    data["rows"],
                    grid_tools,
                    dameng_catalog_available=bool(dameng_provider and dameng_provider == "grid-default"),
                )
                if dameng_nav:
                    data["navigation"] = dameng_nav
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
        "search_aliases": ["历史验收台账", "验收用例", "指标字典", "业务指标", "指标原码", "历史宽表", "接入电网口径风电", "新能源受阻电力"],
        "companion_tools": ["resolve_gateway_metric_query"],
    }}})
    async def search_gateway_metric_bindings(query: str, offset: int = 0, limit: int = 20,
                                             expected_revision: str | None = None) -> Result:
        """按历史验收台账编号检索来源表和指标编码，query 传单个用例编号（S01–S10 或 Q01–Q44），historical_evidence 保留历史取数依据。也可按指标词检索已登记的取数路径和口径歧义。路径与目录声明按相同 offset 各取至多 limit 行，按顶层 next_offset 续查。历史样本仅验证所述范围，当前窗口需实际查询。"""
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
                if "revision" not in declarations:
                    current = await asyncio.to_thread(snapshot_revision, index)
                    if expected_revision is not None and current != expected_revision:
                        raise ValueError("dictionary_revision_changed")
                    declarations["revision"] = current
                codes.update(row["metric_id"] for row in declarations["rows"])
                evidence = await asyncio.to_thread(find_business_evidence, index, query.strip(), codes,
                                                   declarations.get("revision"))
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
        except ValueError as exc:
            if str(exc) != "dictionary_revision_changed":
                raise
            return as_result(result("error", gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        # A shared offset advances both the curated bindings and the declarations.
        # Either stream may outlast the other, including when the catalog is unavailable.
        next_offset = offset + limit if len(rows) > offset + limit else declarations.get("next_offset")
        return platform_response({"rows": rows[offset:offset + limit],
                                  "evidence_scope": {
                                      "live_data_verified": False,
                                      "current_window_complete": None,
                                      "guidance": "当前只检索目录和历史记录。历史核准仅适用于当时样本，不能据此确认当前完整结果。当前对象、窗口、权限及覆盖须另行核实。",
                                  },
                                  "historical_evidence": evidence,
                                  "structured_tables": tables,
                                  "declarations": declarations,
                                  "revision": declarations.get("revision"),
                                  "next_offset": next_offset,
                                  "navigation": metric_navigation(query, national_tools),
                                  "coverage": "registered_bindings_and_authorized_catalog"})

    @mcp.tool(annotations=annotations)
    async def search_gateway_national_catalog(kind: str, query: str = "", offset: int = 0,
                                             limit: int = 20, expected_revision: str | None = None,
                                             table: str | None = None, queries: list[str] | None = None) -> Result:
        """检索国调目录快照。queries 模式的 limit 按关键词分别计算，query_hits 保留结果和续页位置。续查时指定单词与 expected_revision。"""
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
                                       include_slice_views: bool = True, include_dameng_catalog: bool = False,
                                       limit_per_section: int = 15) -> Result:
        """一次检索多个知识分段。limit_per_section 为每个关键词的单页上限，receipts 保留状态、完整证据和续页信息。字典修订不一致时拒绝组合结果。"""
        if (not 1 <= len(queries) <= 8 or any(not word.strip() or len(word) > 128 for word in queries)
                or not 1 <= limit_per_section <= 50):
            return as_result(result("error", gaps=[gap("dictionary_invalid_query", "关键词或分段行数超出限制。")]))
        sections = {}
        actions = []
        statuses = []
        revisions = set()
        searches = {}
        if include_dictionary:
            searches["dictionary"] = (search_gateway_dictionary, "rows")
        if include_national_catalog:
            for kind in ("types", "tables", "fields", "metrics"):
                searches[f"national_catalog_{kind}"] = (search_gateway_national_catalog, "rows")
        if include_metric_bindings:
            searches["metric_bindings"] = (search_gateway_metric_bindings, "rows")
        if include_slice_views:
            tool = platform_tools.get_tool("list_slice_views")
            if tool is not None:
                searches["slice_views"] = (tool.fn, "views")
            series = platform_tools.get_tool("discover_series_sources")
            if series is not None:
                searches["series_sources"] = (series.fn, "candidates")
        if include_dameng_catalog:
            dameng_tool = platform_tools.get_tool("search_gateway_dameng_catalog")
            if dameng_tool is not None:
                searches["dameng_catalog"] = (dameng_tool.fn, "rows")
        if not searches:
            return as_result(result("error", gaps=[gap("dictionary_no_sections", "请至少选择一个可查询的分段。")]))
        for section, (search, row_key) in searches.items():
            pages, gaps, receipts = [], [], []
            if section.startswith("national_catalog_"):
                options = {"kind": section.removeprefix("national_catalog_")}
            elif section == "dameng_catalog":
                options = {"schema": "SG_DATACENTER"}
            else:
                options = {}
            words = list(dict.fromkeys(queries))
            packets = await bounded_map(words, lambda word: local_read(
                search, query=word, limit=limit_per_section, **options))
            for word, packet in zip(words, packets):
                gaps.extend(item for item in packet.get("gaps", []) if item not in gaps)
                data = packet.get("data") or {}
                statuses.append(packet["status"])
                receipts.append({"query": word, "status": packet["status"], "data": data,
                                 "gaps": packet.get("gaps", [])})
                if any(item.get("reason") == "dictionary_revision_changed" for item in packet.get("gaps", [])):
                    return as_result(result("error", gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
                revision = data.get("revision") or (data.get("declarations") or {}).get("revision")
                if revision is not None:
                    revisions.add(revision)
                if packet["status"] == "ok":
                    pages.append((word, {"rows": data[row_key], "next_offset": data.get("next_offset")}))
                    for action in data.get("navigation", []):
                        if action not in actions:
                            actions.append(action)
            section_status = ("ok" if all(item["status"] == "ok" for item in receipts) else
                              "partial" if any(item["status"] == "ok" for item in receipts) else "error")
            sections[section] = {**merged_search_pages(pages, limit_per_section), "status": section_status,
                                 "gaps": gaps, "receipts": receipts}
        if len(revisions) > 1:
            return as_result(result("error", gaps=[gap("dictionary_revision_changed", "字典版本已更新，请重新检索。")]))
        status = "ok" if all(value == "ok" for value in statuses) else (
            "partial" if any(value == "ok" for value in statuses) else "error")
        return as_result(result(status, {"sections": sections, "next_actions": actions[:limit_per_section],
                                         "revision": next(iter(revisions), None)}))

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
