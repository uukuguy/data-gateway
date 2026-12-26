"""Open national observations as a pandapower line topology. No scenario or synthetic injections."""

import hashlib
import json
import math
from pathlib import Path
import re
import zipfile

DEFAULT_LIBRARY = Path("runtime/national-grid-cases/observations")
SCHEMA = "national-grid-observations/1"


def open_grid(name, library=DEFAULT_LIBRARY):
    """Open a grid by exact name, unique short name or code from the private observation library."""
    folder = Path(library)
    doc = json.loads((folder / "catalog.json").read_text())
    if (
        doc.get("schema") != SCHEMA
        or doc.get("demo_only")
        or not doc.get("atlas_fingerprint")
    ):
        raise ValueError("只接受国调原始观测资料库")
    matches = [
        r
        for r in doc["cases"]
        if name in (r["grid_id"], r["name"], r["name"].removesuffix("电网"))
    ]
    if len(matches) != 1:
        raise ValueError("请指定唯一的电网名称或原码")
    row = matches[0]
    key = row["sha256"]
    if not re.fullmatch("[a-f0-9]{64}", key):
        raise ValueError("Invalid observation id")
    return from_observations(
        folder / (key + ".zip"),
        key,
        row["case_id"],
        row["grid_id"],
        doc["atlas_fingerprint"],
    )


def _transformer_tables(rows, layers):
    """Preserve source records separately from solver branches."""
    import pandas as pd

    equipment, windings, tests = [], [], []
    station_layers = {
        (s["station_id"], str(s["voltage_code"])) for s in layers.values()
    }
    for row in rows:
        base = row["base"]
        key, station = str(base["ID"]), str(base["ST_ID"])
        equipment.append(dict(base, parameter_gaps=",".join(row["gaps"])))
        for table, records in row["parameters"].items():
            for test in records:
                if str(test["ID"]) != key:
                    raise ValueError("Transformer test identity mismatch")
                tests.append(dict(test, source_table=table))
        parts = row["windings"]
        links = row.get("connections")
        if links is not None and len(links) != len(parts):
            raise ValueError("Incomplete winding topology evidence")
        for index, part in enumerate(parts):
            if str(part["TRANSFM_ID"]) != key:
                raise ValueError("Winding parent mismatch")
            link = links[index] if links is not None else None
            if link and str(part["ID"]) != link["winding_id"]:
                raise ValueError("Winding topology identity mismatch")
            node = link["node_id"] if link else None
            gap = link["gap"] if link else "topology_not_queried"
            if node is not None:
                ports = link["links"]
                if (
                    gap
                    or len(ports) != 1
                    or str(ports[0]["ID"]) != str(part["ID"])
                    or len(link["nodes"]) != 1
                    or str(link["nodes"][0]["ID"]) != node
                    or [
                        str(ports[0][p])
                        for p in ("FIRST_NODE_ID", "SECOND_NODE_ID")
                        if ports[0].get(p) and str(ports[0][p]).strip("0 ")
                    ]
                    != [node]
                ):
                    raise ValueError("Unverified winding node")
            if str(part["ST_ID"]) != station:
                node, gap = None, "station_mismatch"
            windings.append(
                dict(
                    part,
                    node_id=node,
                    topology_gap=gap,
                    first_node_raw=link["links"][0].get("FIRST_NODE_ID")
                    if link and len(link["links"]) == 1
                    else None,
                    second_node_raw=link["links"][0].get("SECOND_NODE_ID")
                    if link and len(link["links"]) == 1
                    else None,
                    in_station_layer=(station, str(part["VOLTAGE_TYPE"]))
                    in station_layers
                    and str(part["ST_ID"]) == station,
                )
            )
    return {
        "source_transformers": pd.DataFrame(equipment),
        "source_windings": pd.DataFrame(windings),
        "source_transformer_tests": pd.DataFrame(tests),
    }


def _equivalent_candidates(rows, stamp):
    import pandas as pd

    values = []
    for row in rows:
        if (
            row["time"] != stamp
            or row["gaps"]
            or row["injection_verified"] is not False
        ):
            continue
        base = row["base"]
        for pair in row["signed_sums"]:
            p, q = (pair["values"][m] for m in ("00002001", "00002002"))
            if not pair["source"] or not all(
                type(v) in (float, int) and math.isfinite(v) for v in (p, q)
            ):
                raise ValueError("Invalid equivalent load observation")
            values.append(
                [
                    str(base["ID"]),
                    str(base["ST_ID"]),
                    str(base["VOLTAGE_TYPE"]),
                    pair["source"],
                    stamp,
                    len(row["components"]),
                    p,
                    q,
                ]
            )
    return pd.DataFrame(
        values,
        columns=[
            "equivalent_id",
            "station_id",
            "voltage_code",
            "source",
            "time",
            "members",
            "p_raw",
            "q_raw",
        ],
    )


def from_observations(path, sha256, case_id, grid_id, atlas):
    import pandapower as pp
    import pandas as pd

    with Path(path).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise ValueError("Observation digest mismatch")
        with zipfile.ZipFile(stream) as z:
            meta = json.loads(z.read("manifest.json"))
            if (
                meta.get("schema") != SCHEMA
                or meta.get("demo_only")
                or meta.get("case_id") != case_id
                or meta.get("grid_id") != grid_id
                or meta.get("atlas_fingerprint") != atlas
                or "demo-assumptions.json" in z.namelist()
                or "scenario" in meta
            ):
                raise ValueError("Observation identity mismatch")
            layers = {
                r["id"]: r for r in json.loads(z.read("atlas_station_layers.json"))
            }
            equipment = _transformer_tables(
                json.loads(z.read("transformers.json")), layers
            )
            candidates = _equivalent_candidates(
                json.loads(z.read("equivalents.json")), meta["observation_time"]
            )
            records = json.loads(z.read("lines.json"))
            pairs = json.loads(z.read("paired_lines.json"))
            points = (
                json.loads(z.read("device_points.json"))
                if "device_points.json" in z.namelist()
                else {}
            )
    nodes = {}
    lines = []
    seen = set()
    for record in records:
        line = record["atlas"]
        key = line["id"]
        if key in seen:
            raise ValueError("Duplicate line")
        seen.add(key)
        if len(record["base"]) != 1 or len(record["terminals"]) != 2:
            continue
        base = record["base"][0]
        if (
            str(base["ID"]) != key
            or str(base["VOLTAGE_TYPE"]) != str(line["voltage_code"])
            or str(base["RUNNING_STATE"]) != str(line["running_code"])
        ):
            continue
        endpoints = {}
        for t in record["terminals"]:
            end = t["end"]
            if (
                len(t["nodes"]) != 1
                or len(t["links"]) != 1
                or str(end["LINE_ID"]) != key
            ):
                continue
            link = t["links"][0]
            node = str(t["nodes"][0]["ID"])
            ports = [
                str(link[k])
                for k in ("FIRST_NODE_ID", "SECOND_NODE_ID")
                if link.get(k) and str(link[k]).strip("0 ")
            ]
            if str(link["ID"]) == str(end["ID"]) and ports == [node]:
                endpoints[str(end["ST_ID"])] = (node, str(end["ID"]))
        a, b = (str(base[k]) for k in ("START_ST_ID", "END_ST_ID"))
        if len(endpoints) != 2 or a not in endpoints or b not in endpoints:
            continue
        (u, e1), (v, e2) = endpoints[a], endpoints[b]
        if u == v or e1 == e2:
            continue
        left, right = layers[line["from_node"]], layers[line["to_node"]]
        if (
            a != left["station_id"]
            or b != right["station_id"]
            or left["vn_kv"] != right["vn_kv"]
            or any(
                str(r["voltage_code"]) != str(line["voltage_code"])
                for r in (left, right)
            )
        ):
            continue
        for node, layer in ((u, left), (v, right)):
            identity = (layer["station_id"], layer["vn_kv"])
            if nodes.setdefault(node, identity) != identity:
                raise ValueError("Conflicting source node assignments")
        params = record["parameters"]
        raw = params[0] if len(params) == 1 and str(params[0]["ID"]) == key else {}
        lines.append((base, u, v, e1, e2, raw))
    if not lines:
        raise ValueError("没有可核对两端节点的真实线路")
    net = pp.create_empty_network(name=meta["name"])
    indices = dict(
        zip(
            nodes,
            pp.create_buses(
                net,
                len(nodes),
                vn_kv=[v[1] for v in nodes.values()],
                name=list(nodes),
                source_id=list(nodes),
                station_id=[v[0] for v in nodes.values()],
            ),
        )
    )
    nan = math.nan
    net["f_hz"] = None
    net["sn_mva"] = None
    pp.create_lines_from_parameters(
        net,
        from_buses=[indices[r[1]] for r in lines],
        to_buses=[indices[r[2]] for r in lines],
        length_km=nan,
        r_ohm_per_km=nan,
        x_ohm_per_km=nan,
        c_nf_per_km=nan,
        max_i_ka=nan,
        g_us_per_km=nan,
        name=[r[0]["NAME"] for r in lines],
        source_id=[r[0]["ID"] for r in lines],
        start_end_id=[r[3] for r in lines],
        finish_end_id=[r[4] for r in lines],
    )
    net.line["source_LENGTH"] = [r[0].get("LENGTH") for r in lines]
    for field in ("R", "X", "B", "C_UF", "IMAXLONG"):
        net.line["source_" + field] = [r[5].get(field) for r in lines]
    ends = {str(r[0]["ID"]): (r[3], r[4]) for r in lines}
    observed = []
    for pair in pairs:
        if pair["line_id"] not in ends or pair["time"] != meta["observation_time"]:
            continue
        if tuple(e["id"] for e in pair["ends"]) != ends[pair["line_id"]]:
            continue
        for e in pair["ends"]:
            p, q = (float(e["values"][m]) for m in ("00002001", "00002002"))
            if math.isfinite(p) and math.isfinite(q):
                observed.append(
                    [
                        pair["line_id"],
                        e["id"],
                        pair["source"],
                        pair["time"],
                        p,
                        q,
                        math.hypot(p, q),
                    ]
                )
    net["observed_pq"] = pd.DataFrame(
        observed,
        columns=[
            "line_id",
            "terminal_id",
            "source",
            "time",
            "p_raw",
            "q_raw",
            "pq_magnitude",
        ],
    )
    net.update(equipment)
    for table, source, metrics in (
        (
            "observed_generator_pq",
            "generators",
            {"p_raw": "00002001", "q_raw": "00002002"},
        ),
        ("observed_winding_taps", "taps", {"tap_raw": "00005004"}),
    ):
        rows = []
        for sample in points.get(source, []):
            if sample["time"] != meta["observation_time"]:
                raise ValueError("Inconsistent device observation time")
            if "values" not in sample:
                continue
            values = {
                field: float(sample["values"][code]) for field, code in metrics.items()
            }
            if not sample["source"] or not all(
                math.isfinite(v) for v in values.values()
            ):
                raise ValueError("Invalid device measurement")
            rows.append(
                dict(
                    device=sample["device"],
                    source=sample["source"],
                    time=sample["time"],
                    station=sample.get("station"),
                    job=sample["_job"],
                    **values,
                )
            )
        net[table] = pd.DataFrame(
            rows, columns=["device", "source", "time", "station", "job", *metrics]
        )
    net["equivalent_pq_candidates"] = candidates
    net["gateway_quality"] = dict(
        case_id=case_id,
        grid_id=grid_id,
        observation_sha256=sha256,
        observation_time=meta["observation_time"],
        demo_only=False,
        real_power_flow_ready=False,
        device_coverage=meta.get("counts", {}),
        source_transformers=len(net.source_transformers),
        source_windings=len(net.source_windings),
        windings_with_unique_node=int(net.source_windings["node_id"].notna().sum())
        if len(net.source_windings)
        else 0,
        equivalent_pq_candidates=len(candidates),
        injection_verified=False,
        excluded_lines=len(records) - len(lines),
        scope="仅台账在运交流线路端点。主变、绕组、试验表为原始资料，等值负荷同源和值仅为候选。未接入站内开关、主变、边界或注入。未转换阻抗基准。",
    )
    return net


def main():
    import argparse
    from pandapower.topology import create_nxgraph

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grid")
    args = parser.parse_args()
    net = open_grid(args.grid)
    graph = create_nxgraph(net, calc_branch_impedances=False)
    print(
        f"{net.name}  {graph.number_of_nodes()} 个线路端节点，{graph.number_of_edges()} 条线路，"
        f"排除 {net.gateway_quality['excluded_lines']} 条未核实线路。"
    )
    print(
        f"{net.gateway_quality['observation_time']}  {len(net.observed_pq)} 条端点量测（含不同来源）。"
    )
    print(
        f"主变 {len(net.source_transformers)} 台，绕组 {len(net.source_windings)} 条，"
        f"已核实唯一节点 {net.gateway_quality['windings_with_unique_node']} 条，等值负荷候选 {len(net.equivalent_pq_candidates)} 组。"
    )
    print(net.gateway_quality["scope"], "不能用于完整潮流。")


if __name__ == "__main__":
    main()
