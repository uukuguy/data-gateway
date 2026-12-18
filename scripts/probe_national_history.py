"""Read one bounded hour for a small model sample. Print aggregate evidence only."""
import argparse
from collections import defaultdict
from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from epri_national_dispatch_bus.measurements import METHOD_OBJECT_CODE
from epri_national_dispatch_bus.operations import ident, literal
from epri_national_dispatch_bus.source import BridgeError, HTTPBridge, query_sql


def catalog(db, kind):
    sql = """SELECT payload FROM records JOIN targets ON target=key AND generation=active
             WHERE key=?"""
    for (payload,) in db.execute(sql, ("dictionary:" + kind,)):
        item = json.loads(payload)
        yield {k: item["source_codes"].get(k) or v for k, v in item["attributes"].items()}


def numeric(value):
    try:
        return Decimal(str(value)).is_finite()
    except InvalidOperation:
        return False


def fetch(call, table, columns, condition, order, size, kind, page_index=1):
    sql = f"SELECT {','.join(map(ident, columns))} FROM SG_DB:{ident(table)} WHERE {condition} ORDER BY {order}"
    page = query_sql(call, table, columns, sql, page_index=page_index, page_size=size, timeout_seconds=20, query_class=kind)
    rows = [{k: codes[k] if codes.get(k) is not None else row.get(k) for k in columns}
            for row, codes in zip(page["rows"], page["codes"], strict=True)]
    return rows, page["next_page"] is None


def probe(call, base, table, fields, code, metrics, hour, model_page=1):
    from epri_national_dispatch_bus.history_records import metric_key
    if base.startswith("SG_ORG_") or table.startswith("SG_ORG_"):
        return dict(state="organization_skipped")
    keys = ["ID", "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE"]
    slots = [f"V{i:02d}" for i in range(60)]
    if not set(keys + slots) <= fields.keys():
        return dict(state="nonstandard_keys")
    models, _ = fetch(call, base, ["ID"], "1=1", "ID", 100, "model_detail", model_page)
    ids = {str(m["ID"]) for m in models if str(m["ID"]).isdigit() and str(m["ID"]).startswith(code)}
    if not ids:
        return dict(state="no_model_sample", model_rows=len(models), shapes=sorted({len(str(m["ID"])) for m in models}))
    start = hour.strftime("%Y-%m-%d %H:%M:%S")
    stop = (hour + timedelta(hours=1)).strftime("%Y-%m-%d %H:%M:%S")
    where = ("ID IN (" + ",".join(map(literal, sorted(ids))) + ") AND CREATE_TIME>=" +
             literal(start) + " AND CREATE_TIME<" + literal(stop))
    extra = sorted(set(fields) - set(keys) - {f"V{i:02d}" for i in range(60)})
    rows, complete = fetch(call, table, keys + slots + extra, where, ",".join(keys), 200, "history_detail")
    found = set()
    seen = set()
    duplicates = 0
    matched = 0
    full = 0
    timed = 0
    timed_keys = set()
    for row in rows:
        key = tuple(str(row[k]) for k in keys)
        if key in seen:
            duplicates += 1
        seen.add(key)
        if key[0] not in ids or not row["DATASOURCE_ID"] or metric_key(key[3], fields["MEAS_TYPE"]) not in metrics:
            continue
        matched += 1
        if key[1] != str(int(hour.timestamp() * 1000)):
            continue
        timed += 1
        if all(numeric(row[s]) for s in slots):
            full += 1
            timed_keys.add(metric_key(key[3], fields["MEAS_TYPE"]))
        if any(numeric(row[s]) for s in slots):
            found.add(metric_key(key[3], fields["MEAS_TYPE"]))
    return dict(state="sampled", models=len(ids), rows=len(rows), matched=matched,
                duplicates=duplicates, complete=complete, extra=extra,
                timed=timed, full=full, full_metrics=sorted(timed_keys), time_formats=sorted({len(str(r["CREATE_TIME"])) for r in rows}),
                numeric_metrics=sorted(found))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--hour", required=True)
    parser.add_argument("--model-page", type=int, default=1, help="One ordered base-table page of 100 IDs")
    parser.add_argument("--codes", nargs="+", help="Optional object codes to restrict the sample")
    args = parser.parse_args()
    if not 1 <= args.model_page <= 1000:
        parser.error("Select a model page between 1 and 1000")
    hour = datetime.fromisoformat(args.hour)
    if not hour.tzinfo or hour.astimezone(ZoneInfo("Asia/Shanghai")).minute or hour.second or hour.microsecond:
        parser.error("Use an hour boundary with an explicit time zone")
    hour = hour.astimezone(ZoneInfo("Asia/Shanghai"))
    cfg = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())["tool_connections"]["epri-national-dispatch-bus"]
    fp = cfg.get("source_fingerprint") or hashlib.sha256(cfg["url"].encode()).hexdigest()
    path = Path(cfg["state_path"]) / "directory-catalog" / (hashlib.sha256(fp.encode()).hexdigest() + ".sqlite3")
    metrics, bases, fields = defaultdict(set), defaultdict(set), defaultdict(dict)
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")
        for r in catalog(db, "metrics"):
            if r["OBJ_ID"] not in METHOD_OBJECT_CODE.values():
                metrics[r["OBJ_ID"]].add(r["MEAS_ID"])
        partitions = {}
        for r in catalog(db, "tables"):
            code, name = r["OBJECT_CODE"], r["TABLE_NAME_ENG"]
            if code not in metrics:
                continue
            if name.endswith("_B"):
                bases[code].add(name)
            if "_MEA_" in name and name.endswith(f"_{hour.year}"):
                partitions[name] = code
        for r in catalog(db, "fields"):
            if r["TABLE_NAME_ENG"] in partitions:
                fields[r["TABLE_NAME_ENG"]][r["PROPERTY_NAME_ENG"]] = r["DATA_TYPE"]
    call = HTTPBridge(cfg).call
    for table, code in sorted(partitions.items()):
        if args.codes and code not in args.codes:
            continue
        if len(bases[code]) != 1 or not {f"V{i:02d}" for i in range(60)} <= fields[table].keys():
            continue
        try:
            result = probe(call, next(iter(bases[code])), table, fields[table], code, metrics[code], hour, args.model_page)
        except BridgeError as exc:
            result = dict(state=exc.reason)
        print(json.dumps(dict(code=code, table=table, model_page=args.model_page, hour=hour.isoformat(), **result)), flush=True)


if __name__ == "__main__":
    main()
