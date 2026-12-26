"""Historical switch changes and signed station equivalent load inputs from the national bus."""

import argparse
import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
import json

from epri_national_dispatch_bus.grid_history import CHINA
from .national_case_evidence import ROOT, batches, query, scopes, setup

BASE = "SG_CON_EQLOAD_B"
REL = "SG_CON_EQLOAD_R"
SWITCHES = ("SG_DEV_BREAKER_H_SIGNALCHANGE", "SG_DEV_DIS_H_SIGNALCHANGE")
# Atlas dictionary:types and dictionary:fields. Historical line tables use end identifiers.
METERS = {
    "1101": ("SG_DEV_GENERATOR", "ID"),
    "1108": ("SG_DEV_CONVERGENCELINE", "ID"),
    "1210": ("SG_DEV_ACLINE", "ACLINEEND_ID"),
    "1212": ("SG_DEV_TLINE", "TLINEEND_ID"),
    "1214": ("SG_DEV_ALACLINE", "ALACLINEEND_ID"),
    "1312": ("SG_DEV_TRANSFMWD", "ID"),
    "0154": ("SG_CON_CONVERTER", "ID"),
}
BASE_FIELDS = "ID ST_ID EQ_POINT EQLOAD_STATE VOLTAGE_TYPE SCENE_ID ON_TIME OFF_TIME".split()
REL_FIELDS = "ID DEV_ID OBJ_TYPE SYMBOL".split()


async def events(session, day):
    stop = day + timedelta(days=1)
    if stop > datetime.now(CHINA).date():
        raise ValueError("Historical day required")
    for table in SWITCHES:
        path = ROOT / (table + "-" + str(day) + ".json")
        filters = [dict(field="TIME", op=op, value=str(d) + " 00:00:00") for op, d in (("gte", day), ("lt", stop))]
        doc = await query(session, table, "ID ST_ID TIME DATASOURCE_ID STATUS_VALUE".split(), filters)
        path.with_suffix(".tmp").write_text(json.dumps(doc, allow_nan=False))
        path.with_suffix(".tmp").replace(path)


async def collect(session, point, limit):
    station_ids = set()
    for _, case in scopes():
        station_ids.update(b["station_id"] for b in case["buses"][:limit])
    folder = ROOT / "equivalents" / ("all" if limit is None else str(limit))
    folder.mkdir(parents=True, exist_ok=True)
    base = await batches(session, BASE, "ST_ID", station_ids, size=400, columns=BASE_FIELDS, root=folder)
    members = await batches(session, REL, "ID", [r["ID"] for r in base], columns=REL_FIELDS, root=folder)
    ids = defaultdict(set)
    for row in members:
        kind = str(row["OBJ_TYPE"]).zfill(4)
        if kind in METERS and str(row["DEV_ID"]).startswith(kind):
            ids[kind].add(row["DEV_ID"])
    dt = datetime.fromisoformat(point["time"])
    readings = folder / dt.strftime("%Y%m%d-%H%M")
    readings.mkdir(exist_ok=True)
    for kind, keys in sorted(ids.items()):
        table, field = METERS[kind]
        columns = [field, "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE", point["slot"]]
        await batches(
            session,
            f"{table}_H1_MEA_{dt.year}",
            field,
            keys,
            size=300,
            columns=columns,
            root=readings,
            extra=[
                dict(field="CREATE_TIME", op="eq", value=dt.strftime("%Y-%m-%d %H:00:00")),
                dict(
                    field="MEAS_TYPE",
                    op="in",
                    value=["00002001", "00002002"] + (["00005004"] if kind == "1312" and limit is None else []),
                ),
            ],
        )


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--stations-per-grid", type=int)
    parser.add_argument("--events", action="store_true")
    args = parser.parse_args()
    point = json.loads((ROOT / "snapshot.json").read_text())
    async with setup() as session:
        if args.events:
            day = datetime.fromisoformat(point["time"]).date()
            await events(session, day - timedelta(days=1))
            await events(session, day)
        else:
            await collect(session, point, args.stations_per_grid)


def load_events(point, day):
    records = []
    jobs = {}
    for table in SWITCHES:
        path = ROOT / (table + "-" + day + ".json")
        if not path.exists():
            continue
        doc = json.loads(path.read_text())
        if doc["source"] != point["source"] or doc["table"] != table:
            raise ValueError("Unrelated switch records")
        jobs[doc["job_id"]] = {k: doc[k] for k in ("table", "retrieved", "filters")}
        for row in doc["rows"]:
            if datetime.fromtimestamp(int(row["TIME"]) / 1000, CHINA).date().isoformat() != day:
                raise ValueError("Switch event outside historical day")
            records.append(dict(row, _job=doc["job_id"]))
    return records, jobs


def load_equivalents(point):
    from epri_national_dispatch_bus.operating_inputs import signed_pairs

    at = datetime.fromisoformat(point["time"])
    by_station = defaultdict(list)
    jobs = {}
    queried = set()

    def coverage(items):
        return (sum(bool(r["signed_sums"]) for r in items), sum(bool(r["components"]) for r in items))

    for folder in (ROOT / "equivalents" / "all", ROOT / "equivalents" / "2"):
        meters = defaultdict(list)
        base = defaultdict(list)
        links = defaultdict(list)
        lookup = {f"{table}_H1_MEA_{at.year}": field for table, field in METERS.values()}
        paths = [*folder.glob("SG_*/*.json"), *(folder / at.strftime("%Y%m%d-%H%M")).glob("SG_*/*.json")]
        requested = set()
        linked = set()
        measured = set()
        for f in sorted(paths):
            doc = json.loads(f.read_text())
            table = doc["table"]
            if doc["source"] != point["source"] or table != f.parent.name:
                raise ValueError("Unrelated equivalent load input")
            job = doc["job_id"]
            jobs[job] = dict(table=table, retrieved=doc["retrieved"])
            field = {BASE: "ST_ID", REL: "ID"}.get(table, lookup.get(table))
            keys = doc["filters"][0]
            if not field or keys["field"] != field or keys["op"] != "in":
                raise ValueError("Invalid equivalent load query")
            ids = set(keys["value"])
            if table == BASE:
                requested.update(ids)
            elif table == REL:
                linked.update(ids)
            else:
                measured.update(ids)
            for row in doc["rows"]:
                key = str(row[field])
                if key not in ids:
                    raise ValueError("Unexpected equivalent load identity")
                if table not in (BASE, REL) and (
                    str(row["CREATE_TIME"]) != str(int(at.replace(minute=0).timestamp() * 1000))
                    or point["slot"] not in row
                ):
                    raise ValueError("Wrong equivalent load observation time")
                target = base if table == BASE else links if table == REL else meters
                target[key].append(dict(row, _job=job))
        # Prefer complete queried compositions over an in-progress larger batch.
        for station, rows in base.items():
            candidates = []
            for row in rows:
                components = links[str(row["ID"])]
                samples = {str(r["DEV_ID"]): meters.get(str(r["DEV_ID"]), []) for r in components}
                sums = signed_pairs(components, samples, at)
                if str(row["ID"]) not in linked:
                    sums["gaps"] = ["composition_not_queried"]
                elif set(samples) - measured:
                    sums["gaps"].append("meter_not_queried")
                candidates.append(dict(base=row, components=components, samples=samples, **sums))
            if station not in by_station or coverage(candidates) > coverage(by_station[station]):
                by_station[station] = candidates
        queried.update(requested)
    return by_station, queried, jobs


if __name__ == "__main__":
    asyncio.run(main())
