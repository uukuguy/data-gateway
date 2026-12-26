"""Anhui peak registry reconciliation and same-source internal branch replay."""

import os
import json
import csv
from collections import Counter, defaultdict
from datetime import datetime
from .national_anhui_registry import DIR
from .national_anhui_compare import read, valid
from .national_week_capture import ROOT, OUT, scopes, save, SOURCE
from .national_week_devices import records
from .national_branch_experiment import reading, replay


def export(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0]))
        w.writeheader()
        w.writerows(rows)


def run():
    os.umask(0o077)
    report = json.loads((OUT / "anhui-coverage.json").read_text())
    if report["planned"] != report["downloaded"]:
        raise ValueError("Incomplete")
    stamp = report["peak"]
    t = datetime.fromisoformat(stamp)
    slot = f"V{t.minute:02}"
    data = defaultdict(list)
    measured = defaultdict(set)
    for f in report["files"]:
        d = read(OUT / f)
        if d["source"] != SOURCE:
            raise ValueError("Source")
        for r in d["rows"]:
            if int(r["CREATE_TIME"]) != int(t.replace(minute=0).timestamp() * 1000):
                raise ValueError("Time")
            k = r[d["filters"][0]["field"]]
            s = r["DATASOURCE_ID"]
            if s:
                data[k, s, r["MEAS_TYPE"]].append(r)
    for (k, s, m), rs in data.items():
        if len(rs) == 1 and valid(rs[0][slot]):
            measured[k, s].add(m)
    pq = {k for (k, s), ms in measured.items() if {"00002001", "00002002"} <= ms}
    volts = {k for (k, s), ms in measured.items() if "00002202" in ms}
    lines = {r["ID"]: r for r in records(ROOT / "SG_DEV_ACLINE_B")}
    tx = {r["ID"]: r for r in records(ROOT / "SG_DEV_PWRTRANSFM_B")}
    for table, index in [("SG_DEV_ACLINE_B", lines), ("SG_DEV_PWRTRANSFM_B", tx)]:
        index.update({r["ID"]: r for r in records(OUT / "anhui-parents" / table)})
    ends = defaultdict(list)
    gaps = []
    for folder in sorted(DIR.glob("SG*")):
        counts = Counter()
        for r in records(folder):
            k = r["ID"]
            parent = r
            if "LINE_ID" in r:
                ends[r["LINE_ID"]].append(r)
                parent = lines.get(r["LINE_ID"], {})
            if "TRANSFM_ID" in r:
                parent = tx.get(r["TRANSFM_ID"], {})
            state = parent.get("RUNNING_STATE")
            ok = k in (volts if "BUSBAR" in folder.name else pq)
            counts[state, ok] += 1
            if not ok:
                gaps.append(
                    dict(
                        table=folder.name,
                        id=k,
                        name=r["NAME"],
                        station=r["ST_ID"],
                        state_or_parent=state,
                        parent=parent.get("ID"),
                        dev_id=r["DEV_ID"],
                        on=r["ON_TIME"],
                        off=r["OFF_TIME"],
                        operate=r.get("OPERATE_DATE"),
                        rated_power=r.get("RATED_POWER"),
                    )
                )
        print(folder.name, counts)
    print("gaps", len(gaps), "dev_id", sum(bool(r["dev_id"]) for r in gaps))
    export("anhui-gaps.csv", gaps)
    (case,) = [c for i, c in scopes() if i["name"] == "安徽电网"]
    volts_by_bus = {b["id"]: b["vn_kv"] for b in case["buses"]}
    params = defaultdict(list)
    for r in records(ROOT / "SG_DEV_ACLINE_P"):
        params[r["ID"]].append(r)
    src = "0021340000"
    rows = []
    reasons = Counter()
    for a in case["lines"]:
        lid = a["id"]
        e = ends[lid]
        if len(e) != 2 or {r["ST_ID"] for r in e} != {
            a[n].split("@")[0] for n in ["from_node", "to_node"]
        }:
            reasons["endpoints"] += 1
            continue
        keys = [r["ID"] for r in e]
        if not all("00002001" in measured[k, src] for k in keys):
            reasons["P missing"] += 1
            continue
        keys.sort(key=lambda k: float(data[k, src, "00002001"][0][slot]), reverse=True)
        p, q = [float(data[k, src, "00002001"][0][slot]) for k in keys]
        status = "opposite" if p > 0 > q else ("zero" if p == q == 0 else "check_sign")
        reasons[status] += 1
        rows.append(
            dict(
                id=lid,
                name=lines[lid]["NAME"],
                kv=volts_by_bus[a["from_node"]],
                source=src,
                time=stamp,
                end1=keys[0],
                end2=keys[1],
                p1=p,
                p2=q,
                sum_p=round(p + q, 5),
                status=status,
            )
        )
    rows.sort(key=lambda r: -r["p1"])
    print(reasons)
    export("anhui-branches.csv", rows)
    import pandapower as pp

    results = []
    for row in [r for r in rows if r["status"] == "opposite"][:10]:
        lid = row["id"]
        keys = [row["end1"], row["end2"]]
        result = dict(
            **row,
            solve="",
            p_calc=None,
            q_calc=None,
            pq_error_pct=None,
            i_error_pct=None,
            v_error_pct=None,
        )
        try:
            measured_pair = [reading(data, k, src, slot) for k in keys]
            net = replay(
                dict(parameters=params[lid], atlas=dict(id=lid)),
                row["kv"],
                keys,
                measured_pair,
                stamp,
                src,
            )
            errors = net["gateway_quality"]["errors"]
            result.update(
                solve="converged",
                p_calc=float(net.res_impedance.iloc[0].p_from_mw),
                q_calc=float(net.res_impedance.iloc[0].q_from_mvar),
                pq_error_pct=100 * float(errors["sending_pq_relative"]),
                i_error_pct=100 * float(errors["receiving_i_relative"]),
                v_error_pct=100 * float(errors["receiving_voltage_relative"]),
            )
            pp.to_json(net, str(OUT / f"anhui-{lid}.json"))
        except (ValueError, pp.LoadflowNotConverged) as exc:
            result["solve"] = str(exc)
        results.append(result)
        print(
            result["name"],
            row["kv"],
            row["p1"],
            row["p2"],
            result["solve"],
            result["pq_error_pct"],
        )
    export("anhui-top10.csv", results)
    save(
        OUT / "anhui-summary.json",
        dict(
            peak=stamp,
            source=src,
            scope=len(case["lines"]),
            counts=dict(reasons),
            top=results,
        ),
    )


if __name__ == "__main__":
    run()
