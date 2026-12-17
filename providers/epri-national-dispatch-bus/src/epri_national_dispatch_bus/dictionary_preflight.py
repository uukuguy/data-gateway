"""Classify source-declared national metric scopes before data access."""

from collections import defaultdict
import json


def national_preflight(database):
    from epri_national_dispatch_bus.business_navigation import OBJECTS

    methods = {table: method for _, table, method in OBJECTS.values()}
    declared_scopes = defaultdict(set)
    for attrs, source_codes in database.execute(
            "SELECT attributes,source_codes FROM national_entries WHERE kind='tables'"):
        row, original = json.loads(attrs), json.loads(source_codes)
        table = original.get("TABLE_NAME_ENG") or row.get("TABLE_NAME_ENG")
        object_code = original.get("OBJECT_CODE") or row.get("OBJECT_CODE")
        if table and object_code:
            declared_scopes[table].add(object_code)
    return methods, declared_scopes


def preflight_route(metric_id, object_code, table, methods, declared_scopes):
    from .measurements import OBJ_ID_EXPECTED_TABLE

    expected = OBJ_ID_EXPECTED_TABLE.get(object_code)
    mismatch = expected in methods and table != expected
    if mismatch:
        table = expected
    if not table or not object_code:
        return "source_object_table_unresolved", None
    if not mismatch and table not in declared_scopes:
        return "declared_table_not_in_catalog", None
    if not mismatch and declared_scopes[table] != {object_code}:
        return "declared_table_object_conflict", None
    if table not in methods:
        return "no_native_measurement_method_for_table", None
    reason = "source_scope_window_not_verified"
    return (reason + "_with_table_mismatch" if mismatch else reason), {
        "tool": "discover_national_measurements",
        "arguments": {"method": methods[table], "metric_id": metric_id, "lookup_source": True},
        "requires": ["object_ids", "start_time", "end_time"],
        "catalog_only": True,
    }
