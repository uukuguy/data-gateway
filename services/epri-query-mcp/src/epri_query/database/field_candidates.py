"""Structural hints from a single authorized table description, without data reads."""

from .declared_types import numeric_type, temporal_kind


def field_candidates(description):
    columns = description["columns"]
    primary = description["primary_key"]
    numeric = []
    calendar = []
    missing = 0
    names = set()
    for column in columns:
        name = column["name"]
        names.add(name.casefold())
        declared = column.get("data_type")
        if not isinstance(declared, str) or not declared.strip():
            missing += 1
        elif numeric_type(declared):
            numeric.append(name)
        elif temporal_kind(declared) == "calendar":
            calendar.append(name)

    def summarize(matches, *, measure=False):
        if not description["readable"] or not columns:
            status = "unavailable"
        elif len(names) != len(columns):
            status = "ambiguous_names"
        elif missing:
            status = "incomplete_types"
        elif not matches:
            status = "none"
        elif len(matches) > 1:
            status = "multiple"
        elif measure and matches[0] in primary:
            status = "primary_key"
        else:
            return dict(status="unique", count=1, column=matches[0])
        return dict(status=status, count=len(matches))

    return dict(
        numeric=summarize(numeric, measure=True),
        calendar=summarize(calendar),
        missing_type_count=missing,
        business_semantics_verified=False,
    )
