"""Read-only national bus audit. Explicit dates, no object IDs or raw measurements in output."""

import argparse
import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

from epri_national_dispatch_bus.history_records import finite_slot, original_rows
from epri_national_dispatch_bus.measurements import (
    METHOD_OBJECT_CODE,
    ROUTES,
    NationalMeasurements,
    normalize_measurements,
    source_id,
)
from epri_national_dispatch_bus.operations import ident, literal
from epri_national_dispatch_bus.source import BridgeError, HTTPBridge, query_sql


def inventory(year, native=False):
    cfg = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())[
        "tool_connections"
    ]["epri-national-dispatch-bus"]
    fp = (
        cfg.get("source_fingerprint") or hashlib.sha256(cfg["url"].encode()).hexdigest()
    )
    path = (
        Path(cfg["state_path"])
        / "directory-catalog"
        / (hashlib.sha256(fp.encode()).hexdigest() + ".sqlite3")
    )
    metrics, tables, fields = defaultdict(dict), {}, defaultdict(dict)
    with sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as db:
        db.execute("BEGIN")

        def read(kind):
            for (payload,) in db.execute(
                "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
                ("dictionary:" + kind,),
            ):
                item = json.loads(payload)
                yield {
                    k: item["source_codes"].get(k) or v
                    for k, v in item["attributes"].items()
                }

        for row in read("metrics"):
            code, mid = row["OBJ_ID"], row["MEAS_ID"]
            if (code in METHOD_OBJECT_CODE.values()) != native:
                continue
            if mid in metrics[code]:
                raise ValueError("Duplicate declaration")
            metrics[code][mid] = row["NAME_CHN"]
        for row in read("tables"):
            name = row["TABLE_NAME_ENG"]
            if row["OBJECT_CODE"] in metrics and (
                not name[-4:].isdigit() or name.endswith("_" + str(year))
            ):
                tables[name] = row["OBJECT_CODE"]
        for row in read("fields"):
            name = row["TABLE_NAME_ENG"]
            if name in tables:
                fields[name][row["PROPERTY_NAME_ENG"]] = row["DATA_TYPE"]
    return HTTPBridge(cfg).call, metrics, tables, fields


def grouped(call, table, key, condition):
    sql = f"SELECT {ident(key)},COUNT(*) AS N FROM SG_DB:{ident(table)} WHERE {condition} GROUP BY {key} ORDER BY {key}"
    page = query_sql(
        call,
        table,
        [key, "N"],
        sql,
        page_size=200,
        timeout_seconds=20,
        query_class="history_detail",
    )
    if page["next_page"] or page["reported_count"] != len(page["rows"]):
        return {"error": "partial"}
    return {"counts": {str(r[key]): int(r["N"]) for r in original_rows(page)}}


def candidates(fields):
    for table, columns in sorted(fields.items()):
        key = next(
            (k for k in ("MEAS_TYPE", "DATA_ID", "DATA_TYPE") if k in columns), None
        )
        stamp = next(
            (
                k
                for k in (
                    "CREATE_TIME",
                    "DATA_DATE",
                    "DATE",
                    "CREATE_DATE",
                    "DATA_TIME",
                )
                if k in columns
            ),
            None,
        )
        if key and stamp and "_LOG_" not in table:
            yield table, key, stamp


def audit_records(days):
    call, metrics, tables, fields = inventory(days[0][:4])
    print(json.dumps({c: sorted(m) for c, m in metrics.items()}))
    for code, mids in sorted(metrics.items()):
        try:
            result = grouped(
                call,
                "SG_SYS_MEAS_C",
                "DCLOUD_MEAS_ID",
                "DCLOUD_OBJ_ID=" + literal(code),
            )
        except BridgeError as exc:
            if exc.reason != "source_business_error":
                raise
            result = {"error": exc.reason}
        print(json.dumps(dict(code=code, table="SG_SYS_MEAS_C", **result)), flush=True)
    for table, key, stamp in candidates(fields):
        for day in days:
            condition = f"{ident(stamp)}='{day} {'12' if stamp == 'CREATE_TIME' else '00'}:00:00'"
            try:
                result = grouped(call, table, key, condition)
            except BridgeError as exc:
                if exc.reason != "source_business_error":
                    raise
                result = {"error": exc.reason}
            print(
                json.dumps(dict(code=tables[table], table=table, day=day, **result)),
                flush=True,
            )


def compare(call, method, code, mid, day):
    base = ident(ROUTES[method][1])
    table = base[:-2] + "_H1_MEA_" + day[:4]
    slots = [f"V{i:02}" for i in range(6)]
    cols = ["ID", "MEAS_TYPE", "DATASOURCE_ID", "CREATE_TIME", *slots]
    sql = (
        f"SELECT {','.join(cols)} FROM SG_DB:{table} WHERE CREATE_TIME='{day} 12:00:00' "
        f"AND MEAS_TYPE={literal(mid)} AND ROWNUM<=20"
    )
    page = query_sql(
        call,
        table,
        cols,
        sql,
        page_size=20,
        timeout_seconds=20,
        query_class="history_detail",
    )
    shard = SimpleNamespace(start=day + "T12:00:00+08:00", end=day + "T12:06:00+08:00")
    stamp = int(datetime.fromisoformat(shard.start).timestamp() * 1000)
    rows = [
        r
        for r in original_rows(page)
        if r["MEAS_TYPE"] == mid
        and r["CREATE_TIME"] == stamp
        and isinstance(r["ID"], str)
        and r["ID"].isdigit()
        and r["ID"].startswith(code)
        and r["DATASOURCE_ID"]
    ]
    if not rows:
        return dict(state="no_identity_in_sample")
    row = max(rows, key=lambda r: sum(finite_slot(r[k]) for k in slots))
    oid = row["ID"]
    ds = source_id(row["DATASOURCE_ID"])
    model = query_sql(
        call,
        base,
        ["ID"],
        f"SELECT ID FROM SG_DB:{base} WHERE ID={literal(oid)}",
        page_size=2,
        query_class="model_detail",
    )
    if model["reported_count"] != 1 or list(original_rows(model)) != [{"ID": oid}]:
        return dict(state="model_unconfirmed")
    exact = query_sql(
        call,
        table,
        cols,
        sql.replace("ROWNUM<=20", f"ID={literal(oid)} AND DATASOURCE_ID={literal(ds)}"),
        page_size=2,
        timeout_seconds=20,
        query_class="history_detail",
    )
    if exact["reported_count"] != 1 or list(original_rows(exact)) != [row]:
        return dict(state="raw_ambiguous")
    query = dict(
        method=method,
        metric_id=mid,
        object_ids=[oid],
        data_source_id=ds,
        sample_minutes=1,
    )
    result = call(NationalMeasurements.source_request(query, shard), 20)
    if result.get("success") is not True:
        return dict(state="proxy_error")
    packet = result["body"]
    if isinstance(packet, str):
        packet = json.loads(packet)
    pts = normalize_measurements(packet, [oid], shard.start, shard.end, 1, mid, ds)[
        "points"
    ]
    valid = {
        p["source_metadata"]["source_time_ms"]: Decimal(p["value"])
        for p in pts
        if p["quality"] == "valid"
    }
    raw = {
        stamp + i * 60000: Decimal(str(row[k]))
        for i, k in enumerate(slots)
        if finite_slot(row[k])
    }
    diff = [abs(valid[k] - raw[k]) for k in valid.keys() & raw.keys()]
    if len(valid) != 6 or len(raw) != 6:
        state = "rpc_empty" if not valid and raw else "incomplete"
    elif not max(diff):
        state = "equal"
    elif max(diff) <= Decimal("0.00005"):
        state = "within_5e_5"
    else:
        state = "different"
    return dict(
        state=state,
        returned=len(pts),
        raw_zero=sum(v == 0 for v in raw.values()),
        within=sum(d <= Decimal("0.00005") for d in diff),
        valid=len(valid),
        numeric=len(raw),
        equal=sum(valid.get(k) == v for k, v in raw.items()),
    )


def main_native(days):
    call, metrics, _, _ = inventory(days[0][:4], native=True)
    for method, c in METHOD_OBJECT_CODE.items():
        table = ROUTES[method][1][:-2] + "_H1_MEA_" + days[0][:4]
        hits = {}
        for day in days:
            result = grouped(call, table, "MEAS_TYPE", f"CREATE_TIME='{day} 12:00:00'")
            if "counts" not in result:
                raise ValueError("incomplete group scan")
            for mid in result["counts"]:
                hits.setdefault(mid, day)
        for mid in sorted(metrics[c]):
            day = hits.get(mid)
            try:
                outcome = (
                    compare(call, method, c, mid, day)
                    if day
                    else dict(state="not_seen")
                )
            except ValueError as exc:
                outcome = dict(
                    state="error", reason=getattr(exc, "reason", "invalid_response")
                )
            print(
                json.dumps(
                    dict(code=c, mid=mid, day=day, **outcome), ensure_ascii=False
                ),
                flush=True,
            )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", nargs="+", type=date.fromisoformat, required=True)
    parser.add_argument(
        "--native",
        action="store_true",
        help="Verify one six-minute RPC sample for each matching hourly declaration",
    )
    args = parser.parse_args()
    if (
        len(args.days) > 3
        or len(set(args.days)) != len(args.days)
        or len({d.year for d in args.days}) != 1
    ):
        parser.error("Choose one to three different dates in the same year")
    days = [str(d) for d in args.days]
    print(
        json.dumps(
            dict(
                checked_at=datetime.now(timezone.utc).isoformat(),
                days=days,
                native=args.native,
            )
        )
    )
    (main_native if args.native else audit_records)(days)
    print(
        json.dumps(
            dict(complete=True, finished_at=datetime.now(timezone.utc).isoformat())
        )
    )
