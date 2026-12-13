"""Bounded outgoing FK metadata. Never expose an unapproved endpoint or guess a pair."""

from collections import defaultdict

from ..errors import ArgumentRejection, SourceError
from .drivers import quote


_DAMENG_KEYS = (
    "SELECT C.CONSTRAINT_NAME AS FK_ID, F.POSITION AS ORDINAL_NO, "
    "F.COLUMN_NAME AS CHILD_COL, P.OWNER AS PARENT_SCHEMA, "
    "P.TABLE_NAME AS PARENT_TABLE, K.COLUMN_NAME AS PARENT_COL "
    "FROM ALL_CONSTRAINTS C "
    "JOIN ALL_CONS_COLUMNS F ON F.OWNER=C.OWNER AND F.CONSTRAINT_NAME=C.CONSTRAINT_NAME "
    "JOIN ALL_CONSTRAINTS P ON P.OWNER=C.R_OWNER AND P.CONSTRAINT_NAME=C.R_CONSTRAINT_NAME "
    "LEFT JOIN ALL_CONS_COLUMNS K ON K.OWNER=P.OWNER AND K.CONSTRAINT_NAME=P.CONSTRAINT_NAME "
    "AND K.POSITION=F.POSITION "
    "WHERE C.OWNER=? AND C.TABLE_NAME=? AND C.CONSTRAINT_TYPE='R' AND P.CONSTRAINT_TYPE='P' "
    "AND C.STATUS='ENABLED' AND P.STATUS='ENABLED' ORDER BY C.CONSTRAINT_NAME,F.POSITION"
)


def _rows(driver, table):
    with driver.session() as session:
        if driver.name == "dameng":
            return session.read(_DAMENG_KEYS, [table.schema, table.name], max_rows=1000)
        cursor = session.connection.execute(
            "PRAGMA main.foreign_key_list(" + quote(table.name) + ")"
        )
        rows = cursor.fetchmany(1001)
        if len(rows) > 1000:
            raise SourceError(
                "source_response_limit",
                "Foreign key metadata exceeds the inspection budget",
            )
        return [
            dict(
                FK_ID=r[0],
                ORDINAL_NO=r[1] + 1,
                CHILD_COL=r[3],
                PARENT_SCHEMA="main",
                PARENT_TABLE=r[2],
                PARENT_COL=r[4],
            )
            for r in rows
        ]


def outgoing(backend, table, columns, *, target=None):
    """Only expose complete references to visible primary keys, never partial mappings."""
    if table.kind != "table" or table.stored_schema is not None or not table.available:
        return None
    catalog = {
        (t.schema, t.name): t
        for t in backend._catalog()
        if t.available and t.kind == "table" and t.stored_schema is None
    }
    groups = defaultdict(list)
    for row in _rows(backend.driver, table):
        groups[row["FK_ID"]].append(row)
    result = []
    checked = {}
    for group in groups.values():
        rows = sorted(group, key=lambda r: int(r["ORDINAL_NO"]))
        if not 1 <= len(rows) <= 40 or [int(r["ORDINAL_NO"]) for r in rows] != list(
            range(1, len(rows) + 1)
        ):
            continue
        endpoints = {(r["PARENT_SCHEMA"], r["PARENT_TABLE"]) for r in rows}
        if len(endpoints) != 1:
            continue
        parent = catalog.get(next(iter(endpoints)))
        if not parent or (target is not None and parent.key != target.key):
            continue
        if parent.key not in checked:
            if len(checked) >= 40:
                raise SourceError(
                    "source_response_limit",
                    "Too many foreign key targets for one inspection",
                )
            desc = backend.describe_table(
                parent.key, refresh=backend.driver.name == "dameng"
            )
            checked[parent.key] = (
                desc["primary_key"],
                {c["name"] for c in desc["columns"]},
            )
        primary, visible = checked[parent.key]
        local = [r["CHILD_COL"] for r in rows]
        remote = [r["PARENT_COL"] for r in rows]
        if backend.driver.name == "sqlite" and all(c is None for c in remote):
            remote = primary
        if (
            not primary
            or len(primary) != len(rows)
            or set(remote) != set(primary)
            or not set(primary) <= visible
            or len(set(local)) != len(local)
            or not set(local) <= set(columns)
        ):
            continue
        item = dict(
            target_table=parent.key,
            pairs=[
                dict(source_column=a, target_column=b) for a, b in zip(local, remote)
            ],
        )
        if item not in result:
            result.append(item)
    return result


def require_declared_join(backend, join, aliases, types, path):
    direction = join.get("foreign_key_direction")
    if direction is None:
        return
    left, right = join["left"].partition(".")[0], join["alias"]
    source_side, target_side = "left", "right"
    if direction == "right_to_left":
        left, right = right, left
        source_side, target_side = target_side, source_side
    pairs = [
        dict(
            source_column=p[source_side].partition(".")[2],
            target_column=p[target_side].partition(".")[2],
        )
        for p in [join, *join.get("additional_pairs", [])]
    ]
    found = outgoing(backend, aliases[left], types[left], target=aliases[right])
    if direction not in ("left_to_right", "right_to_left") or not any(
        r["pairs"] == pairs for r in found or []
    ):
        raise ArgumentRejection(
            "Declared foreign key not confirmed. Inspect the source table again, including all ordered pairs.",
            path=path + "/foreign_key_direction",
            correctable=False,
            legal_value_source="describe_data_table foreign_keys",
            next_action=dict(
                tool="describe_data_table",
                arguments=dict(table=aliases[left].key, include_foreign_keys=True),
            ),
        )
