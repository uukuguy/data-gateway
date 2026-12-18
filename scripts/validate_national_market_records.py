"""Opt-in day-ahead raw record audit. Creates bounded gateway jobs, prints counts only."""
import argparse
import asyncio
from collections import Counter
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
import json
import os
from pathlib import Path

from data_gateway.client import connect


# Base key, partition key and business dimensions must be checked separately.
MARKETS = {
    "0421": ("CPSMNODE", "CLEARDAM", "ID", "NODE_ID", ["PROLE", "RELATION_AREA"]),
    "0429": ("CPSMTLINE", "TRANSTIELINEDAM", "TLINE_ID", "TLINE_ID", ["TLINE_DIRECTION"]),
    "0430": ("CPSMCORRIDOR", "CORRIDORDAM", "CORRIDROR_ID", "CORRIDROR_ID", ["TLINE_ID"]),
}
SLOTS = [f"V{minute//60:02}{minute%60:02}" for minute in range(15, 1441, 15)]


def eq(field, value):
    return dict(field=field, op="eq", value=value)


def numeric(value):
    try:
        return Decimal(str(value)).is_finite()
    except InvalidOperation:
        return False


async def audit(session, day, code, *, uncleared=False):
    family, suffix, base_key, key, dims = MARKETS[code]
    if uncleared:
        suffix = "NOCLEARDAM"
    table = f"SG_CON_{family}_F_{suffix}_{day.year}"
    base = f"SG_CON_{family}_B"
    keys = [key, "DATA_TYPE", "PDATE", "DATASOURCE_ID", *dims]
    columns = keys + SLOTS

    async def read(name, cols, filters, size, sample=False):
        response = await session.call_tool("prepare_national_query", dict(
            table=name, columns=cols, filters=filters, page_size=size,
            max_source_calls=1, wait_seconds=15, inline_limit=size))
        packet = response.structuredContent
        if not packet or packet["status"] not in ("ok", "partial"):
            raise ValueError(f"Record lookup failed for {name}")
        data = packet["data"]
        if data["state"] != "succeeded" and not (
            sample and data["state"] == "budget_exhausted" and len(data.get("rows", [])) == size
        ):
            raise ValueError(f"Incomplete record lookup for {name}")
        if data.get("stored_rows") == 0 and data["state"] == "succeeded":
            return []
        if not sample and data.get("next_cursor"):
            raise ValueError(f"Unresolved record identity for {name}")
        return [{k: raw.get(k) if raw.get(k) not in (None, "") else row.get(k)
                 for k in cols} for row, raw in zip(data["rows"], data["source_codes"], strict=True)]

    response = await session.call_tool("search_national_directory",
                                       dict(kind="metrics", object_code=code, limit=200))
    page = response.structuredContent["data"]
    if page.get("next_page"):
        raise ValueError("Incomplete declarations")
    metrics = {str(raw.get("MEAS_ID") or row["MEAS_ID"]) for row, raw in
               zip(page["rows"], page["codes"], strict=True) if (raw.get("OBJ_ID") or row["OBJ_ID"]) == code}
    checks = {str(raw.get("MEAS_ID") or row["MEAS_ID"]): row["metric_owner"]["history_check"]
              for row, raw in zip(page["rows"], page["codes"], strict=True)
              if (raw.get("OBJ_ID") or row["OBJ_ID"]) == code}
    date_filter = eq("PDATE", day.isoformat() + " 00:00:00")
    rows = await read(table, columns, [date_filter], 100, sample=True)
    # Source ordering by data source may place just one DATA_TYPE on the first page.
    # Probe a small, explicitly bounded page for each remaining declaration.
    if len(metrics) > 30:
        raise ValueError("Declaration count exceeds audit budget")
    observed = {str(r["DATA_TYPE"]) for r in rows}
    for mid in sorted(metrics - observed):
        if len(mid) != 8 or not mid.isascii() or not mid.isdigit():
            raise ValueError("Unexpected metric key")
        typed = int(mid) if suffix == "CLEARDAM" else mid
        rows.extend(await read(table, columns, [date_filter, eq("DATA_TYPE", typed)], 3, sample=True))
    object_ids = sorted({r[key] for r in rows if isinstance(r[key], str) and r[key].isdigit()
                         and r[key].startswith(code)})
    if not object_ids:
        return dict(code=code, partition=suffix, sampled=len(rows), verified=0, ids=[])
    model = []
    for start in range(0, len(object_ids), 100):
        model.extend(await read(base, [base_key], [
            dict(field=base_key, op="in", value=object_ids[start:start+100])], 200))
    hits = Counter(r[base_key] for r in model)
    conflicts = {}
    if suffix == "CLEARDAM":
        # A market declaration can occur as a node DATA_TYPE. Never convert it to a node metric.
        response = await session.call_tool("search_national_directory",
                                           dict(kind="metrics", object_code="0416", limit=200))
        other = response.structuredContent["data"]
        market_ids = {str(raw.get("MEAS_ID") or item["MEAS_ID"]) for item, raw in
                      zip(other["rows"], other["codes"], strict=True)
                      if (raw.get("OBJ_ID") or item["OBJ_ID"]) == "0416"}
        if other.get("next_page") or len(market_ids) > 12:
            raise ValueError("Unexpected market declaration count")
        for mid in sorted(market_ids - metrics):
            if len(mid) != 8 or not mid.isascii() or not mid.isdigit():
                raise ValueError("Unexpected market key")
            candidates = await read(table, keys, [date_filter, eq("DATA_TYPE", int(mid))], 20, sample=True)
            if not candidates:
                continue
            if any(str(r["DATA_TYPE"]) != mid or r["PDATE"] != day.isoformat() for r in candidates):
                raise ValueError("Unexpected market record scope")
            nodes = {r[key] for r in candidates}
            if not all(isinstance(n, str) and n.startswith(code) and n.isdigit() and len(n)==18 for n in nodes):
                raise ValueError("Unexpected cross-object identity")
            actual = await read(base, [base_key], [dict(field=base_key, op="in", value=sorted(nodes))], 40)
            if Counter(r[base_key] for r in actual) != Counter(nodes):
                raise ValueError("Unconfirmed market node")
            rejected = await session.call_tool("discover_national_measurements", dict(
                history_object_code=code, lookup_source=True, sample_minutes=15, metric_id=mid,
                object_ids=[min(nodes)], start_time=f"{day}T00:00:00+08:00",
                end_time=f"{day+timedelta(days=1)}T00:00:00+08:00"))
            result = rejected.structuredContent
            if (result["data"].get("state") != "history_declaration_unconfirmed"
                    or result["provenance"]["next_actions"]):
                raise ValueError("Unconfirmed market metric was routed across objects")
            conflicts[mid] = dict(rows=len(candidates), nodes=len(nodes),
                                  source_requests=result["provenance"]["source_requests"])
    selected = {}
    for r in rows:
        mid = str(r["DATA_TYPE"])
        if (mid in metrics and r[key] in object_ids and hits[r[key]] == 1
                and r["PDATE"] == day.isoformat() and all(r[k] not in (None, "") for k in keys)
                and all(numeric(r[s]) for s in SLOTS)):
            selected.setdefault(mid, r)
    multiple = 0
    for mid, row in selected.items():
        check = checks[mid]
        if check.get("object_key") != base_key or check.get("record_key") != key:
            raise ValueError(f"Wrong catalog route for {code}")
        result = await session.call_tool(check["tool"], dict(
            **check["arguments"], object_ids=[row[key]], start_time=f"{day}T00:00:00+08:00",
            end_time=f"{day+timedelta(days=1)}T00:00:00+08:00"))
        packet = result.structuredContent
        data = packet["data"]
        if data.get("state") != "day_ahead_records_observed":
            raise ValueError(f"Discovery failed for {code}: {data.get('state')}")
        if data["history_table"] != table or (code == "0421" and
                data["transaction_outcome"] != ("uncleared" if uncleared else "cleared")):
            raise ValueError("Unexpected day-ahead partition")
        if len(data["bindings"]) > 1:
            multiple += 1
            point, = data["choice_points"]
            if point["recommended_option_id"] is not None or point["candidates"] != data["bindings"]:
                raise ValueError("Ambiguous trading dimensions must remain separate")
        filters = [date_filter if k == "PDATE" else eq(k, row[k]) for k in keys]
        expected = {f["field"]: f["value"] for f in filters}
        action, = [a for a in packet["provenance"]["next_actions"] if a["tool"] == "prepare_national_query"
                   and a["arguments"]["table"] == table
                   and {f["field"]: f["value"] for f in a["arguments"]["filters"] if f["op"] == "eq"} == expected]
        binding, = [b for b in data["bindings"] if b["data_source_id"] == row["DATASOURCE_ID"]
                    and b["dimensions"] == {k: row[k] for k in dims}]
        if binding["numeric_slots"] != 96 or binding["observation_count"] < 1:
            raise ValueError("Missing day-ahead observation")
        response = await session.call_tool(action["tool"], action["arguments"])
        records = response.structuredContent["data"]
        if records.get("state") != "succeeded" or records.get("next_cursor"):
            raise ValueError("Incomplete exact market read")
        exact = [{k: raw.get(k) if raw.get(k) not in (None, "") else item.get(k)
                  for k in columns} for item, raw in zip(records["rows"], records["source_codes"], strict=True)]
        if len(exact) != 1 or any(exact[0][k] != row[k] for k in keys):
            raise ValueError(f"Ambiguous day-ahead record for {code}")
        if not all(Decimal(str(exact[0][k])) == Decimal(str(row[k])) for k in SLOTS):
            raise ValueError(f"Day-ahead slot mismatch for {code}")
    return dict(code=code, partition=suffix, ids=list(selected), sampled=len(rows), models=len(object_ids), rejected_market_ids=conflicts,
                unique_models=sum(hits[x] == 1 for x in object_ids),
                multiple=multiple, verified=len(selected), equal_slots=96*len(selected),
                undeclared_types=len({str(r["DATA_TYPE"]) for r in rows} - metrics))


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--day", type=date.fromisoformat, required=True)
    args = parser.parse_args()
    config = json.loads(args.connection.read_text())
    scheme, token = config["headers"]["Authorization"].split(" ", 1)
    if scheme != "Bearer" or not token:
        raise ValueError("Expected bearer authentication")
    os.environ["DATA_GATEWAY_TOKEN"] = token
    async with connect(None, config["url"]) as session:
        verified = set()
        for code in MARKETS:
            for uncleared in ((False, True) if code == "0421" else (False,)):
                result = await audit(session, args.day, code, uncleared=uncleared)
                verified.update((code, mid) for mid in result.pop("ids"))
                print(json.dumps(result), flush=True)
        print(json.dumps(dict(distinct_declarations=len(verified))))


if __name__ == "__main__":
    asyncio.run(main())
