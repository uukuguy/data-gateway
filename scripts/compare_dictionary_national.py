"""Compare completed national directory rows with the Dameng metric snapshot."""

import argparse
from collections import Counter, defaultdict
import json
from pathlib import Path
import sqlite3


def compare(index, schema):
    with sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True) as database:
        database.execute("BEGIN")
        manifest = database.execute("SELECT payload FROM national_manifest").fetchone()
        if manifest is None:
            raise ValueError("National directory snapshot is required")
        if database.execute("SELECT 1 FROM physical_schemas WHERE schema=?", (schema,)).fetchone() is None:
            raise ValueError("Requested Dameng schema is absent from the snapshot")
        dameng = defaultdict(list)
        for (payload,) in database.execute(
            "SELECT attributes FROM physical WHERE kind='metric_declarations' AND schema=?", (schema,),
        ):
            item = json.loads(payload)
            dameng[item["MEAS_ID"]].append(item)
        for page, position, payload, codes in database.execute(
            "SELECT page,position,attributes,source_codes FROM national_entries "
            "WHERE kind='metrics' ORDER BY page,position",
        ):
            item, raw = json.loads(payload), json.loads(codes)
            ident = {key: raw.get(key) or item.get(key) for key in ("MEAS_ID", "OBJ_ID", "TABLE_NAME_ENG")}
            candidates = dameng.get(ident["MEAS_ID"], [])
            if not candidates:
                status = "code_not_visible_in_dameng"
            elif ident["OBJ_ID"] and ident["TABLE_NAME_ENG"] and any(
                all(candidate.get(key) == value for key, value in ident.items())
                for candidate in candidates
            ):
                status = "code_object_table_matched"
            else:
                status = "same_code_scope_differs_or_unresolved"
            yield {
                "national": {"page": page, "position": position, "attributes": item, "source_codes": raw},
                "dameng_schema": schema, "dameng_same_code": candidates, "status": status,
                "business_equivalence_verified": False,
            }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--schema", required=True)
    args = parser.parse_args()
    counts = Counter()
    with args.output.open("w", encoding="utf-8") as stream:
        for row in compare(args.index, args.schema):
            counts[row["status"]] += 1
            stream.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(json.dumps(counts))
