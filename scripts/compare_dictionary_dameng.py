"""Compare standard field declarations with an explicitly scoped Dameng snapshot."""

import argparse
from collections import Counter
import json
from pathlib import Path
import sqlite3

from data_gateway.dictionary_types import compare_type


def compare(index, snapshot, schema):
    tables = {}
    fields = {}
    manifest = None
    with snapshot.open(encoding="utf-8") as stream:
        for record in map(json.loads, stream):
            if record["kind"] == "manifest":
                manifest = record
            elif record["schema"] == schema:
                attrs = record["attributes"]
                if record["kind"] in {"tables", "views"}:
                    tables[attrs.get("TABLE_NAME", attrs.get("VIEW_NAME"))] = record["kind"]
                elif record["kind"] == "columns":
                    fields[(attrs["TABLE_NAME"], attrs["COLUMN_NAME"])] = attrs
    if not manifest or schema not in manifest["schemas"]:
        raise ValueError("Snapshot does not cover the requested schema")

    with sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True) as database:
        declarations = database.execute(
            "SELECT source, table_number, row_number, scope, code, attributes "
            "FROM entries WHERE kind='field' ORDER BY source, table_number, row_number"
        )
        for source, table, row, scope, code, attributes in declarations:
            physical = fields.get((scope, code))
            if scope is None:
                status = "standard_table_identifier_unresolved"
            elif scope not in tables:
                status = "table_not_visible"
            elif physical is None:
                status = "column_not_visible"
            else:
                status = "column_name_matched"
            declared = json.loads(attributes)
            yield {
                "standard": {"source": source, "table": table, "row": row,
                             "table_name": scope, "attributes": declared},
                "dameng": {"schema": schema, "column": physical},
                "snapshot_finished_at": manifest["finished_at"],
                "status": status,
                "type_comparison": compare_type(declared.get("数据类型"), physical),
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("snapshot", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--schema", required=True)
    args = parser.parse_args()
    counts = Counter()
    types = Counter()
    with args.output.open("w", encoding="utf-8") as stream:
        for row in compare(args.index, args.snapshot, args.schema):
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
            counts[row["status"]] += 1
            types[row["type_comparison"]] += 1
    print(json.dumps({"visibility": counts, "types": types}))
