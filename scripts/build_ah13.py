"""Offline 13-station Anhui C-grade experiment, without synthetic injections."""

from pathlib import Path
import json
import os
import hashlib
import zipfile
import networkx as nx
from .anhui_backbone_check import run as preflight, split_at
from .audit_anhui_boundary import OUT, ATLAS, database, atlas_fingerprint, save
from epri_national_dispatch_bus.ah4 import solve, REF
from epri_national_dispatch_bus.grid_case import digest

CODE = "SGAI-AH13"
GUQUAN = "01139901000058"
PINGWEI = "01119901020026"


def select(base):
    if base["time"] != REF or base["source"] != "0021990100" or base["slack"] != GUQUAN:
        raise ValueError("Unexpected AH13 input")
    (model,) = split_at(base, PINGWEI)
    graph = nx.Graph((x["a"], x["b"]) for x in model["lines"])
    ports = [x["id"] for x in model["boundary"]]
    if (
        set(graph) != set(model["stations"])
        or not nx.is_connected(graph)
        or (len(graph), len(model["lines"]), len(ports), len(set(ports)))
        != (13, 26, 67, 67)
    ):
        raise ValueError("AH13 scope changed")
    return model


def run():
    import pandapower as pp

    os.umask(0o077)
    preflight()
    folder = OUT / CODE
    folder.mkdir(exist_ok=True)
    base = json.loads((OUT / "anhui-scale/converter-slack.json").read_text())["model"]
    model = select(base)
    with database(ATLAS.resolve()) as db:
        for table in ["SG_CON_SUBSTATION_B", "SG_CON_CONVERSUBSTATION_B"]:
            for (p,) in db.execute(
                "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
                ("model:" + table,),
            ):
                r = json.loads(p)["source_codes"]
                if r["ID"] in model["stations"]:
                    model["stations"][r["ID"]]["name"] = r["NAME"]
    if any(k == s["name"] for k, s in model["stations"].items()):
        raise ValueError("Station identity missing")
    model["series_code"] = CODE
    model["evidence"] = dict(
        atlas=atlas_fingerprint(),
        archive_sha256=digest(
            {
                p: hashlib.sha256((OUT / p).read_bytes()).hexdigest()
                for p in model["evidence"]
            }
        ),
    )
    net, review = solve(model)
    net.name = CODE
    net.ext_grid.at[0, "name"] = "古泉换流站外部等值（求解值）"
    net.ext_grid.at[0, "source_table"] = "SG_CON_CONVERSUBSTATION_B"
    net.gateway_quality.update(
        grid_id=CODE,
        quality_grade="C",
        boundary_method="measured_fixed_pq_and_guquan_slack",
        injection_verified=False,
        scope="13站500 kV交流等值。古泉外网注入为求解值。未核实开关、补偿及热限，仅供潮流实验。",
    )
    net["reference_flow"] = review["ends"]
    pp.to_json(net, str(folder / "SGAI-AH13.json"))
    save(
        folder / "evidence.json",
        dict(
            record=model,
            review=review,
            quality=net.gateway_quality,
            engine=pp.__version__,
        ),
    )
    with zipfile.ZipFile(folder / "SGAI-AH13-v1.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for name in ["SGAI-AH13.json", "evidence.json"]:
            z.write(folder / name, name)
        z.write(Path("docs/integration/SGAI-AH13.md"), "README.md")
    print(
        CODE,
        review["slack_mw"],
        review["max_p_mw"],
        review["max_q_mvar"],
        max(map(abs, review["delta_kv"].values())),
    )


if __name__ == "__main__":
    run()
