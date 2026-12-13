"""Filter the authorized physical catalog using column metadata only."""

from collections import defaultdict

from ..execution_budget import checkpoint
from .drivers import quote


def required_names(columns):
    if (
        not isinstance(columns, list)
        or not 1 <= len(columns) <= 8
        or any(
            not isinstance(name, str)
            or not name.strip()
            or len(name) > 128
            or "\x00" in name
            for name in columns
        )
    ):
        raise ValueError("Supply 1..8 exact column names of up to 128 characters")
    if len(set(columns)) != len(columns):
        raise ValueError("Duplicate required column")
    return set(columns)


def filter_columns(driver, tables, columns):
    required = required_names(columns)
    if not tables:
        return []
    with driver.session() as session:
        if driver.name == "sqlite":
            matches = []
            for table in tables:
                checkpoint()
                names = sqlite_columns(session, table)
                if required <= names:
                    matches.append(table)
            return matches
        if driver.name != "dameng":
            raise ValueError("Column search unavailable for this driver")
        by_owner = defaultdict(list)
        for table in tables:
            by_owner[table.schema].append(table.name)
        found = defaultdict(set)
        column_marks = ",".join("?" for _ in columns)
        for owner, names in by_owner.items():
            for start in range(0, len(names), 256):
                checkpoint()
                batch = names[start : start + 256]
                table_marks = ",".join("?" for _ in batch)
                rows = session.read(
                    "SELECT OWNER,TABLE_NAME,COLUMN_NAME FROM ALL_TAB_COLUMNS "
                    f"WHERE OWNER=? AND TABLE_NAME IN ({table_marks}) "
                    f"AND COLUMN_NAME IN ({column_marks})",
                    [owner, *batch, *columns],
                    max_rows=len(batch) * len(columns),
                )
                for row in rows:
                    found[row["OWNER"], row["TABLE_NAME"]].add(row["COLUMN_NAME"])
        return [t for t in tables if required <= found[t.schema, t.name]]


def sqlite_columns(session, table):
    if table.stored_schema is not None:
        return {c["name"] for c in table.stored_schema["columns"]}
    rows = session.connection.execute(
        "PRAGMA main.table_info(" + quote(table.name) + ")"
    )
    return {row[1] for row in rows}


def _dameng_metadata(session, tables):
    """Read only authorized dictionary rows. Keep comment text inside the service."""
    owners = defaultdict(list)
    for table in tables:
        owners[table.schema].append(table.name)
    for owner, names in owners.items():
        for start in range(0, len(names), 128):
            checkpoint()
            batch = names[start : start + 128]
            marks = ",".join("?" for _ in batch)
            params = [owner, *batch]
            for row in session.read(
                "SELECT TABLE_NAME,COMMENTS FROM ALL_TAB_COMMENTS "
                f"WHERE OWNER=? AND TABLE_NAME IN ({marks})",
                params,
                max_rows=len(batch),
            ):
                yield (owner, row["TABLE_NAME"]), None, row["COMMENTS"]
            offset = 0
            while True:
                checkpoint()
                rows = session.read(
                    "SELECT C.TABLE_NAME,C.COLUMN_NAME,D.COMMENTS FROM ALL_TAB_COLUMNS C "
                    "LEFT JOIN ALL_COL_COMMENTS D ON C.OWNER=D.OWNER AND C.TABLE_NAME=D.TABLE_NAME "
                    "AND C.COLUMN_NAME=D.COLUMN_NAME "
                    f"WHERE C.OWNER=? AND C.TABLE_NAME IN ({marks}) "
                    f"ORDER BY C.TABLE_NAME,C.COLUMN_NAME OFFSET {offset} ROWS FETCH NEXT 1000 ROWS ONLY",
                    params,
                    max_rows=1000,
                )
                for row in rows:
                    yield (owner, row["TABLE_NAME"]), row["COLUMN_NAME"], row[
                        "COMMENTS"
                    ]
                if len(rows) < 1000:
                    break
                offset += len(rows)


def normalized_terms(terms):
    if (
        not isinstance(terms, list)
        or not 1 <= len(terms) <= 5
        or any(
            not isinstance(t, str) or not t.strip() or len(t) > 64 or "\x00" in t
            for t in terms
        )
    ):
        raise ValueError("Supply 1..5 metadata terms of up to 64 characters")
    needles = [t.strip().casefold() for t in terms]
    if len(set(needles)) != len(needles):
        raise ValueError("Duplicate metadata term")
    return needles


def match_terms(driver, tables, terms):
    """Keep one bounded, auditable match per term, never a business interpretation."""
    needles = normalized_terms(terms)
    found = {(t.schema, t.name): {} for t in tables}

    def record(key, kind, text, column=None):
        if not text or key not in found:
            return
        value = text.casefold()
        for i, needle in enumerate(needles):
            if i not in found[key] and needle in value:
                hit = {"term_index": i, "matched_on": kind}
                if column is not None:
                    hit["column"] = column
                found[key][i] = hit

    for table in tables:
        record((table.schema, table.name), "table_name", table.name)
    pending = [t for t in tables if len(found[t.schema, t.name]) != len(needles)]
    if pending:
        with driver.session() as session:
            if driver.name == "sqlite":
                for table in pending:
                    checkpoint()
                    for name in sorted(sqlite_columns(session, table)):
                        record((table.schema, table.name), "column_name", name, name)
            elif driver.name == "dameng":
                for key, column, comment in _dameng_metadata(session, pending):
                    if column is None:
                        record(key, "table_comment", comment)
                    else:
                        record(key, "column_name", column, column)
                        record(key, "column_comment", comment, column)
            else:
                raise ValueError("Metadata search unavailable for this driver")
    return {
        key: [hits[i] for i in range(len(needles))]
        for key, hits in found.items()
        if len(hits) == len(needles)
    }
