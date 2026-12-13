"""Verify role-specific column hints against the authorized schema."""

from grid_database.database.declared_types import numeric_type, temporal_kind

ROLES = {"numeric": "numeric", "time": "calendar"}


def field_options(numeric_terms, calendar_terms):
    options = {}
    for kind, values in (("numeric", numeric_terms), ("time", calendar_terms)):
        if values is None:
            continue
        if (
            not isinstance(values, list)
            or not 1 <= len(values) <= 5
            or any(
                not isinstance(v, str) or not v.strip() or len(v) > 64 or "\x00" in v
                for v in values
            )
        ):
            raise ValueError("Supply 1..5 literal column clues per role")
        terms = [v.strip() for v in values]
        if len({t.casefold() for t in terms}) != len(terms):
            raise ValueError("Duplicate column clue")
        options[kind] = terms
    return options


def arguments(options):
    return {ROLES[kind] + "_terms": terms for kind, terms in options.items()}


def verified_hints(schema, options, driver):
    """SQLite names are exhaustive. Dameng comments can add hits, never erase name hits."""
    hints = schema.get("field_matches")
    if (
        not isinstance(hints, dict)
        or hints.get("business_semantics_verified") is not False
    ):
        return None
    missing = sum(
        not isinstance(c.get("data_type"), str) or not c["data_type"].strip()
        for c in schema["columns"]
    )
    if (
        type(hints.get("missing_type_count")) is not int
        or hints["missing_type_count"] != missing
    ):
        return None
    result = {}
    for kind, terms in options.items():
        item = hints.get(ROLES[kind])
        if not isinstance(item, dict) or type(item.get("count")) is not int:
            return None
        eligible = {
            c["name"]
            for c in schema["columns"]
            if (
                numeric_type(c.get("data_type"))
                if kind == "numeric"
                else temporal_kind(c.get("data_type")) == "calendar"
            )
        }
        visible = {
            name
            for name in eligible
            if all(t.casefold() in name.casefold() for t in terms)
        }
        count = item["count"]
        if not len(visible) <= count <= len(eligible) or (
            driver == "sqlite" and count != len(visible)
        ):
            return None
        if missing:
            status = "incomplete_types"
        elif not count:
            status = "none"
        elif count > 1:
            status = "multiple"
        elif item.get("status") == "primary_key":
            if kind != "numeric" or not (visible or eligible).intersection(
                schema["primary_key"]
            ):
                return None
            status = "primary_key"
        else:
            name = item.get("column")
            if (
                not isinstance(name, str)
                or name not in (visible or eligible)
                or (kind == "numeric" and name in schema["primary_key"])
            ):
                return None
            sources = [
                "column_name" if t.casefold() in name.casefold() else "column_comment"
                for t in terms
            ]
            if item.get("matched_on") != sources or (
                driver != "dameng" and "column_comment" in sources
            ):
                return None
            status = "unique"
        if item.get("status") != status or (
            status != "unique" and ("column" in item or "matched_on" in item)
        ):
            return None
        result[kind] = item
    return result
