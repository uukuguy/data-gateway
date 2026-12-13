"""Structural hints from a single authorized table description, without data reads."""

import hashlib
import json

from ..errors import SourceError
from .declared_types import numeric_type, temporal_kind


def column_comments(driver, description):
    """Check the authorized table again while matching comments, without exporting text."""
    if driver.name == "sqlite" or not description["readable"]:
        return {}
    if driver.name != "dameng":
        raise ValueError("Column comments unavailable for this driver")
    with driver.session() as session:
        rows = session.read(
            "SELECT C.COLUMN_NAME,C.DATA_TYPE,D.COMMENTS FROM ALL_TAB_COLUMNS C "
            "LEFT JOIN ALL_COL_COMMENTS D ON C.OWNER=D.OWNER AND C.TABLE_NAME=D.TABLE_NAME "
            "AND C.COLUMN_NAME=D.COLUMN_NAME WHERE C.OWNER=? AND C.TABLE_NAME=? "
            "ORDER BY C.COLUMN_ID",
            [description["schema"], description["table"]],
            max_rows=5000,
        )
    if [(r["COLUMN_NAME"], r["DATA_TYPE"]) for r in rows] != [
        (c["name"], c["data_type"]) for c in description["columns"]
    ]:
        raise SourceError(
            "schema_changed",
            "Column definitions changed. Rediscover the table.",
            executed=False,
            path="/table",
        )
    return {r["COLUMN_NAME"]: r["COMMENTS"] or "" for r in rows}


def field_context(description, comments):
    """Bind the entire base definition, including possible competing columns."""
    evidence = [
        description["table_ref"],
        description["columns"],
        description["primary_key"],
        comments,
    ]
    return hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def _match(name, comment, terms):
    sources = []
    for term in terms:
        if term in name.casefold():
            sources.append("column_name")
        elif term in comment.casefold():
            sources.append("column_comment")
        else:
            return None
    return sources


def field_candidates(description, *, terms=None, comments=None):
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

    result = dict(
        missing_type_count=missing,
        business_semantics_verified=False,
    )
    for role, candidates in (("numeric", numeric), ("calendar", calendar)):
        if terms is None:
            result[role] = summarize(candidates, measure=role == "numeric")
        elif role in terms:
            matches = {}
            for name in candidates:
                evidence = _match(name, comments.get(name, ""), terms[role])
                if evidence:
                    matches[name] = evidence
            item = summarize(list(matches), measure=role == "numeric")
            if item["status"] == "unique":
                item["matched_on"] = matches[item["column"]]
            result[role] = item
    return result
