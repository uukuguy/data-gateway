"""Cross-check station terminal sums without inferring closed switches."""

import json
import os
from collections import defaultdict
from .national_anhui_local import BASE, ENDS, ST
from .national_week_capture import OUT, SOURCE, save
from .national_week_devices import records
from .national_anhui_compare import read, valid


def run():
    os.umask(0o077)
    c = json.loads((BASE / "coverage.json").read_text())
    ends = {r["ID"]: r["ST_ID"] for r in records(BASE / ENDS)}
    terms = defaultdict(list)
    for r in c["lines"]:
        for k in r["local"]:
            terms[ends[k]].append(k)
    for r in records(BASE / "SG_DEV_TRANSFMWD_B"):
        if r["VOLTAGE_TYPE"] == 1003:
            terms[r["ST_ID"]].append(r["ID"])
    rows = defaultdict(list)
    for d in [read(OUT / p) for p in c["paths"]] + [
        json.loads((BASE / "SG_DEV_TRANSFMWD-hour.json").read_text())
    ]:
        if d["source"] != SOURCE:
            raise ValueError("source")
        for r in d["rows"]:
            if r["DATASOURCE_ID"] == c["source"] and r["MEAS_TYPE"] == "00002001":
                rows[r.get("ACLINEEND_ID", r.get("ID"))].append(r)
    if sum(map(len, terms.values())) != 37:
        raise ValueError("expected 29 line ends and 8 HV windings")
    results = {}
    for st in ST:
        series = []
        for i in range(60):
            slot = f"V{i:02}"
            vals = [
                float(rows[k][0][slot])
                for k in terms[st]
                if len(rows[k]) == 1 and valid(rows[k][0][slot])
            ]
            series.append(
                dict(
                    count=len(vals),
                    sum_mw=sum(vals) if len(vals) == len(terms[st]) else None,
                )
            )
        results[st] = dict(terminals=terms[st], series=series)
        print(
            st, len(terms[st]), series[38], sum(x["sum_mw"] is not None for x in series)
        )
    save(
        BASE / "balance.json",
        dict(
            scope="500kV line and HV winding P only; no switch inference",
            source=c["source"],
            hour=c["stamp"][:13],
            results=results,
        ),
    )


if __name__ == "__main__":
    run()
