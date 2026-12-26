"""Select observed branches for the isolated three-minute replay experiment."""

import os
import json
from .national_case_evidence import ROOT as root
from scripts.national_case_evidence import setup, batches
from scripts.national_terminal_sources import window
import asyncio
import zipfile


async def collect():
    os.umask(0o077)
    p = json.loads((root / "snapshot.json").read_text())
    lib = root.parent / "observations"
    out = root.parent / "experiment" / "pilot"
    out.mkdir(exist_ok=True, parents=True)
    grids = {}
    for entry in json.loads((lib / "catalog.json").read_text())["cases"]:
        if entry["name"] not in (
            "安徽电网",
            "江苏电网",
            "浙江电网",
            "山东电网",
            "河南电网",
            "湖北电网",
        ):
            continue
        with zipfile.ZipFile(lib / (entry["sha256"] + ".zip")) as z:
            layers = {
                a["id"]: a["vn_kv"]
                for a in json.loads(z.read("atlas_station_layers.json"))
            }
            lines = {a["atlas"]["id"]: a for a in json.loads(z.read("lines.json"))}
            pool = []
            for pair in json.loads(z.read("paired_lines.json")):
                line = lines[pair["line_id"]]
                if (
                    len(line["parameters"]) != 1
                    or set(line["gaps"])
                    - {
                        "measurement_station_missing",
                        "IMAXLONG_missing",
                        "C_UF_missing",
                    }
                    or not all(
                        e["nodes"][0]["TYPE"] in ("连接点", "母线")
                        for e in line["terminals"]
                    )
                ):
                    continue
                v = float(layers[line["atlas"]["from_node"]])
                try:
                    R, X, B = [float(line["parameters"][0][k]) for k in ("R", "X", "B")]
                    a, c = [
                        complex(
                            float(e["values"]["00002001"]),
                            float(e["values"]["00002002"]),
                        )
                        for e in pair["ends"]
                    ]
                except ValueError:
                    continue
                if a.real < 0:
                    a, c = c, a
                if not (
                    min(R, X, B) > 0 and a.real > 60 and c.real < 0 and (a + c).real > 0
                ):
                    continue
                i = (a / v).conjugate() - 1j * B * 5e-7 * v
                vt = v - i * complex(R, X)
                st = vt * (-i + 1j * B * 5e-7 * vt).conjugate()
                err = abs(st - c) / abs(c)
                if err < 0.03:
                    pool.append(
                        (
                            err,
                            pair["line_id"],
                            pair["source"],
                            [e["id"] for e in pair["ends"]],
                        )
                    )
            picks = {}
            for t in sorted(pool):
                picks.setdefault(t[1], t)
            grids[entry["name"]] = list(picks.values())[:30]
    print({k: len(v) for k, v in grids.items()}, flush=True)
    (out / "pick.json").write_text(json.dumps(grids))

    table, filters = window(p)
    filters[1]["value"] = ["00002001", "00002002", "00002401"]
    filters.append(
        dict(
            field="DATASOURCE_ID",
            op="in",
            value=sorted({t[2] for g in grids.values() for t in g}),
        )
    )
    async with setup() as session:
        await batches(
            session,
            table,
            "ACLINEEND_ID",
            {e for g in grids.values() for t in g for e in t[3]},
            size=80,
            columns=[
                "ACLINEEND_ID",
                "DATASOURCE_ID",
                "CREATE_TIME",
                "MEAS_TYPE",
                "ST_ID",
                "V57",
                "V58",
                "V59",
            ],
            extra=filters,
            root=out,
        )


if __name__ == "__main__":
    asyncio.run(collect())
