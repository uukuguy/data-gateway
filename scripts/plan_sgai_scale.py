"""Offline Anhui station-equivalent shortlist. Never register a solver case."""

import json
from collections import defaultdict
import networkx as nx


def shortlist(graph, seed, banks, target, limits):
    """Grow an induced backbone, then include whole transformer banks per site."""
    stations = set(seed)
    if not nx.is_connected(graph.subgraph(stations)):
        raise ValueError("Disconnected seed")
    low, high, min_lines, max_lines, min_tx, max_tx = limits
    choices = []
    while len(stations) < high:
        inside = graph.subgraph(stations)
        cycles = len(nx.cycle_basis(nx.Graph(inside)))
        sites = sorted(stations & banks.keys(), key=lambda s: (len(banks[s]), s))
        tx = []
        for n, site in enumerate(sites, 1):
            tx.extend(sorted(banks[site]))
            count = len(stations) + n
            if (
                low <= count <= high
                and min_tx <= len(tx) <= max_tx
                and min_lines <= inside.size() <= max_lines
                and cycles
            ):
                lines = sorted(k for _, _, k in inside.edges(keys=True))
                gaps = sorted(
                    k
                    for _, _, k, d in inside.edges(keys=True, data=True)
                    if not d["pq"]
                )
                missing = sorted(
                    k
                    for _, _, k, d in inside.edges(keys=True, data=True)
                    if not d["rxb"]
                )
                choices.append(
                    (
                        (abs(count - target), len(missing), len(gaps), -cycles),
                        dict(
                            nodes=count,
                            stations_500=sorted(stations),
                            stations_220=sites[:n],
                            transformer_ids=tx.copy(),
                            line_ids=lines,
                            independent_cycles=cycles,
                            missing_terminal_pq=gaps,
                            missing_rxb=missing,
                        ),
                    )
                )
        frontier = {v for u in stations for v in graph[u]} - stations
        if not frontier or inside.size() > max_lines:
            break

        def rank(v):
            links = stations.intersection(graph[v])
            edges = [d for u in links for d in graph[v][u].values()]
            return (
                -len(links),
                sum(not (d["pq"] and d["rxb"]) for d in edges),
                -len(graph[v]),
                v,
            )

        stations.add(min(frontier, key=rank))
    if not choices:
        raise ValueError(f"No eligible {target}-node candidate on this path")
    return min(choices, key=lambda x: x[0])[1]


def build(source="0021340000", *, main_only=False):
    from .national_anhui_local import ST
    from .national_anhui_compare import read, valid
    from .national_week_devices import ROOT, OUT, records, scopes

    def rows(table):
        return records(ROOT / ("SG_DEV_" + table))

    pq = defaultdict(set)
    for f in json.loads((OUT / "anhui-coverage.json").read_text())["files"]:
        doc = read(OUT / f)
        field = {
            "SG_DEV_ACLINE_H1_MEA_2026": "ACLINEEND_ID",
            "SG_DEV_TRANSFMWD_H1_MEA_2026": "ID",
        }.get(doc["table"])
        if not field:
            continue
        for r in doc["rows"]:
            if (
                r["CREATE_TIME"] == 1797566400000
                and r["DATASOURCE_ID"] == source
                and valid(r["V38"])
            ):
                pq[r[field]].add(r["MEAS_TYPE"])
    ends = defaultdict(set)
    for r in rows("ACLINEEND_B"):
        if {"00002001", "00002002"} <= pq[r["ID"]]:
            ends[r["LINE_ID"]].add(r["ST_ID"])
    params = {r["ID"] for r in rows("ACLINE_P") if all(valid(r.get(k)) for k in "RXB")}
    layers = defaultdict(set)
    for r in rows("TRANSFMWD_B"):
        layers[r["TRANSFM_ID"], r["ST_ID"]].add(r["VOLTAGE_TYPE"])
    banks = defaultdict(set)
    for r in rows("PWRTRANSFM_B"):
        if (
            r["RUNNING_STATE"] == 1003
            and r["VOLTAGE_TYPE"] == 1003
            and {1003, 1005} <= layers[r["ID"], r["ST_ID"]]
        ):
            banks[r["ST_ID"]].add(r["ID"])
    if main_only:
        eligible = {
            r["ID"]
            for r in rows("PWRTRANSFM_P_THRWINDING")
            if all(
                valid(r.get(f"SHORT_CIR_IMPED_{x}"))
                and valid(r.get(f"SHORT_CIR_LOSS_{x}_KW"))
                for x in "BCD"
            )
        }
        rated = defaultdict(list)
        for r in rows("TRANSFMWD_B"):
            rated[r["TRANSFM_ID"]].append(r)

        def complete(k):
            return (
                k in eligible
                and len(rated[k]) == 3
                and all(
                    valid(r.get(x))
                    for r in rated[k]
                    for x in ("R", "X", "V_RATE", "MVA_RATE")
                )
            )

        banks = {s: ks for s, ks in banks.items() if all(complete(k) for k in ks)}
    graph = nx.MultiGraph()
    case = next(c for i, c in scopes() if i["name"] == "安徽电网")
    if main_only:
        # Require same-source P/Q on every local 220 kV terminal and winding.
        for line in case["lines"]:
            if line["voltage_code"] == 1005 and line["running_code"] == 1003:
                for key in ("from_node", "to_node"):
                    st = line[key].split("@")[0]
                    if st not in ends[line["id"]]:
                        banks.pop(st, None)
        banks = {
            s: ks
            for s, ks in banks.items()
            if all(
                {"00002001", "00002002"} <= pq[r["ID"]] for k in ks for r in rated[k]
            )
        }
    for r in case["lines"]:
        if r["voltage_code"] == r["running_code"] == 1003 and not r["boundary"]:
            u, v = (r[key].split("@")[0] for key in ("from_node", "to_node"))
            k = r["id"]
            if u != v:
                graph.add_edge(u, v, key=k, pq={u, v} <= ends[k], rxb=k in params)

    def audit(candidate):
        nodes = {
            s + "@" + kv + "kV"
            for kv in ("500", "220")
            for s in candidate["stations_" + kv]
        }
        cut = {}
        internal_220 = []
        for line in case["lines"]:
            if line["running_code"] != 1003:
                continue
            u, v = line["from_node"], line["to_node"]
            if (u in nodes) != (v in nodes):
                cut[line["id"]] = (u if u in nodes else v).split("@")[0]
            elif u in nodes and line["voltage_code"] == 1005:
                internal_220.append(line["id"])
        wd = {
            r["ID"]
            for r in rows("TRANSFMWD_B")
            if r["TRANSFM_ID"] in candidate["transformer_ids"]
        }
        candidate.update(
            known_cut=sorted(cut),
            missing_cut_pq=sorted(k for k, s in cut.items() if s not in ends[k]),
            internal_220=sorted(internal_220),
            windings=sorted(wd),
            missing_winding_pq=sorted(
                k for k in wd if not {"00002001", "00002002"} <= pq[k]
            ),
        )
        return candidate

    return dict(
        status="candidate_only",
        real_power_flow_ready=False,
        injection_verified=False,
        thermal_rating_verified=False,
        probe="2026-12-18T12:38:00+08:00",
        source_id=source,
        candidates=[
            audit(shortlist(graph, ST, banks, 16, (15, 20, 18, 30, 2, 6))),
            audit(shortlist(graph, ST, banks, 39, (35, 45, 45, 75, 6, 15))),
        ],
    )


if __name__ == "__main__":
    print(json.dumps(build(), ensure_ascii=False, indent=2))
