"""Select one Anhui study day offline. Grid load only ranks target times."""

from datetime import datetime, timedelta
import json
import os
from .national_case_snapshot import ROOT, ZONE, SOURCE, scopes
from .national_anhui_compare import valid
from .national_week_capture import OUT, save
from .plan_sgai_scale import build
from .audit_anhui_boundary import run as audit


def select(values):
    if len(values) != 1440 or not all(valid(v) for v in values):
        raise ValueError("Require a complete day")
    lo = min(range(1440), key=values.__getitem__)
    hi = max(range(1440), key=values.__getitem__)
    morning = max(range(420, 601), key=lambda i: values[i] - values[i - 60])
    afternoon = min(range(840, 1020), key=lambda i: values[i] - values[i - 60])
    evening = max(range(1080, 1320), key=values.__getitem__)
    times = sorted(
        [
            (lo, "日谷"),
            (morning, "早间一小时增幅最大"),
            (hi, "日峰"),
            (afternoon, "午后一小时降幅最大"),
            (evening, "晚间峰值"),
        ]
    )
    if any(b - a < 60 for (a, _), (b, _) in zip(times, times[1:])):
        raise ValueError("Overlapping regimes, review day")
    return times


def run():
    os.umask(0o077)
    start = datetime(2026, 12, 18, tzinfo=ZONE)
    grid = next(i["grid_id"] for i, c in scopes() if i["name"] == "安徽电网")
    day = json.loads((ROOT / "days/2026-12-18.json").read_text())
    values = [None] * 1440
    seen = set()
    for r in day["rows"]:
        if (r["ID"], r["MEAS_TYPE"], r["DATASOURCE_ID"]) != (grid, "11032001", SOURCE):
            continue
        t = datetime.fromtimestamp(int(r["CREATE_TIME"]) / 1000, ZONE)
        if (
            t.date() != start.date()
            or t.hour in seen
            or t.minute
            or t.second
            or t.microsecond
        ):
            raise ValueError("Bad hour")
        seen.add(t.hour)
        for j in range(60):
            values[t.hour * 60 + j] = float(r[f"V{j:02}"])
    plan = build(SOURCE, main_only=True)
    c = plan["candidates"][0]
    plan["candidates"] = [c]
    plan["targets"] = []
    for i, label in select(values):
        t = start + timedelta(minutes=i)
        point = dict(
            label=label,
            time=t.isoformat(),
            grid_load=values[i],
            delta_60=values[i] - values[i - 60] if i >= 60 else None,
        )
        plan["targets"].append(point)
        print(point)
    plan.update(grid_id=grid, metric="11032001", version="AH16-candidate-2")
    print(
        c["stations_220"],
        len(c["transformer_ids"]),
        len(c["windings"]),
        len(c["missing_winding_pq"]),
        len(c["internal_220"]),
    )
    audit(plan, "v2-")
    from .national_anhui_registry import DIR
    from .national_week_devices import records
    from .national_anhui_compare import read
    from .national_week_capture import SOURCE as fingerprint
    from collections import defaultdict

    stamp = datetime.fromisoformat(plan["probe"])
    if stamp not in [datetime.fromisoformat(p["time"]) for p in plan["targets"]]:
        raise ValueError("Probe outside target set")
    measures = defaultdict(set)
    for f in json.loads((OUT / "anhui-coverage.json").read_text())["files"]:
        doc = read(OUT / f)
        if doc["source"] != fingerprint:
            raise ValueError("Wrong archive")
        for r in doc["rows"]:
            if (
                r["DATASOURCE_ID"] == SOURCE
                and int(r["CREATE_TIME"])
                == int(stamp.replace(minute=0).timestamp() * 1000)
                and valid(r[f"V{stamp.minute:02}"])
            ):
                measures[r.get("ID")].add(r["MEAS_TYPE"])
    tx = {
        r["ID"]
        for r in records(ROOT / "SG_DEV_PWRTRANSFM_B")
        if r["ST_ID"] in c["stations_500"]
        and r["VOLTAGE_TYPE"] == 1003
        and r["RUNNING_STATE"] == 1003
    }
    wd = {
        r["ID"]
        for r in records(ROOT / "SG_DEV_TRANSFMWD_B")
        if r["TRANSFM_ID"] in tx - set(c["transformer_ids"])
        and r["VOLTAGE_TYPE"] == 1003
    }
    nodes = {
        (s, k) for v, k in [("500", 1003), ("220", 1005)] for s in c["stations_" + v]
    }
    volts = {
        (r["ST_ID"], r["VOLTAGE_TYPE"])
        for r in records(DIR / "SG_DEV_BUSBAR_B")
        if "00002202" in measures[r["ID"]]
    }
    plan["probe_checks"] = dict(
        other_hv_windings=sorted(wd),
        missing_other_pq=sorted(
            k for k in wd if not {"00002001", "00002002"} <= measures[k]
        ),
        missing_voltage_layers=sorted(nodes - volts),
    )
    save(OUT / "anhui-scale/v2-plan.json", plan)


if __name__ == "__main__":
    run()
