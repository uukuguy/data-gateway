"""Replay 60 archived minutes for the same ten high-transfer lines."""

import os
import json
from collections import defaultdict, Counter
from datetime import datetime
from statistics import median
from .national_anhui_business import OUT, ROOT, records, read, reading, replay, export


def run():
    import pandapower as pp

    os.umask(0o077)
    report = json.loads((OUT / "anhui-coverage.json").read_text())
    selected = json.loads((OUT / "anhui-summary.json").read_text())
    if selected["peak"] != report["peak"]:
        raise ValueError("different hour")
    t = datetime.fromisoformat(report["peak"])
    src = selected["source"]
    data = defaultdict(list)
    for f in report["files"]:
        if "SG_DEV_ACLINE/" in f:
            for r in read(OUT / f)["rows"]:
                data[r["ACLINEEND_ID"], r["DATASOURCE_ID"], r["MEAS_TYPE"]].append(r)
    params = defaultdict(list)
    for r in records(ROOT / "SG_DEV_ACLINE_P"):
        params[r["ID"]].append(r)
    rows = []
    for row in selected["top"]:
        lid = row["id"]
        keys = [row["end1"], row["end2"]]
        stats = Counter()
        errs = []
        for m in range(60):
            stamp = t.replace(minute=m).isoformat()
            err = None
            try:
                pair = [reading(data, k, src, f"V{m:02}") for k in keys]
                net = replay(
                    dict(parameters=params[lid], atlas=dict(id=lid)),
                    row["kv"],
                    keys,
                    pair,
                    stamp,
                    src,
                )
                err = 100 * float(
                    net["gateway_quality"]["errors"]["sending_pq_relative"]
                )
                errs.append(err)
                status = "converged"
            except (ValueError, pp.LoadflowNotConverged) as exc:
                status = str(exc)
            stats[status] += 1
            rows.append(
                dict(
                    id=lid,
                    name=row["name"],
                    source=src,
                    time=stamp,
                    status=status,
                    pq_error_pct=err,
                )
            )
        print(row["name"], stats, median(errs) if errs else None)
    export("anhui-hour.csv", rows)


if __name__ == "__main__":
    run()
