"""Compile a private, reproducible four-station replay from the matched source hour."""

import json
import os
import math
import hashlib
from datetime import datetime
from collections import defaultdict
from .national_anhui_local_balance import BASE, ST, OUT, records, read, SOURCE, save
from .national_case_evidence import atlas_fingerprint
from epri_national_dispatch_bus.ah4 import REF, solve
from epri_national_dispatch_bus.grid_case import digest


def inputs():
    c = json.loads((BASE / "coverage.json").read_text())
    if c["stamp"] != REF or c["source"] != "0021340000":
        raise ValueError("wrong scope")
    files = [OUT / p for p in c["paths"]] + [
        BASE / f"SG_DEV_{b}-hour.json" for b in ["BUSBAR", "TRANSFMWD", "SHUNTREACTOR"]
    ]
    vals = defaultdict(list)
    evidence = {}
    for f in files:
        d = read(f) if f.suffix == ".gz" else json.loads(f.read_text())
        if d["source"] != SOURCE or not d["job_id"]:
            raise ValueError("wrong source")
        evidence[d["job_id"]] = hashlib.sha256(f.read_bytes()).hexdigest()
        for r in d["rows"]:
            if int(r["CREATE_TIME"]) != int(
                datetime.fromisoformat(REF).replace(minute=0).timestamp() * 1000
            ):
                raise ValueError("wrong hour")
            if r["DATASOURCE_ID"] == c["source"]:
                vals[r.get("ACLINEEND_ID", r.get("ID")), r["MEAS_TYPE"]].append(r)

    def index(table):
        rows = {}
        for r in records(BASE / table):
            if rows.setdefault(r["ID"], r) != r:
                raise ValueError("ambiguous identity")
        return rows

    stations = index("SG_CON_SUBSTATION_B")
    ends = index("SG_DEV_ACLINEEND_B")
    params = index("SG_DEV_ACLINE_P")
    lines = index("SG_DEV_ACLINE_B")

    def hv(table):
        return [
            r
            for k, r in sorted(index(table).items())
            if r["VOLTAGE_TYPE"] == 1003 and r["ST_ID"] in ST
        ]

    bars = hv("SG_DEV_BUSBAR_B")
    wd = hv("SG_DEV_TRANSFMWD_B")
    reactors = hv("SG_DEV_SHUNTREACTOR_B")
    if set(stations) != set(ST) or (len(bars), len(wd), len(reactors)) != (8, 8, 2):
        raise ValueError("registry")
    selected = {
        k
        for k, line in lines.items()
        if line["VOLTAGE_TYPE"] == 1003 and line["RUNNING_STATE"] == 1003
    }
    if len(selected) != 23 or selected != {x["id"] for x in c["lines"]}:
        raise ValueError("line scope")
    for m in range(60):

        def val(k, metric):
            (row,) = vals[k, metric]
            x = row[f"V{m:02}"]
            if isinstance(x, bool) or not math.isfinite(float(x)):
                raise ValueError("invalid observation")
            return float(x)

        def pq(k):
            return [val(k, "00002001"), val(k, "00002002")]

        r = dict(
            version=1,
            source=c["source"],
            time=datetime.fromisoformat(REF).replace(minute=m).isoformat(),
            evidence=evidence,
            slack=ST[0],
            stations={},
            lines=[],
            boundary=[],
        )
        for st in sorted(ST):
            readings = {
                x["ID"]: val(x["ID"], "00002202") for x in bars if x["ST_ID"] == st
            }
            if len(readings) != 2 or min(readings.values()) <= 0:
                raise ValueError("busbar voltage")
            r["stations"][st] = dict(
                name=stations[st]["NAME"], kv=sum(readings.values()) / 2, bars=readings
            )

        def add(x, table, name):
            k = x["ID"]
            p, q = (
                (0, val(k, "00002002")) if table == "SG_DEV_SHUNTREACTOR_B" else pq(k)
            )
            r["boundary"].append(
                dict(id=k, station=x["ST_ID"], table=table, name=name, p=p, q=q)
            )

        for k in sorted(selected):
            line = lines[k]
            a, b = line["START_ST_ID"], line["END_ST_ID"]
            ports = {e["ST_ID"]: e for e in ends.values() if e["LINE_ID"] == k}
            if set(ports) != {a, b}:
                raise ValueError("terminal mismatch")
            if a in ST and b in ST:
                ids = [ports[x]["ID"] for x in (a, b)]
                z = {f: float(params[k][f]) for f in ("R", "X", "B")}
                if not all(
                    math.isfinite(v) and v > 0 for v in [*z.values(), line["LENGTH"]]
                ):
                    raise ValueError("invalid parameters")
                r["lines"].append(
                    dict(
                        id=k,
                        name=line["NAME"],
                        a=a,
                        b=b,
                        ends=ids,
                        km=line["LENGTH"],
                        observed=[pq(i) for i in ids],
                        **z,
                    )
                )
            else:
                add(ports[a if a in ST else b], "SG_DEV_ACLINEEND_B", line["NAME"])
        for x in wd:
            add(x, "SG_DEV_TRANSFMWD_B", "主变高压侧 " + x["ID"])
        for x in reactors:
            add(x, "SG_DEV_SHUNTREACTOR_B", x["NAME"])
        if len(r["lines"]) != 6 or len(r["boundary"]) != 27:
            raise ValueError("incomplete cut")
        yield r


def run():
    import pandapower as pp

    os.umask(0o077)
    folder = OUT / "SGAI-AH4"
    folder.mkdir(exist_ok=True)
    library = dict(
        atlas=atlas_fingerprint(), source=SOURCE, engine=pp.__version__, items=[]
    )
    for r in inputs():
        net, review = solve(r)
        for line in r["lines"]:
            for end, station in zip(line["ends"], (line["a"], line["b"]), strict=True):
                comparison = next(x for x in review["ends"] if x["id"] == end)
                compensation = sum(
                    x["q"]
                    for x in r["boundary"]
                    if x["station"] == station
                    and x["table"] == "SG_DEV_SHUNTREACTOR_B"
                    and x["name"] == line["name"] + "高抗"
                )
                comparison["reactor_mvar"] = compensation
                comparison["delta_q_with_reactor"] = (
                    comparison["delta_q"] + compensation
                )
        library["items"].append(dict(record=r, case_id=digest(r), review=review))
        if r["time"] == REF:
            print(review)
            pp.to_json(net, str(folder / "SGAI-AH4.json"))
    save(folder / "ah4.json", library)
    print(len(library["items"]), digest(library))


if __name__ == "__main__":
    run()
