"""Collect 60 original slots per device-hour; atomically checkpoint bounded queries."""

import asyncio
from collections import defaultdict
from datetime import datetime
import gzip
import hashlib
import json
import os
import shutil
from .national_week_capture import (
    ROOT,
    OUT,
    DAYS,
    GRIDS,
    SLOTS,
    SOURCE,
    PQ,
    AC,
    ZONE,
    save,
    setup,
    period,
)
from .national_case_evidence import scopes, query, atlas_fingerprint
from .national_device_point import generators
from .national_operating_inputs import METERS


def records(folder):
    for f in sorted(folder.glob("*.json")):
        d = json.loads(f.read_text())
        if d["source"] != SOURCE or d["table"] != folder.name:
            raise ValueError("Unrelated inventory")
        yield from d["rows"]


def inventory(grids=GRIDS):
    stations = json.loads((OUT / "stations.json").read_text())
    scope = {s for name in grids for s in stations[name]}
    if set(stations) != set(GRIDS):
        raise ValueError("Scope changed")
    devices = defaultdict(set)
    for table, base in [
        ("SG_DEV_BUSBAR_B", "SG_DEV_BUSBAR"),
        ("SG_DEV_TRANSFMWD_B", "SG_DEV_TRANSFMWD"),
    ]:
        for r in records((OUT if "BUSBAR" in table else ROOT) / table):
            if r["ST_ID"] in scope:
                devices[base].add(r["ID"])
    devices["SG_DEV_GENERATOR"].update(
        key for key, station in generators() if station in scope
    )
    lines = {
        line["id"] for i, c in scopes() if i["name"] in grids for line in c["lines"]
    }
    for r in records(ROOT / "SG_DEV_ACLINEEND_B"):
        if r["LINE_ID"] in lines:
            devices[AC].add(r["ID"])
    eq = ROOT / "equivalents/all"
    loads = {r["ID"] for r in records(eq / "SG_CON_EQLOAD_B") if r["ST_ID"] in scope}
    for r in records(eq / "SG_CON_EQLOAD_R"):
        if r["ID"] in loads and r["OBJ_TYPE"] in METERS and r["DEV_ID"]:
            devices[METERS[r["OBJ_TYPE"]][0]].add(r["DEV_ID"])
    return devices


async def capture(s, base, ids, day, hour, number):
    key = next((v[1] for v in METERS.values() if v[0] == base), "ID")
    table = base + "_H1_MEA_2026"
    metrics = {
        "SG_DEV_BUSBAR": ["00002202", "00001001"],
        "SG_DEV_TRANSFMWD": PQ + ["00005004"],
        AC: PQ + ["00002401"],
    }.get(base, PQ)
    start = datetime(day.year, day.month, day.day, hour, tzinfo=ZONE)
    filters = [
        dict(field=key, op="in", value=ids),
        dict(field="CREATE_TIME", op="eq", value=start.strftime("%Y-%m-%d %H:00:00")),
        dict(field="MEAS_TYPE", op="in", value=metrics),
    ]
    if base == AC:
        # Complete list for this hour, without restricting the reading to a preferred source.
        sourcefile = OUT / "sources" / f"{day}-{hour:02}.json"
        if not sourcefile.exists():
            packet = (
                await s.call_tool(
                    "prepare_national_query",
                    dict(
                        table=table,
                        columns=["DATASOURCE_ID"],
                        filters=filters[1:],
                        group_by=["DATASOURCE_ID"],
                        aggregates=[dict(function="count", column="*", alias="N_ROWS")],
                        inline_limit=200,
                        wait_seconds=30,
                        max_source_calls=5,
                    ),
                )
            ).structuredContent
            doc = packet["data"]
            if (
                doc["state"] != "succeeded"
                or doc["plan"]["source_fingerprint"] != SOURCE
                or doc["reported_count"] != len(doc["rows"])
                or not 0 < len(doc["rows"]) <= 100
            ):
                raise ValueError("Incomplete sources")
            save(sourcefile, doc)
        doc = json.loads(sourcefile.read_text())
        if (
            doc["plan"]["filters"] != filters[1:]
            or doc["plan"]["source_fingerprint"] != SOURCE
            or doc["plan"]["table"] != table
        ):
            raise ValueError("Wrong hour")
        sources = sorted(r["DATASOURCE_ID"] for r in doc["rows"])
        if not all(k and k.isdigit() for k in sources):
            raise ValueError("Missing source")
        filters.append(dict(field="DATASOURCE_ID", op="in", value=sources))
    cols = [key, "DATASOURCE_ID", "CREATE_TIME", "MEAS_TYPE", *SLOTS]
    sha = hashlib.sha256(
        json.dumps([SOURCE, table, filters, cols]).encode()
    ).hexdigest()
    path = OUT / "devices" / str(day) / base / f"{hour:02}-{number:04}-{sha}.json.gz"
    if path.exists():
        cached = json.loads(gzip.decompress(path.read_bytes()))
        if (
            cached["source"] != SOURCE
            or cached["filters"] != filters
            or cached["columns"] != cols
            or cached["table"] != table
        ):
            raise RuntimeError("Corrupt batch")
        return
    if shutil.disk_usage(OUT).free < 30 * 1024**3:
        raise RuntimeError("Insufficient space")
    doc = await query(s, table, cols, filters)
    if doc["source"] != SOURCE:
        raise RuntimeError("Changed fingerprint")
    for r in doc["rows"]:
        if (
            r[key] not in ids
            or r["MEAS_TYPE"] not in metrics
            or str(r["CREATE_TIME"]) != str(int(start.timestamp() * 1000))
            or not set(SLOTS) <= r.keys()
            or (base == AC and r["DATASOURCE_ID"] not in sources)
        ):
            raise RuntimeError("Unexpected measurement")
    path.parent.mkdir(exist_ok=True, parents=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(
        gzip.compress(json.dumps(doc, allow_nan=False).encode(), compresslevel=3)
    )
    tmp.replace(path)
    print(day, hour, base, number, len(ids), len(doc["rows"]), flush=True)


async def run():
    os.umask(0o077)
    # Never freeze a partial list of station batches.
    requested = set()
    for path in (OUT / "SG_DEV_BUSBAR_B").glob("*.json"):
        (first,) = json.loads(path.read_text())["filters"]
        if first["field"] != "ST_ID" or first["op"] != "in":
            raise ValueError("Wrong station query")
        requested.update(first["value"])
    if requested != set(
        sum(json.loads((OUT / "stations.json").read_text()).values(), [])
    ):
        raise RuntimeError("Incomplete station inventory")
    targets = inventory()
    print({k: len(v) for k, v in targets.items()}, flush=True)
    save(
        OUT / "device-scope.json",
        dict(
            atlas=atlas_fingerprint(),
            source=SOURCE,
            devices={k: sorted(v) for k, v in targets.items()},
        ),
    )
    order = [23, 3, 10, 12, 19] + [h for h in range(24) if h not in (23, 3, 10, 12, 19)]
    jobs = {}
    for base, keys in targets.items():
        table = base + "_H1_MEA_2026"
        path = OUT / "availability" / (table + ".json")
        if path.exists():
            proof = json.loads(path.read_text())
            if (
                proof["state"] == "succeeded"
                and proof["plan"]["source_fingerprint"] == SOURCE
                and proof["plan"]["table"] == table
                and proof["plan"]["filters"]
                == [
                    period(DAYS[0], "CREATE_TIME")[0],
                    period(DAYS[-1], "CREATE_TIME")[1],
                ]
                and proof["reported_count"]
                == proof["stored_rows"]
                == len(proof["rows"])
                == 0
            ):
                print("empty week", table, flush=True)
                continue
        size = 90 if base == AC else 150
        keys = sorted(keys, key=lambda k: hashlib.sha256(k.encode()).digest())
        jobs[base] = [keys[i : i + size] for i in range(0, len(keys), size)]
    print("planned batches", sum(map(len, jobs.values())) * 24, flush=True)
    failures = 0
    missed = 0
    async with setup() as s:
        for pilot in [True, False]:
            for h in order:
                for n in range(1) if pilot else range(1, max(map(len, jobs.values()))):
                    for base, groups in jobs.items():
                        if n >= len(groups):
                            continue
                        try:
                            await capture(s, base, groups[n], DAYS[-1], h, n)
                            failures = 0
                        except ValueError as e:
                            failures += 1
                            missed += 1
                            print(
                                "retry required", base, h, n, str(e)[:140], flush=True
                            )
                            if failures >= 5:
                                raise
                            await asyncio.sleep(5)
    if missed:
        raise RuntimeError(f"{missed} missing batches, resume required")
    print("pass finished", flush=True)


if __name__ == "__main__":
    asyncio.run(run())
