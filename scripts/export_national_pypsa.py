"""Run in the PyPSA environment. Publish only after an independent AC solve and reload."""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile
import pypsa
import pandas as pd


def export(folder):
    doc = json.loads((folder / "products.json").read_text())
    count = 0
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for item in doc["items"]:
            if item["kind"] != "branch":
                continue
            r = item["record"]
            a, b = r["node_ids"]
            send, receive = r["measured"]
            params = r["raw_parameters"]
            net = pypsa.Network()
            net.set_snapshots(
                pd.DatetimeIndex(
                    [
                        pd.Timestamp(r["observation_time"])
                        .tz_convert("UTC")
                        .tz_localize(None)
                    ]
                )
            )
            net.meta = dict(
                case_id=item["case_id"],
                observation_time=r["observation_time"],
                time_zone="UTC",
                source=r["source"],
                scope="single_branch_experiment",
                real_power_flow_ready=False,
                units_hypothesis=r["units_hypothesis"],
                ends=r["ends"],
            )
            net.add("Bus", a, v_nom=r["vn_kv"], v_mag_pu_set=send[3] / r["vn_kv"])
            net.add("Bus", b, v_nom=r["vn_kv"])
            net.add(
                "Line",
                r["line_id"],
                bus0=a,
                bus1=b,
                r=params["R"],
                x=params["X"],
                b=params["B"] * 1e-6,
                length=r["length_km"],
            )
            net.add("Generator", "sending_reference", bus=a, control="Slack")
            net.add(
                "Load",
                "receiving_exchange",
                bus=b,
                p_set=-receive[0],
                q_set=-receive[1],
            )
            path = Path(tmp) / (item["case_id"] + ".nc")
            net.export_to_netcdf(path)
            restored = pypsa.Network(path)
            if (
                restored.meta["case_id"] != item["case_id"]
                or not restored.pf()["converged"].all().all()
            ):
                raise ValueError("PyPSA reload failed")
            for key, value in zip(("p0", "q0"), r["reference_flow"], strict=True):
                if not math.isclose(
                    restored.lines_t[key][r["line_id"]].iloc[0], value, abs_tol=1e-5
                ):
                    raise ValueError("Engine disagreement")
            sha = hashlib.sha256(path.read_bytes()).hexdigest()
            item["pypsa_sha256"] = sha
            path.replace(folder / (sha + ".nc"))
            count += 1
        index = Path(tmp) / "products.json"
        index.write_text(json.dumps(doc, ensure_ascii=False, allow_nan=False))
        index.replace(folder / "products.json")
    print("PyPSA AC cross-check", count)


if __name__ == "__main__":
    os.umask(0o077)
    export(Path("runtime/national-grid-cases/experiment/products"))
