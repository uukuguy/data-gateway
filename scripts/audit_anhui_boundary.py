"""Reconcile Anhui station boundaries against the local Atlas and historical cache."""

from collections import defaultdict
from datetime import datetime
import json
import os

from epri_national_dispatch_bus.private_replay import database
from .national_case_evidence import ATLAS, LINE, ENDS, atlas_fingerprint
from .national_week_devices import ROOT, OUT, records, SOURCE, save
from .national_anhui_compare import read, valid
from .national_anhui_local import BASE


def observed(rows):
    # Repeated archives of one reading are acceptable only if values agree.
    return all(len(rows.get(metric, ())) == 1 for metric in ("00002001", "00002002"))


def run(plan=None, prefix=""):
    os.umask(0o077)
    plan = plan or json.loads((ROOT.parent / "anhui-scale-candidates.json").read_text())
    t = datetime.fromisoformat(plan["probe"])
    hour = int(t.replace(minute=0).timestamp() * 1000)
    slot = f"V{t.minute:02}"
    ends = defaultdict(set)
    for folder in (ROOT, BASE):
        for r in records(folder / ENDS):
            ends[r["LINE_ID"], r["ST_ID"]].add(r["ID"])
    points = defaultdict(lambda: defaultdict(set))
    paths = sorted(
        (OUT / f"devices/{t:%Y-%m-%d}/SG_DEV_ACLINE").glob(f"{t:%H}-*.json.gz")
    )
    for path in paths:
        d = read(path)
        if d["source"] != SOURCE or d["table"] != "SG_DEV_ACLINE_H1_MEA_2026":
            raise ValueError(path)
        for r in d["rows"]:
            if int(r["CREATE_TIME"]) != hour:
                raise ValueError("Wrong hour")
            if r["DATASOURCE_ID"] and valid(r[slot]):
                points[r["ACLINEEND_ID"], r["DATASOURCE_ID"]][r["MEAS_TYPE"]].add(
                    float(r[slot])
                )
    probe = OUT / "anhui-scale/probe16-rows.json"
    if probe.exists():
        doc = json.loads(probe.read_text())
        if (
            doc["source"] != SOURCE
            or doc["table"] != "SG_DEV_ACLINE_H1_MEA_2026"
            or slot not in doc["columns"]
        ):
            raise ValueError("Probe mismatch")
        for r in doc["rows"]:
            if int(r["CREATE_TIME"]) != hour or not valid(r[slot]):
                raise ValueError("Invalid probe row")
            points[r["ACLINEEND_ID"], r["DATASOURCE_ID"]][r["MEAS_TYPE"]].add(
                float(r[slot])
            )
        paths.append(probe)
    with database(ATLAS.resolve()) as db:
        lines = [
            json.loads(p)["source_codes"]
            for (p,) in db.execute(
                "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
                ("model:" + LINE,),
            )
        ]
    for c in plan["candidates"]:
        nodes = {
            (s, k)
            for v, k in [("500", 1003), ("220", 1005)]
            for s in c["stations_" + v]
        }
        cut = {}
        for r in lines:
            if r["RUNNING_STATE"] != 1003:
                continue
            a, b = (r[k] for k in ("START_ST_ID", "END_ST_ID"))
            inside = [s for s in (a, b) if (s, r["VOLTAGE_TYPE"]) in nodes]
            if len(inside) != 1:
                continue
            ids = ends[r["ID"], inside[0]]
            cut[r["ID"]] = sorted(ids)
        if not set(c["known_cut"]) <= cut.keys():
            raise ValueError("Baseline changed")
        extra = sorted(cut.keys() - set(c["known_cut"]))
        audit = {}
        for source in ("0021340000", "0021990100"):
            missing = [
                k
                for k, ids in cut.items()
                if len(ids) != 1 or not observed(points[ids[0], source])
            ]
            audit[source] = sorted(missing)
            print(
                c["nodes"],
                source,
                "total",
                len(cut),
                "unresolved ends",
                sum(len(v) != 1 for v in cut.values()),
                "missing",
                len(missing),
                "new missing",
                len(set(extra) & set(missing)),
            )
        save(
            OUT / "anhui-scale" / f"{prefix}pq-{c['nodes']}.json",
            dict(
                atlas=atlas_fingerprint(),
                probe=plan["probe"],
                source=SOURCE,
                files=[str(p.relative_to(OUT)) for p in paths],
                terminals=cut,
                additional=extra,
                missing=audit,
            ),
        )


if __name__ == "__main__":
    run()
