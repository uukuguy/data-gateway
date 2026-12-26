"""Offline paired-source diagnostics, 2026-12-18 noon CST. No source substitution."""

import json
import os
from collections import defaultdict
from statistics import median
from .national_anhui_local import BASE
from .national_anhui_compare import read, valid
from .national_week_capture import OUT, SOURCE, save

SOURCES = ("0021340000", "0021990100")
P, Q = "00002001", "00002002"


def summary(values):
    v = sorted(values)
    return dict(n=len(v), median=median(v), maximum=v[-1]) if v else dict(n=0)


def residual(series, terms, source, i):
    values = [series.get((k, source, P, i)) for k in terms]
    if not terms or None in values:
        return None
    return sum(values)


def run():
    os.umask(0o077)
    folder = OUT / "anhui-scale"
    boundary = json.loads((folder / "pq-16.json").read_text())
    ends = {ids[0] for ids in boundary["terminals"].values() if len(ids) == 1}
    stations = json.loads((BASE / "balance.json").read_text())["results"]
    wanted = ends.union(*(r["terminals"] for r in stations.values()))
    from .national_week_devices import records

    pair = {
        r["ID"]
        for r in records(BASE / "SG_DEV_ACLINEEND_B")
        if r["LINE_ID"] == "120134000000000117"
    }
    if len(pair) != 2:
        raise ValueError("Expected two 5308 terminals")
    wanted.update(pair)
    cells = defaultdict(set)

    def add(doc):
        if doc["source"] != SOURCE:
            raise ValueError("Archive source changed")
        seen = set()
        for r in doc["rows"]:
            k = r.get("ACLINEEND_ID", r.get("ID"))
            s, m = r["DATASOURCE_ID"], r["MEAS_TYPE"]
            if k not in wanted or s not in SOURCES or m not in (P, Q):
                continue
            if int(r["CREATE_TIME"]) != 1797566400000 or (k, s, m) in seen:
                raise ValueError("Unexpected hour or duplicate in batch")
            seen.add((k, s, m))
            for i in range(60):
                slot = f"V{i:02}"
                if slot in r:
                    cells[k, s, m, i].add(float(r[slot]) if valid(r[slot]) else None)

    for path in boundary["files"]:
        path = OUT / path
        add(read(path) if path.suffix == ".gz" else json.loads(path.read_text()))
    add(json.loads((BASE / "SG_DEV_TRANSFMWD-hour.json").read_text()))
    series = {
        k: next(iter(v)) for k, v in cells.items() if len(v) == 1 and None not in v
    }
    report = dict(
        conflicting_cells=sum(len(v) > 1 for v in cells.values()),
        boundary={},
        stations={},
    )
    a, b = SOURCES
    for m in (P, Q):

        def diff(k, i, lag=0):
            return abs(series[k, a, m, i] - series[k, b, m, i + lag])

        paired = [k for k in ends if all((k, s, m, 38) in series for s in SOURCES)]
        full = [
            k
            for k in paired
            if all((k, s, m, i) in series for s in SOURCES for i in range(60))
        ]
        report["boundary"][m] = dict(
            at38=summary([diff(k, 38) for k in paired]),
            full_hour=summary([diff(k, i) for k in full for i in range(60)]),
            mean_absolute_by_lag={
                lag: sum(diff(k, i, lag) for k in full for i in range(2, 58))
                / (56 * len(full))
                for lag in range(-2, 3)
            }
            if full
            else {},
        )
    for st, r in stations.items():
        by_source = {}
        for s in SOURCES:
            sums = [residual(series, r["terminals"], s, i) for i in range(60)]
            if s == a:
                for v, ref in zip(sums, r["series"], strict=True):
                    if v != ref["sum_mw"]:
                        raise ValueError("AH4 archived balance mismatch")
            by_source[s] = dict(
                at38=sums[38], absolute=summary([abs(x) for x in sums if x is not None])
            )
        report["stations"][st] = by_source
    report["5308_signed_sum"] = {}
    for s in SOURCES:
        sums = [residual(series, pair, s, i) for i in range(60)]
        complete = [x for x in sums if x is not None]
        report["5308_signed_sum"][s] = dict(
            at38=sums[38],
            negative=sum(x < 0 for x in complete),
            stats=summary(complete),
        )
    save(folder / "source-comparison.json", report)
    print(json.dumps(report))


if __name__ == "__main__":
    run()
