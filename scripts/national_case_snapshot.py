"""Probe bounded national hours. Never substitute grid totals for device injections."""

import asyncio
from datetime import datetime, timedelta
from epri_national_dispatch_bus.grid_history import CHINA as ZONE, INDICATORS, SOURCE

from epri_national_dispatch_bus.grid_model import FAMILIES
from .national_case_evidence import ROOT, batches, scopes, setup


async def hour(session, base, ids, start, extra=None, slots=60, size=50, refresh=False):
    table = base.removesuffix("_B") + "_H1_MEA_" + str(start.year)
    conditions = [
        dict(field="CREATE_TIME", op=op, value=t.strftime("%Y-%m-%d %H:%M:%S"))
        for op, t in (("gte", start), ("lt", start + timedelta(hours=1)))
    ]
    columns = ["ID", "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE"]
    if base == "SG_DEV_ACLINE_B":
        columns += ["ST_ID", "ACLINEEND_ID"]
    rows = await batches(
        session,
        table,
        "ID",
        ids,
        size=size,
        refresh=refresh,
        columns=columns + [f"V{i:02}" for i in range(slots)],
        extra=conditions + (extra or []),
    )
    if any(str(row["CREATE_TIME"]) != str(int(start.timestamp() * 1000)) for row in rows):
        raise ValueError("Unexpected timestamp")
    return rows


def common(rows, grids, start, cutoff, earliest=None):
    """Find the last complete slot within a single source and hour, rejecting duplicate keys."""
    from math import isfinite

    if start.tzinfo is None or start.minute or start.second or start.microsecond or cutoff.tzinfo is None:
        raise ValueError("Expected timezone-aware hour and cutoff")
    index = {}
    for r in rows:
        key = (r["ID"], r["MEAS_TYPE"])
        if (
            r["ID"] not in grids
            or r["MEAS_TYPE"] not in INDICATORS
            or r["DATASOURCE_ID"] != SOURCE
            or str(r["CREATE_TIME"]) != str(int(start.timestamp() * 1000))
            or key in index
        ):
            raise ValueError("Mismatched or duplicate observation")
        index[key] = r
    if not grids or len(index) != len(grids) * len(INDICATORS):
        return None
    for minute in reversed(range(60)):
        t = start + timedelta(minutes=minute)
        if t > cutoff or (earliest is not None and t < earliest):
            continue
        slot = f"V{minute:02}"
        try:
            if not all(not isinstance(r.get(slot), bool) and isfinite(float(r.get(slot))) for r in rows):
                continue
        except (TypeError, ValueError):
            continue
        return dict(
            time=t.isoformat(),
            source_id=SOURCE,
            slot=slot,
            values={g: {m: index[g, m][slot] for m in INDICATORS} for g in sorted(grids)},
        )
    return None


async def snapshot(day, at=None, max_age_minutes=0):
    import json

    ids = {i["grid_id"] for i, _ in scopes()}
    if day >= datetime.now(ZONE).date():
        raise ValueError("Choose a completed historical day")
    cutoff = datetime(day.year, day.month, day.day, 23, 59, tzinfo=ZONE)
    earliest = cutoff.replace(hour=0, minute=0)
    if at is not None:
        if at.tzinfo or at.second or at.microsecond or not 0 <= max_age_minutes <= 1439:
            raise ValueError("Expected Beijing HH:MM and a non-negative within-day lookback")
        cutoff = datetime.combine(day, at, ZONE)
        earliest = max(earliest, cutoff - timedelta(minutes=max_age_minutes))
    elif max_age_minutes:
        raise ValueError("A tolerance requires --at")
    async with setup() as session:
        for back in range(cutoff.hour - earliest.hour + 1):
            start = cutoff.replace(minute=0, second=0, microsecond=0) - timedelta(hours=back)
            conditions = [
                dict(field="MEAS_TYPE", op="in", value=list(INDICATORS)),
                dict(field="DATASOURCE_ID", op="eq", value=SOURCE),
            ]
            rows = await hour(session, "SG_CON_PWRGRID_B", ids, start, conditions, refresh=True)
            point = common(rows, ids, start, cutoff, earliest)
            if point:
                break
        else:
            raise ValueError("No common observation within requested historical window")
        print("Grid observation", point["time"], flush=True)
        checks = {}
        for kind in ("load", "breaker", "disconnector", "transformer", "winding", "generator", "line", "busbar"):
            base = FAMILIES[kind][0] if kind != "winding" else "SG_DEV_TRANSFMWD_B"
            table = base[:-2] + "_H1_MEA_" + str(start.year)
            filters = [dict(field="CREATE_TIME", op="eq", value=start.strftime("%Y-%m-%d %H:%M:%S"))]
            packet = (
                await session.call_tool(
                    "prepare_national_query",
                    dict(
                        table=table,
                        columns=[],
                        filters=filters,
                        wait_seconds=30,
                        inline_limit=1,
                        max_source_calls=2,
                        aggregates=[dict(function="count", column="*", alias="N_ROWS")],
                    ),
                )
            ).structuredContent
            data = packet["data"]
            if data["state"] != "succeeded" or data["plan"]["filters"] != filters or len(data["rows"]) != 1:
                raise ValueError(table, data["state"])
            checks[table] = dict(
                job_id=data["job_id"],
                source=data["plan"]["source_fingerprint"],
                filters=filters,
                rows=int(data["rows"][0]["N_ROWS"]),
            )
            print(table, checks[table]["rows"], flush=True)
        for table, check in checks.items():
            if check["rows"]:
                continue
            packet = (
                await session.call_tool(
                    "prepare_national_query",
                    dict(
                        table=table,
                        columns=[],
                        filters=[],
                        wait_seconds=30,
                        inline_limit=1,
                        max_source_calls=2,
                        aggregates=[dict(function="count", column="*", alias="N_ROWS")],
                    ),
                )
            ).structuredContent
            data = packet["data"]
            if data["state"] != "succeeded" or data["plan"]["filters"] or len(data["rows"]) != 1:
                raise ValueError(table, data["state"])
            if data["plan"]["source_fingerprint"] != check["source"]:
                raise ValueError("Inconsistent annual coverage source")
            check["annual"] = dict(job_id=data["job_id"], rows=int(data["rows"][0]["N_ROWS"]))
        # Bind the selected values to the actual retrieval, even on repeated runs in one hour.
        docs = [
            json.loads(p.read_text()) for p in (ROOT / ("SG_CON_PWRGRID_H1_MEA_" + str(start.year))).glob("*.json")
        ]
        doc = max((d for d in docs if d["rows"] == rows), key=lambda d: d["retrieved"])
        point.update(
            checks=checks,
            job_id=doc["job_id"],
            source=doc["source"],
            retrieved=doc["retrieved"],
            cutoff=cutoff.isoformat(),
            earliest=earliest.isoformat(),
            age_minutes=int((cutoff - datetime.fromisoformat(point["time"])).total_seconds() / 60),
            table=doc["table"],
            filters=doc["filters"],
        )
        temp = ROOT / "snapshot.tmp"
        temp.write_text(json.dumps(point, ensure_ascii=False, allow_nan=False))
        temp.replace(ROOT / "snapshot.json")


if __name__ == "__main__":
    import argparse
    from datetime import date

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("day", type=date.fromisoformat)
    from datetime import time

    parser.add_argument("--at", type=time.fromisoformat, help="Beijing HH:MM, strict by default")
    parser.add_argument("--max-age-minutes", type=int, default=0)
    args = parser.parse_args()
    asyncio.run(snapshot(args.day, args.at, args.max_age_minutes))
