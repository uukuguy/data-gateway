"""Opt-in single-branch replays. Never publish these as verified operating cases."""

from collections import defaultdict
from datetime import datetime
import json
import math
import os
import zipfile

from .national_case_evidence import ROOT
from .national_terminal_sources import window

METRICS = ["00002001", "00002002", "00002401"]
SLOTS = ["V57", "V58", "V59"]


def reading(data, key, source, slot):
    values = []
    for metric in METRICS:
        rows = data[key, source, metric]
        if len(rows) != 1:
            raise ValueError("Missing or duplicate measurement")
        value = rows[0][slot]
        if (
            isinstance(value, bool)
            or value in (None, "")
            or not math.isfinite(float(value))
        ):
            raise ValueError("Not a finite reading")
        values.append(float(value))
    power = complex(*values[:2])
    if values[2] <= 0 or abs(power) == 0:
        raise ValueError("Cannot derive terminal voltage")
    return power, values[2], abs(power) * 1000 / (math.sqrt(3) * values[2])


def replay(line, vn, ends, measured, stamp, source):
    import pandapower as pp

    (param,) = line["parameters"]
    r, x, b = (float(param[k]) for k in ("R", "X", "B"))
    if not all(math.isfinite(y) and y > 0 for y in (r, x, b, vn)):
        raise ValueError("Incomplete positive sequence parameters")
    (s, i, u), (t, j, w) = measured
    if not s.real > 0 > t.real:
        raise ValueError("Inconsistent sending and receiving signs")
    if (s + t).real <= 0:
        raise ValueError("Nonpositive observed active loss")
    if not all(0.9 <= v / vn <= 1.1 for v in (u, w)):
        raise ValueError("Derived voltage outside experiment range")
    # Total branch values, no fictitious length. Normalize on observed sending MVA.
    base = abs(s)
    zb = vn**2 / base
    net = pp.create_empty_network(sn_mva=base)
    start, finish = [pp.create_bus(net, vn_kv=vn, name=key) for key in ends]
    pp.create_ext_grid(net, start, vm_pu=u / vn, name="Measured port reference")
    pp.create_load(
        net, finish, p_mw=-t.real, q_mvar=-t.imag, name="Measured receiving port"
    )
    pp.create_impedance(
        net,
        start,
        finish,
        rft_pu=r / zb,
        xft_pu=x / zb,
        sn_mva=base,
        bf_pu=b * 1e-6 * zb / 2,
        bt_pu=b * 1e-6 * zb / 2,
        name=line["atlas"]["id"],
    )
    pp.runpp(net, numba=False, calculate_voltage_angles=True, init="flat")
    result = net.res_impedance.iloc[0]
    calc = complex(result.p_from_mw, result.q_from_mvar)
    errors = dict(
        sending_pq_relative=abs(calc - s) / abs(s),
        receiving_i_relative=abs(result.i_to_ka * 1000 - j) / j,
        receiving_voltage_relative=abs(net.res_bus.vm_pu.at[finish] * vn - w) / w,
    )
    if not net.converged or not all(math.isfinite(err) for err in errors.values()):
        raise ValueError("Invalid solve")
    net["gateway_quality"] = dict(
        scope="single_branch_experiment",
        real_power_flow_ready=False,
        observation_time=stamp,
        source=source,
        line_id=line["atlas"]["id"],
        units_hypothesis="P MW, Q Mvar, I A, total R/X ohm, total B microS, symmetric pi",
        boundary="sending |V| derived from P,Q,I; receiving measured -P,-Q; no external network",
        measured=[[a.real, a.imag, current, v] for a, current, v in measured],
        raw_parameters=dict(R=r, X=x, B=b),
        errors=errors,
    )
    return net


def run(folder):
    import pandapower as pp

    point = json.loads((ROOT / "snapshot.json").read_text())
    instant = datetime.fromisoformat(point["time"])
    if instant.minute != 59:
        raise ValueError("Experiment requires a snapshot at minute 59")
    table, filters = window(point)
    picks = json.loads((folder / "pick.json").read_text())
    data = defaultdict(list)
    jobs = {}
    for f in (folder / table).glob("*.json"):
        d = json.loads(f.read_text())
        first, hour, metrics, sources = d["filters"]
        if (
            d["source"] != point["source"]
            or d["table"] != table
            or hour != filters[0]
            or metrics != dict(field="MEAS_TYPE", op="in", value=METRICS)
            or first["field"] != "ACLINEEND_ID"
            or sources["field"] != "DATASOURCE_ID"
            or first["op"] != "in"
            or sources["op"] != "in"
        ):
            raise ValueError("Mismatched measurement query")
        for row in d["rows"]:
            key = row["ACLINEEND_ID"], row["DATASOURCE_ID"], row["MEAS_TYPE"]
            if (
                key[0] not in first["value"]
                or key[1] not in sources["value"]
                or key[2] not in METRICS
                or str(row["CREATE_TIME"])
                != str(int(instant.replace(minute=0).timestamp() * 1000))
            ):
                raise ValueError("Mismatched port data")
            data[key].append(row)
            jobs[key] = d["job_id"]
    library = ROOT.parent / "observations"
    catalog = json.loads((library / "catalog.json").read_text())
    output = folder / "replays"
    output.mkdir(exist_ok=True)
    report = []
    for entry in catalog["cases"]:
        grid = entry["name"]
        if grid not in picks:
            continue
        with zipfile.ZipFile(library / (entry["sha256"] + ".zip")) as z:
            layers = {
                a["id"]: float(a["vn_kv"])
                for a in json.loads(z.read("atlas_station_layers.json"))
            }
            lines = {
                item["atlas"]["id"]: item for item in json.loads(z.read("lines.json"))
            }
            meta = json.loads(z.read("manifest.json"))
            if (
                meta["observation_time"] != point["time"]
                or meta["grid_observation"]["source"] != point["source"]
            ):
                raise ValueError("Snapshot mismatch")
        candidates = []
        for _, line_id, source, ends in picks[grid]:
            line = lines[line_id]
            vn = layers[line["atlas"]["from_node"]]
            if (
                vn != layers[line["atlas"]["to_node"]]
                or len(set(ends)) != 2
                or set(ends) != {k["end"]["ID"] for k in line["terminals"]}
                or set(line["gaps"])
                - {"measurement_station_missing", "IMAXLONG_missing", "C_UF_missing"}
                or any(
                    len(k["nodes"]) != 1
                    or k["nodes"][0]["TYPE"] not in ("连接点", "母线")
                    for k in line["terminals"]
                )
            ):
                continue
            try:
                nets = []
                for slot in reversed(SLOTS):
                    stamp = instant.replace(minute=int(slot[1:])).isoformat()
                    if not nets and reading(data, ends[0], source, slot)[0].real < 0:
                        ends = ends[::-1]
                    samples = [reading(data, k, source, slot) for k in ends]
                    net = replay(line, vn, ends, samples, stamp, source)
                    net.gateway_quality.update(
                        grid=grid,
                        observation_sha256=entry["sha256"],
                        measurement_jobs=sorted(
                            {jobs[k, source, m] for k in ends for m in METRICS}
                        ),
                    )
                    nets.append(net)
                if len({n.gateway_quality["measured"][0][0] for n in nets}) < 2:
                    continue
                candidates.append(
                    (max(max(n.gateway_quality["errors"].values()) for n in nets), nets)
                )
            except (ValueError, pp.LoadflowNotConverged):
                continue
        if not candidates:
            continue
        error, nets = min(candidates, key=lambda c: c[0])
        print(grid, len(candidates), round(error, 6), flush=True)
        if error > 0.02:
            continue
        for net in nets:
            name = (
                grid
                + "-单线-"
                + net.gateway_quality["observation_time"][11:16].replace(":", "")
                + ".json"
            )
            file = output / name
            pp.to_json(net, file)
            check = pp.from_json(file)
            pp.runpp(check, numba=False, calculate_voltage_angles=True, init="flat")
            if not check.converged or not math.isclose(
                check.res_ext_grid.p_mw.at[0], net.res_ext_grid.p_mw.at[0], abs_tol=1e-8
            ):
                raise ValueError("Reload mismatch")
            report.append(dict(file=name, **net.gateway_quality))
    (output / "index.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    )


if __name__ == "__main__":
    os.umask(0o077)
    run(ROOT.parent / "experiment" / "pilot")
