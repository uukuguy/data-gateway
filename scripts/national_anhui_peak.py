"""Capture one Anhui peak hour using the existing first-batch station scope."""

import asyncio
import json
import os
from datetime import datetime
from .national_week_devices import inventory, capture
from .national_week_capture import (
    ROOT,
    OUT,
    DAYS,
    ZONE,
    SOURCE,
    AC,
    save,
    setup,
    scopes,
    SLOTS,
)
from .national_case_snapshot import SOURCE as GRID_SOURCE


async def run():
    os.umask(0o077)
    grid = "安徽电网"
    (gid,) = [i["grid_id"] for i, _ in scopes() if i["name"] == grid]
    points = {}
    for day in DAYS:
        doc = json.loads((ROOT / "days" / f"{day}.json").read_text())
        if doc["source"] != SOURCE:
            raise ValueError("wrong source")
        for r in doc["rows"]:
            if (r["ID"], r["MEAS_TYPE"], r["DATASOURCE_ID"]) != (
                gid,
                "11032001",
                GRID_SOURCE,
            ):
                continue
            t = datetime.fromtimestamp(int(r["CREATE_TIME"]) / 1000, ZONE)
            if t.date() != day or t.minute or t.second:
                raise ValueError("wrong hour")
            for m, k in enumerate(SLOTS):
                points[t.replace(minute=m)] = float(r[k])
    if len(points) != 10080:
        raise ValueError("incomplete week")
    peak = max(points, key=points.get)
    print(peak, points[peak])
    jobs = []
    for base, keys in inventory([grid]).items():
        print(base, len(keys))
        if base in {"SG_DEV_ALACLINE", "SG_DEV_CONVERGENCELINE", "SG_DEV_TLINE"}:
            continue
        size = 90 if base == AC else 150
        ids = sorted(keys)
        jobs.extend(
            (base, ids[i : i + size], i // size) for i in range(0, len(ids), size)
        )
    save(
        OUT / "anhui-peak.json",
        dict(peak=peak.isoformat(), value=points[peak], grid=gid, jobs=jobs),
    )
    print("batches", len(jobs))
    async with setup() as s:
        for base, ids, n in jobs:
            await capture(s, base, ids, peak.date(), peak.hour, n)
    print("done")


if __name__ == "__main__":
    asyncio.run(run())
