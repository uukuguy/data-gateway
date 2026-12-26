"""Offline AH16 preflight. Compare a 500 kV cut with observed winding ports."""

import json
import os
from collections import defaultdict
from datetime import datetime
from statistics import mean
from .audit_anhui_boundary import (
    OUT,
    ROOT,
    SOURCE,
    read,
    valid,
    save,
    records,
    ENDS,
    LINE,
    atlas_fingerprint,
)
from .national_anhui_registry import DIR
from .national_anhui_local import ST
from epri_national_dispatch_bus.ah4 import build


def run():

    os.umask(0o077)
    folder = OUT / "anhui-scale"
    plan = json.loads((folder / "v2-plan.json").read_text())
    cut = json.loads((folder / "v2-pq-16.json").read_text())
    c = plan["candidates"][0]
    t = datetime.fromisoformat(plan["probe"])
    source = plan["source_id"]
    if (
        cut["atlas"] != atlas_fingerprint()
        or cut["probe"] != plan["probe"]
        or cut["missing"][source]
    ):
        raise ValueError("Invalid boundary")
    paths = set(cut["files"]) | set(
        json.loads((OUT / "anhui-coverage.json").read_text())["files"]
    )
    values = defaultdict(set)
    for path in sorted(paths):
        f = OUT / path
        d = read(f) if f.suffix == ".gz" else json.loads(f.read_text())
        if d["source"] != SOURCE:
            raise ValueError("Origin mismatch")
        for r in d["rows"]:
            if r["DATASOURCE_ID"] == source and int(r["CREATE_TIME"]) == int(
                t.replace(minute=0).timestamp() * 1000
            ):
                v = r[f"V{t.minute:02}"]
                values[r.get("ACLINEEND_ID", r.get("ID")), r["MEAS_TYPE"]].add(
                    float(v) if valid(v) else None
                )

    def pq(k):
        (p,) = values[k, "00002001"]
        (q,) = values[k, "00002002"]
        if p is None or q is None:
            raise ValueError("Invalid PQ")
        return [p, q]

    def index(table):
        return {r["ID"]: r for r in records(ROOT / table)}

    lines = index(LINE)
    params = index("SG_DEV_ACLINE_P")
    ports = {(r["LINE_ID"], r["ST_ID"]): r["ID"] for r in records(ROOT / ENDS)}
    wd = index("SG_DEV_TRANSFMWD_B")
    bars = defaultdict(dict)
    for r in records(DIR / "SG_DEV_BUSBAR_B"):
        if (
            r["ST_ID"] in c["stations_500"]
            and r["VOLTAGE_TYPE"] == 1003
            and r["RUNNING_STATE"] == 1003
        ):
            v = values[r["ID"], "00002202"]
            if len(v) == 1 and None not in v and min(v) > 0:
                bars[r["ST_ID"]][r["ID"]] = min(v)
    stations = {
        s: dict(name=s, kv=mean(bars[s].values()), bars=bars[s])
        for s in c["stations_500"]
    }
    model = dict(
        source=source,
        time=t.isoformat(),
        stations=stations,
        slack=ST[0],
        boundary=[],
        lines=[],
        evidence=sorted(paths),
    )
    terms = defaultdict(list)

    def add(k, st, layer, table):
        p, q = pq(k)
        terms[st, layer].append((p, q))
        if layer == 1003:
            model["boundary"].append(
                dict(id=k, station=st, p=p, q=q, name=k, table=table)
            )

    for k in c["line_ids"]:
        r = lines[k]
        a, b = r["START_ST_ID"], r["END_ST_ID"]
        ids = [ports[k, s] for s in (a, b)]
        for s, i in zip((a, b), ids, strict=True):
            terms[s, 1003].append(pq(i))
        model["lines"].append(
            dict(
                id=k,
                name=r["NAME"],
                a=a,
                b=b,
                ends=ids,
                km=float(r["LENGTH"]),
                observed=[pq(i) for i in ids],
                **{x: float(params[k][x]) for x in "RXB"},
            )
        )
    for k, (i,) in cut["terminals"].items():
        r = lines[k]
        (st,) = [
            s for s in (r["START_ST_ID"], r["END_ST_ID"]) if ports.get((k, s)) == i
        ]
        add(i, st, r["VOLTAGE_TYPE"], ENDS)
    for k in c["windings"] + plan["probe_checks"]["other_hv_windings"]:
        r = wd[k]
        add(k, r["ST_ID"], r["VOLTAGE_TYPE"], "SG_DEV_TRANSFMWD_B")
    sums = {
        f"{s}@{v}": [sum(x) for x in zip(*pairs)]
        for (s, v), pairs in terms.items()
        if v in (1003, 1005)
    }
    print(
        len(stations),
        len(model["lines"]),
        len(model["boundary"]),
        sorted(sums.items(), key=lambda x: -abs(x[1][0]))[:5],
    )
    solve_check(model, folder / "backbone-check.json", sums)
    converter = "01139901000058"
    solve_check(dict(model, slack=converter), folder / "converter-slack.json", sums)
    for idx, part in enumerate(split_at(model, converter)):
        print("AC component", idx, len(part["stations"]), len(part["lines"]))
        solve_check(
            part,
            folder / f"ac-component-{idx}.json",
            {k: v for k, v in sums.items() if k.split("@")[0] in part["stations"]},
        )


def split_at(model, converter):
    import networkx as nx

    g = nx.Graph()
    g.add_nodes_from(model["stations"])
    g.add_edges_from((r["a"], r["b"]) for r in model["lines"])
    g.remove_node(converter)
    for group in sorted(nx.connected_components(g), key=lambda x: -len(x)):
        ports = [r for r in model["boundary"] if r["station"] in group]
        lines = []
        for r in model["lines"]:
            if converter not in (r["a"], r["b"]):
                if r["a"] in group:
                    lines.append(r)
                continue
            j = int(r["a"] == converter)
            st = (r["a"], r["b"])[j]
            if st in group:
                p, q = r["observed"][j]
                ports.append(
                    dict(
                        id=r["ends"][j],
                        station=st,
                        p=p,
                        q=q,
                        name=r["name"],
                        table=ENDS,
                    )
                )
        yield dict(
            model,
            slack=model["slack"] if model["slack"] in group else min(group),
            stations={s: model["stations"][s] for s in sorted(group)},
            boundary=ports,
            lines=lines,
        )


def solve_check(model, path, sums):
    import pandapower as pp

    stations = model["stations"]
    net = build(model)
    del net["gateway_quality"]
    net.name = "AH16 500 kV preflight only"
    net.ext_grid.at[0, "name"] = model["slack"] + " 数值平衡点"
    pp.runpp(net, algorithm="nr", numba=False)
    if not net.converged or net.res_bus.vm_pu.isna().any():
        raise ValueError("Unsolved")
    errors = {}
    for line, row in zip(model["lines"], net.res_line.itertuples(), strict=True):
        for i, (p, q), a, b in zip(
            line["ends"],
            line["observed"],
            [row.p_from_mw, row.p_to_mw],
            [row.q_from_mvar, row.q_to_mvar],
            strict=True,
        ):
            errors[i] = [a - p, b - q]
    stats = dict(
        slack_mw=net.res_ext_grid.p_mw.at[0],
        slack_mvar=net.res_ext_grid.q_mvar.at[0],
        max_p_error=max(abs(x[0]) for x in errors.values()),
        max_voltage_error_kv=max(
            abs(net.res_bus.vm_pu.at[i] * 500 - stations[s]["kv"])
            for i, s in net.bus.source_id.items()
        ),
    )
    print(stats)
    save(
        path,
        dict(
            scope="500kV diagnostic only, no switch or shunt reconstruction",
            engine=pp.__version__,
            real_power_flow_ready=False,
            model=model,
            port_sums=sums,
            errors=errors,
            stats=stats,
        ),
    )


if __name__ == "__main__":
    run()
