"""Collect generator P/Q and transformer tap positions at the archived common minute."""

import asyncio
import hashlib
from collections import defaultdict
from datetime import datetime
import json

from epri_national_dispatch_bus.private_replay import database
from .national_case_evidence import ATLAS, ROOT, batches, scopes, setup

WD = "SG_DEV_TRANSFMWD_B"
GEN = "SG_DEV_GENERATOR_B"
METRICS = {WD: ["00005004"], GEN: ["00002001", "00002002"]}


def generators():
    stations = {r["station_id"] for _, c in scopes() for r in c["buses"]}
    with database(ATLAS.resolve()) as db:
        for (raw,) in db.execute(
            "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
            ("model:" + GEN,),
        ):
            item = json.loads(raw)
            r = item["attributes"]
            station = item["source_codes"].get("ST_ID") or r["ST_ID"]
            if station in stations:
                yield str(r["ID"]), station


def plan(point, base):
    dt = datetime.fromisoformat(point["time"])
    if (
        dt.utcoffset().total_seconds() != 28800
        or point["slot"] != dt.strftime("V%M")
        or dt.second
        or dt.microsecond
    ):
        raise ValueError("Invalid common minute")
    folder = ROOT / "device_point" / dt.strftime("%Y%m%d-%H%M")
    table = base[:-2] + "_H1_MEA_" + str(dt.year)
    cols = ["ID", "CREATE_TIME", "DATASOURCE_ID", "MEAS_TYPE", point["slot"]]
    extra = [
        dict(field="CREATE_TIME", op="eq", value=dt.strftime("%Y-%m-%d %H:00:00")),
        dict(field="MEAS_TYPE", op="in", value=METRICS[base]),
    ]
    return folder, table, cols, extra


async def collect():
    point = json.loads((ROOT / "snapshot.json").read_text())
    async with setup() as session:
        for base in (GEN, WD):
            folder, table, cols, extra = plan(point, base)
            folder.mkdir(parents=True, exist_ok=True)
            ids = (
                {k for k, _ in generators()}
                if base == GEN
                else {
                    r["ID"]
                    for file in (ROOT / WD).glob("*.json")
                    for r in json.loads(file.read_text())["rows"]
                }
            )
            if not ids:
                raise ValueError("Empty device inventory")
            await batches(
                session,
                table,
                "ID",
                ids,
                size=500,
                columns=cols,
                extra=extra,
                root=folder,
            )


if __name__ == "__main__":
    asyncio.run(collect())


def load_points(point, jobs):
    """Keep every measurement by provenance, only pair unique finite values."""
    import math

    by_station = defaultdict(list)
    by_winding = defaultdict(list)
    requested = {}
    generators_by_station = defaultdict(set)
    station_by_id = {}
    for key, station in generators():
        if station_by_id.setdefault(key, station) != station:
            raise ValueError("Ambiguous generator station")
        generators_by_station[station].add(key)
    stamp = datetime.fromisoformat(point["time"])
    hour = str(int(stamp.replace(minute=0).timestamp() * 1000))
    for base in (GEN, WD):
        folder, table, cols, extra = plan(point, base)
        checked = requested[base] = set()
        for path in sorted((folder / table).glob("*.json")):
            doc = json.loads(path.read_text())
            first, *rest = doc["filters"]
            ids = set(first["value"])
            if (
                first["field"] != "ID"
                or first["op"] != "in"
                or rest != extra
                or doc["columns"] != cols
                or doc["source"] != point["source"]
                or doc["table"] != table
                or checked.intersection(ids)
            ):
                raise ValueError("Device point batch mismatch")
            checked.update(ids)
            jobs[doc["job_id"]] = dict(
                table=table,
                retrieved=doc["retrieved"],
                sha256=hashlib.sha256(path.read_bytes()).hexdigest(),
            )
            grouped = defaultdict(lambda: defaultdict(list))
            for r in doc["rows"]:
                if (
                    r["ID"] not in ids
                    or str(r["CREATE_TIME"]) != hour
                    or r["MEAS_TYPE"] not in METRICS[base]
                ):
                    raise ValueError("Device point row mismatch")
                grouped[r["ID"], r["DATASOURCE_ID"]][r["MEAS_TYPE"]].append(
                    r[point["slot"]]
                )
            for (key, source), values in grouped.items():
                row = dict(
                    device=key,
                    source=source,
                    time=point["time"],
                    _job=doc["job_id"],
                    raw=dict(values),
                )
                try:
                    if source and all(
                        len(values[m]) == 1
                        and not isinstance(values[m][0], bool)
                        and math.isfinite(float(values[m][0]))
                        for m in METRICS[base]
                    ):
                        row["values"] = {m: values[m][0] for m in METRICS[base]}
                except (ValueError, TypeError, OverflowError):
                    pass
                if base == GEN:
                    row["station"] = station_by_id[key]
                    by_station[row["station"]].append(row)
                else:
                    by_winding[key].append(row)

    def select(stations, transformers):
        gen_ids = {k for s in stations for k in generators_by_station[s]}
        windings = {str(w["ID"]) for t in transformers for w in t["windings"]}
        gens = [r for s in sorted(stations) for r in by_station[s]]
        taps = [r for w in sorted(windings) for r in by_winding[w]]
        counts = dict(
            generator_inventory=len(gen_ids),
            generators_queried=len(gen_ids & requested[GEN]),
            generators_with_pq=len({r["device"] for r in gens if "values" in r}),
            taps_queried=len(windings & requested[WD]),
            windings_with_tap=len({r["device"] for r in taps if "values" in r}),
        )
        return counts, dict(generators=gens, taps=taps)

    return select
