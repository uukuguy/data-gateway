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
                if table.stored_schema is not None:
                    names = {c["name"] for c in table.stored_schema["columns"]}
                else:
                    rows = session.connection.execute(
                        "PRAGMA main.table_info(" + quote(table.name) + ")"
                    )
                    names = {row[1] for row in rows}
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
