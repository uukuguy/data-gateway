"""Capture visible Dameng catalog metadata using the gateway's read-only driver."""

import argparse
from collections import Counter
from datetime import datetime, timezone
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from grid_database.database.drivers import DamengDriver

CATALOGS = {
    "tables": ("TABLE_NAME, NUM_ROWS", "ALL_TABLES", "TABLE_NAME"),
    "views": ("VIEW_NAME", "ALL_VIEWS", "VIEW_NAME"),
    "columns": (
        "TABLE_NAME, COLUMN_NAME, COLUMN_ID, DATA_TYPE, DATA_LENGTH, "
        "DATA_PRECISION, DATA_SCALE, NULLABLE",
        "ALL_TAB_COLUMNS", "TABLE_NAME, COLUMN_ID",
    ),
    "table_comments": ("TABLE_NAME, COMMENTS", "ALL_TAB_COMMENTS", "TABLE_NAME"),
    "column_comments": (
        "TABLE_NAME, COLUMN_NAME, COMMENTS", "ALL_COL_COMMENTS", "TABLE_NAME, COLUMN_NAME",
    ),
    "constraints": (
        "TABLE_NAME, CONSTRAINT_NAME, CONSTRAINT_TYPE, STATUS, R_OWNER, R_CONSTRAINT_NAME",
        "ALL_CONSTRAINTS", "TABLE_NAME, CONSTRAINT_NAME",
    ),
    "constraint_columns": (
        "TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, POSITION",
        "ALL_CONS_COLUMNS", "TABLE_NAME, CONSTRAINT_NAME, POSITION",
    ),
}


def capture(driver, schemas, output):
    counts = Counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "snapshot.jsonl"
        with driver.session() as session, temporary.open("w", encoding="utf-8") as stream:
            for schema in sorted(set(schemas)):
                for kind, (columns, view, ordering) in CATALOGS.items():
                    offset = 0
                    while True:
                        rows = session.read(
                            f"SELECT {columns} FROM {view} WHERE OWNER=? "
                            f"ORDER BY {ordering} OFFSET {offset} ROWS FETCH NEXT 1000 ROWS ONLY",
                            [schema], max_rows=1000,
                        )
                        for row in rows:
                            stream.write(json.dumps(
                                {"kind": kind, "schema": schema, "attributes": row},
                                ensure_ascii=False,
                            ) + "\n")
                        counts[kind] += len(rows)
                        offset += len(rows)
                        if len(rows) < 1000:
                            break
            if "SG_DATACENTER" in schemas:
                # The raw key and scope columns can differ even for the same metric code.
                offset = 0
                while True:
                    rows = session.read(
                        "SELECT OBJ_ID, MEAS_ID, TABLE_NAME_ENG, TABLE_NAME_CHN, AUTO_MEAS_TYPE, "
                        "OWNER, DESCR, GEN_TYPE, MEAS_TYPE, STA_CAL, STAMP, NAME_CHN "
                        'FROM "SG_DATACENTER"."SG_SYS_MEAS_B" '
                        "ORDER BY OBJ_ID, MEAS_ID, TABLE_NAME_ENG, OWNER, GEN_TYPE, NAME_CHN, ROWID "
                        f"OFFSET {offset} ROWS FETCH NEXT 1000 ROWS ONLY", max_rows=1000,
                    )
                    for row in rows:
                        stream.write(json.dumps({
                            "kind": "metric_declarations", "schema": "SG_DATACENTER",
                            "attributes": row,
                        }, ensure_ascii=False) + "\n")
                    counts["metric_declarations"] += len(rows)
                    offset += len(rows)
                    if len(rows) < 1000:
                        break
            stream.write(json.dumps({
                "kind": "manifest", "source": "epri-dameng", "schemas": sorted(set(schemas)),
                "finished_at": datetime.now(timezone.utc).isoformat(), "counts": dict(counts),
            }) + "\n")
        temporary.replace(output)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("credentials", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--schema", action="append", required=True)
    args = parser.parse_args()
    print(json.dumps(capture(DamengDriver(args.credentials, timeout=40), args.schema, args.output)))
