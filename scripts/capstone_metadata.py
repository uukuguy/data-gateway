"""Shared client policy, time bounds and source revision checks. No database access."""

from datetime import datetime
import re

POLICY = {
    "schema": "capstone-data-gateway/2",
    "resource_id": "data-gateway",
    "namespace": "data_gateway_",
    "admission": "trusted-service-safe-effects",
}


_LOCAL_TIME = re.compile(
    r"([0-9]{4}-[0-9]{2}-[0-9]{2}(?:[T ][0-9]{2}:[0-9]{2}(?::[0-9]{2})?)?)"
    r"(?:\.([0-9]{1,9}))?"
)


def local_time_key(value):
    """Compare ISO source-local bounds without rounding away fractional seconds."""
    match = _LOCAL_TIME.fullmatch(value) if isinstance(value, str) else None
    if not match or (match[2] and len(match[1]) != 19):
        raise ValueError("Expected a local ISO date or timestamp without an offset")
    return datetime.fromisoformat(match[1]), int((match[2] or "").ljust(9, "0"))


class EvidenceRevision:
    """Pin one local SQLite evidence set. A failed comparison invalidates the set."""

    def __init__(self):
        self._revision = None
        self._invalid = False

    def guard(self):
        if self._invalid:
            raise ValueError("restart the evidence set")
        return (
            {}
            if self._revision is None
            else {"expected_source_revision": self._revision}
        )

    def reject_changed_source(self):
        self._invalid = True
        raise ValueError("SQLite source revision changed")

    def observe(self, data):
        revision = data.get("source_revision")
        if self._invalid:
            raise ValueError("restart the evidence set")
        if not isinstance(revision, str) or not re.fullmatch(
            r"sqlite-v1:[0-9a-f]{64}", revision
        ):
            self._invalid = True
            raise ValueError("missing or unsupported SQLite source revision")
        if self._revision is not None and self._revision != revision:
            self.reject_changed_source()
        self._revision = revision


def unavailable_reason(item):
    """Only export known directory codes, never arbitrary upstream messages."""
    reason = item.get("reason")
    if reason in (
        "source_table_not_discovered",
        "source_table_ambiguous",
        "source_not_connected",
        "object_schema_not_supported",
    ):
        return reason
    return "object_type_unavailable"


def object_mapping(data, object_type, relation):
    """Require an exact published directory mapping, never a guessed physical name."""
    types = data.get("object_types")
    if not isinstance(types, list) or not all(isinstance(item, dict) for item in types):
        return "invalid_object_mapping", None
    matches = [item for item in types if item.get("object_type") == object_type]
    if len(matches) != 1:
        return "no_unique_object_type", None
    item = matches[0]
    if item.get("queryable") is False:
        return unavailable_reason(item), None
    if item.get("queryable") is not True or item.get("reason") is not None:
        return "invalid_object_mapping", None
    exploration = item.get("exploration")
    table = exploration.get("table") if isinstance(exploration, dict) else None
    fields = item.get("identity_fields")
    if (
        not isinstance(table, str)
        or not table.strip()
        or "." not in table
        or not isinstance(fields, list)
        or not 1 <= len(fields) <= 8
        or not all(isinstance(f, str) and f.strip() for f in fields)
        or len(fields) != len(set(fields))
    ):
        return "invalid_object_mapping", None
    target_mappings = {}
    declared = None
    if relation is not None:
        edges = item.get("direct_relations")
        if not isinstance(edges, list) or not all(
            isinstance(edge, dict) for edge in edges
        ):
            return "invalid_object_mapping", None
        selected = [edge for edge in edges if edge.get("relation") == relation]
        if len(selected) != 1:
            return "no_unique_relation", None
        edge = selected[0]
        field = edge.get("source_field")
        targets = edge.get("target_object_types")
        if (
            not isinstance(targets, list)
            or not 1 <= len(targets) <= 5
            or not all(isinstance(t, str) and t.strip() for t in targets)
            or len(set(targets)) != len(targets)
            or edge.get("schema_status") != "schema_ready"
            or edge.get("source_field_present") is not True
            or edge.get("unavailable_target_types") != []
            or not isinstance(field, str)
            or not field.strip()
        ):
            return "relation_schema_unavailable", None
        if field not in fields:
            fields = [*fields, field]
        if "target_field" in edge:
            declared = dict(source_column=field, target_column=edge["target_field"])
        for target in targets:
            status, target_mapping = object_mapping(data, target, None)
            if status != "ok":
                return "relation_schema_unavailable", None
            target_table, identity_fields, _, _ = target_mapping
            if declared and declared["target_column"] not in identity_fields:
                return "relation_key_unavailable", None
            target_mappings[target] = (target_table, identity_fields)
    return "ok", (table, fields, target_mappings, declared)
