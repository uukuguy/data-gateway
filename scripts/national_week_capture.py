"""Resume the 14–20 December historical archive, keeping original source rows."""

import asyncio
from datetime import date, timedelta, datetime
import json
import os
from epri_national_dispatch_bus.private_replay import database
from .national_case_evidence import ROOT, batches, scopes, setup, query
from .national_case_snapshot import ZONE
from .national_operating_inputs import SWITCHES

OUT = ROOT.parent / "week"
DAYS = [date(2026, 12, d) for d in range(14, 21)]
GRIDS = "安徽电网 江苏电网 山东电网 浙江电网 河南电网 湖北电网".split()
PQ = ["00002001", "00002002"]
AC = "SG_DEV_ACLINE"
SE = "SG_CON_SECTION"
SLOTS = [f"V{i:02}" for i in range(60)]
SOURCE = json.loads((ROOT / "snapshot.json").read_text())["source"]


def save(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False))
    tmp.replace(path)


def period(day, field):
    return [
        dict(field=field, op=op, value=str(d) + " 00:00:00")
        for op, d in (("gte", day), ("lt", day + timedelta(days=1)))
    ]


async def fetch(session, name, table, cols, filters, day=None, field="CREATE_TIME"):
    file = OUT / (name + ".json")
    doc = (
        json.loads(file.read_text())
        if file.exists()
        else await query(session, table, cols, filters)
    )
    if (
        doc["source"] != SOURCE
        or doc["table"] != table
        or doc["filters"] != filters
        or doc["columns"] != cols
    ):
        raise ValueError("source or query mismatch")
    for row in doc["rows"]:
        if day and datetime.fromtimestamp(int(row[field]) / 1000, ZONE).date() != day:
            raise ValueError("time mismatch")
        if any(f["op"] == "in" and row[f["field"]] not in f["value"] for f in filters):
            raise ValueError("scope mismatch")
    if not file.exists():
        save(file, doc)
    print(name, len(doc["rows"]), flush=True)
    return doc["rows"]


async def measure(session, name, base, ids, metrics, day, sources=None):
    key = "ACLINEEND_ID" if base == AC else "ID"
    filters = [
        dict(field=key, op="in", value=sorted(ids)),
        *period(day, "CREATE_TIME"),
        dict(field="MEAS_TYPE", op="in", value=metrics),
    ]
    if sources:
        filters.append(dict(field="DATASOURCE_ID", op="in", value=sorted(sources)))
    cols = [key, "DATASOURCE_ID", "CREATE_TIME", "MEAS_TYPE", *SLOTS]
    if base == "SG_CON_CONNECTIONLINE":
        cols.append("PG_ID")
    if base == AC:
        for h in [23, 3, 10, 12, 19] + [
            i for i in range(24) if i not in (23, 3, 10, 12, 19)
        ]:
            hour = [
                filters[0],
                dict(field="CREATE_TIME", op="eq", value=f"{day} {h:02}:00:00"),
                *filters[3:],
            ]
            await fetch(
                session, f"{name}/{day}-{h:02}", base + "_H1_MEA_2026", cols, hour, day
            )
        return
    return await fetch(
        session, f"{name}/{day}", base + "_H1_MEA_2026", cols, filters, day
    )


async def main():
    os.umask(0o077)
    point = json.loads(
        (ROOT.parent / "experiment/pilot/replays/index.json").read_text()
    )
    products = json.loads((ROOT.parent / "observations/products.json").read_text())[
        "items"
    ]
    branches = [i["record"] for i in products if i["kind"] == "branch"]
    sections = [i["record"] for i in products if i["kind"] == "section"]
    assert len(point) == len(branches) == 18
    stations = {
        i["name"]: sorted({b["station_id"] for b in c["buses"]})
        for i, c in scopes()
        if i["name"] in GRIDS
    }
    save(OUT / "stations.json", stations)
    with database((ROOT.parents[1] / "atlas-replay").resolve()) as db:

        def ids(t):
            for (payload,) in db.execute(
                "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
                ("model:" + t,),
            ):
                item = json.loads(payload)
                yield item["attributes"], item["source_codes"]

        tie = {
            r["ID"]
            for r, c in ids("SG_CON_CONNECTIONLINE_B")
            if r["PG1"] in GRIDS or r["PG2"] in GRIDS
        }
        st = set(sum(stations.values(), []))
        conv = {r["ID"] for r, c in ids("SG_CON_CONVERTER_B") if c["ST_ID"] in st}
    print("tie/conv", len(tie), len(conv))
    async with setup() as s:
        for day in reversed(DAYS):
            for t in SWITCHES:
                await fetch(
                    s,
                    f"events/{t}-{day}",
                    t,
                    "ID ST_ID TIME DATASOURCE_ID STATUS_VALUE".split(),
                    period(day, "TIME"),
                    day,
                    "TIME",
                )
        for name, base, keys, metrics, sources in [
            ("ties", "SG_CON_CONNECTIONLINE", tie, PQ, None),
            (
                "sections",
                SE,
                {a["section_id"] for a in sections},
                ["00002001", "00002006", "00002020", "00002021"],
                {a["source"] for a in sections},
            ),
            (
                "branches",
                AC,
                {k for a in branches for k in a["ends"]},
                PQ + ["00002401"],
                {a["source"] for a in branches},
            ),
            ("converters", "SG_CON_CONVERTER", conv, PQ, None),
        ]:
            for day in reversed(DAYS):
                try:
                    await measure(s, name, base, keys, metrics, day, sources)
                except ValueError as exc:
                    print("incomplete", name, day, str(exc)[:160], flush=True)

        for t in ["SG_DEV_BUSBAR_B", "SG_CON_LOAD_B"]:
            cols = json.loads(next((ROOT / t).glob("*.json")).read_text())["columns"]
            await batches(
                s,
                t,
                "ST_ID",
                {k for g in stations.values() for k in g},
                size=300,
                columns=cols,
                root=OUT,
            )


if __name__ == "__main__":
    asyncio.run(main())
