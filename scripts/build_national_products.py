"""Compile local measured experiments and transfer-section checks against the active archive."""

from pathlib import Path
import os
import json
import zipfile
import hashlib
import math
from datetime import datetime
from epri_national_dispatch_bus.grid_products import (
    SCHEMA,
    identity,
    build_branch,
    minute,
)
from epri_national_dispatch_bus.grid_case import digest


def build(root):
    import pandapower as pp

    folder = root / "observations"
    work = root / "experiment"
    replay = work / "pilot/replays"
    catalog = json.loads((folder / "catalog.json").read_text())
    snapshot = json.loads((root / "observed/snapshot.json").read_text())
    if snapshot["source"] != catalog["source_fingerprint"]:
        raise ValueError("Source changed")
    items = []

    def add(r):
        items.append(
            {k: r[k] for k in ("kind", "grid", "name", "observation_time")}
            | dict(case_id=identity(r), record=r)
        )

    for row in json.loads((replay / "index.json").read_text()):
        (base,) = [
            b
            for b in catalog["cases"]
            if b["name"] == row["grid"] and b["sha256"] == row["observation_sha256"]
        ]
        path = folder / (base["sha256"] + ".zip")
        if hashlib.sha256(path.read_bytes()).hexdigest() != base["sha256"]:
            raise ValueError("Changed archive")
        with zipfile.ZipFile(path) as z:
            (line,) = [
                record
                for record in json.loads(z.read("lines.json"))
                if record["atlas"]["id"] == row["line_id"]
            ]
            layers = {
                a["id"]: a["vn_kv"]
                for a in json.loads(z.read("atlas_station_layers.json"))
            }
        (params,) = line["parameters"]
        (source,) = line["base"]
        if not all(params[k] == v for k, v in row["raw_parameters"].items()):
            raise ValueError("Parameter mismatch")
        if Path(row["file"]).name != row["file"]:
            raise ValueError("Invalid file")
        ref = pp.from_json(replay / row["file"])
        ends = list(ref.bus.name)
        nodes = {t["end"]["ID"]: t["nodes"][0]["ID"] for t in line["terminals"]}
        if (
            len(nodes) != 2
            or set(ends) != nodes.keys()
            or ref.gateway_quality["source"] != row["source"]
            or ref.gateway_quality["observation_time"] != row["observation_time"]
        ):
            raise ValueError("Port mismatch")
        r = {
            k: v
            for k, v in row.items()
            if k not in ("file", "scope", "real_power_flow_ready")
        }
        r.update(
            kind="branch",
            name=source["NAME"],
            grid_id=base["grid_id"],
            ends=ends,
            node_ids=[nodes[k] for k in ends],
            vn_kv=float(layers[line["atlas"]["from_node"]]),
            length_km=float(source["LENGTH"]),
        )
        net = build_branch(r, identity(r))
        for n in (net, ref):
            pp.runpp(n, numba=False)
        if not all(
            math.isclose(
                net.res_ext_grid.at[0, k], ref.res_ext_grid.at[0, k], abs_tol=1e-6
            )
            for k in ("p_mw", "q_mvar")
        ):
            raise ValueError("Equivalent circuit mismatch")
        r["reference_flow"] = [
            float(net.res_ext_grid.at[0, k]) for k in ("p_mw", "q_mvar")
        ]
        add(r)
    doc = json.loads((work / "section_rows.json").read_text())
    if doc["source"] != snapshot["source"]:
        raise ValueError("Section source mismatch")
    for proof in json.loads((work / "section_checks.json").read_text()):
        h = proof["history"]
        if h not in doc["rows"] or h["ID"] != proof["section"]["ID"]:
            raise ValueError("Section identity mismatch")
        for slot, values, reported, _ in proof["checks"]:
            members = [
                dict(line_id=m["DEV_ID"], end_id=m["END_ID"], p=v)
                for m, v in zip(proof["members"], values, strict=True)
            ]
            if (
                len(members) != proof["section"]["MEMBER_COUNT"]
                or len({m["end_id"] for m in members}) != len(members)
                or float(h[slot]) != reported
                or abs(math.fsum(values) - reported) >= 0.01
                or any(m["SYMBOL"] != 1001 or m["RATIO"] != 1 for m in proof["members"])
            ):
                raise ValueError("Section membership mismatch")
            stamp = datetime.fromisoformat(snapshot["time"]).replace(
                minute=int(slot[1:])
            )
            if int(stamp.replace(minute=0).timestamp() * 1000) != int(h["CREATE_TIME"]):
                raise ValueError("Section time mismatch")
            add(
                dict(
                    kind="section",
                    grid=proof["grid"],
                    name=proof["section"]["NAME"],
                    section_id=h["ID"],
                    source=h["DATASOURCE_ID"],
                    observation_time=minute(stamp.isoformat()),
                    members=members,
                    reported=reported,
                    job_id=doc["job_id"],
                    rule="SYMBOL=1001, RATIO=1, direct sum hypothesis",
                )
            )
    if len({x["case_id"] for x in items}) != len(items):
        raise ValueError("Duplicate products")
    out = work / "products"
    out.mkdir(exist_ok=True)
    items.sort(key=lambda i: (i["kind"], i["grid"], i["name"], i["observation_time"]))
    (out / "products.json").write_text(
        json.dumps(
            dict(schema=SCHEMA, catalog_revision=digest(catalog), items=items),
            ensure_ascii=False,
            allow_nan=False,
        )
    )
    print(len(items))


if __name__ == "__main__":
    os.umask(0o077)
    build(Path("runtime/national-grid-cases"))
