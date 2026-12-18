"""Run inside an online gateway. Read the active catalog and audit source declarations."""
import argparse
import csv
import json
import os
import sqlite3
from collections import Counter, defaultdict
from pathlib import Path
from hashlib import sha256

from epri_national_dispatch_bus.measurements import METHOD_OBJECT_CODE, ROUTES
from epri_national_dispatch_bus.source import HTTPBridge, query_sql


def catalog_rows(db, kind):
    key = "dictionary:" + kind
    for (payload,) in db.execute(
        "SELECT r.payload FROM records r JOIN targets t ON r.target=t.key "
        "AND r.generation=t.active WHERE t.key=?", (key,)
    ):
        item = json.loads(payload)
        yield {k: item["source_codes"].get(k) or v for k, v in item["attributes"].items()}


def declarations(config):
    fields = ["OBJ_ID", "MEAS_ID", "NAME_CHN", "STA_CAL", "MEAS_TYPE",
              "TABLE_NAME_ENG", "TABLE_NAME_CHN", "GEN_TYPE", "OWNER"]
    call = HTTPBridge(config).call
    items = []
    for page in range(1, 51):
        result = query_sql(call, "SG_SYS_MEAS_B", fields,
                           "SELECT " + ",".join(fields) +
                           " FROM SG_DB:SG_SYS_MEAS_B ORDER BY OBJ_ID,MEAS_ID,GEN_TYPE,OWNER",
                           page_index=page, page_size=200)
        for row, codes in zip(result["rows"], result["codes"], strict=True):
            items.append({k: codes.get(k) or row.get(k) for k in fields})
        if not result["next_page"]:
            if len(items) != result["reported_count"]:
                raise RuntimeError("Incomplete source pages")
            return items
    raise RuntimeError("Declaration page budget exceeded")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--year", type=int, help="Inspect declared 60-slot table shapes for this year")
    args = parser.parse_args()
    config = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())["tool_connections"]["epri-national-dispatch-bus"]
    root = Path(config["state_path"])
    fingerprint = config.get("source_fingerprint") or sha256(config["url"].encode()).hexdigest()
    path = root / "directory-catalog" / (sha256(fingerprint.encode()).hexdigest() + ".sqlite3")
    items = declarations(config)
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        objects = {r["CODE"]: r["NAME_CHN"] for r in catalog_rows(db, "types")}
        tables = defaultdict(set)
        for r in catalog_rows(db, "tables"):
            tables[r["TABLE_NAME_ENG"]].add(r["OBJECT_CODE"])
        base = defaultdict(set)
        partitions = defaultdict(set)
        for table, codes in tables.items():
            for code in codes:
                if table and table.endswith("_B"):
                    base[code].add(table)
                if args.year and table and "_MEA_" in table and table.endswith(f"_{args.year}"):
                    partitions[code].add(table)
        fields = defaultdict(set)
        if args.year:
            selected = set().union(*partitions.values(), *base.values())
            for row in catalog_rows(db, "fields"):
                if row["TABLE_NAME_ENG"] in selected:
                    fields[row["TABLE_NAME_ENG"]].add(row["PROPERTY_NAME_ENG"])
        def keys(rows):
            return Counter(tuple(str(r.get(k) or "") for k in
                                 ("OBJ_ID", "MEAS_ID", "TABLE_NAME_ENG", "NAME_CHN", "OWNER", "GEN_TYPE"))
                           for r in rows)
        if not items or keys(items) != keys(catalog_rows(db, "metrics")):
            raise RuntimeError("Check generation and source changes before assigning ownership")
    routes = {code: method for method, code in METHOD_OBJECT_CODE.items()}
    if args.year:
        slots = {f"V{i:02d}" for i in range(60)}
        other = Counter(r["OBJ_ID"] for r in items if r["OBJ_ID"] not in routes)
        shapes = {code for code in other if any(slots <= fields[t] for t in partitions[code])}
        print(json.dumps(dict(year=args.year, catalog_types=len(objects), tables=len(tables),
                              base_cardinality=Counter("multiple" if len(base[c]) > 1 else str(len(base[c]))
                                                       for c in objects),
                              no_native_types=len(other), no_native_declarations=sum(other.values()),
                              types_with_slot_candidates=len(shapes),
                              declarations_with_slot_candidates=sum(other[c] for c in shapes),
                              nonstandard_base_keys=sorted(c for c in other if len(base[c]) == 1
                                                           and "ID" not in fields[next(iter(base[c]))]),
                              numeric_coverage_verified=False)))
    pairs = Counter((r["OBJ_ID"], r["MEAS_ID"]) for r in items)
    ids = Counter(r["MEAS_ID"] for r in items)
    counts = Counter()
    for item in items:
        obj, mid, table = item["OBJ_ID"], item["MEAS_ID"], item["TABLE_NAME_ENG"]
        status = ("missing" if not table else "unknown" if table not in tables
                  else "consistent" if tables[table] == {obj} else "conflict")
        counts[status] += 1
        method = routes.get(obj) if pairs[obj, mid] == 1 and obj in objects else None
        item.update(object_name=objects.get(obj), registration=status,
                    table_objects=",".join(sorted(filter(None, tables.get(table, ())))),
                    method=method, route_table=ROUTES[method][1] if method else None,
                    scope_type_matches=(f"{int(item['STA_CAL'] or 0):04d}{int(item['MEAS_TYPE'] or 0):04d}" == mid),
                    numeric_coverage_verified=False)
    output = root / "validation" / "atlas-ownership"
    output.mkdir(parents=True, exist_ok=True, mode=0o700)
    temp = output / f"ownership-{os.getpid()}.tmp"
    with temp.open("x", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(items[0]))
        writer.writeheader()
        writer.writerows(items)
    digest = sha256(temp.read_bytes()).hexdigest()
    temp.replace(output / f"ownership-{digest[:12]}.csv")
    print(json.dumps(dict(rows=len(items), pairs=len(pairs), metric_ids=len(ids),
                          reused_ids=sum(n > 1 for n in ids.values()), counts=counts,
                          unknown_objects=sum(i["object_name"] is None for i in items),
                          scoped_ids=sum(i["scope_type_matches"] for i in items),
                          routable=sum(bool(i["method"]) for i in items), sha256=digest)))


if __name__ == "__main__":
    main()
