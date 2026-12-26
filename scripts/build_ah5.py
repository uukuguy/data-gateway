"""Build the private AH5 grade C package from local evidence only."""

import hashlib
import json
import os
import zipfile
from .audit_anhui_boundary import OUT, SOURCE, ATLAS, database, atlas_fingerprint, save
from .anhui_backbone_check import run as preflight
from epri_national_dispatch_bus.ah4 import solve, REF
from epri_national_dispatch_bus.grid_case import digest


def run():
    import pandapower as pp

    os.umask(0o077)
    preflight()
    folder = OUT / "SGAI-AH5"
    folder.mkdir(exist_ok=True)
    r = json.loads((OUT / "anhui-scale/ac-component-1.json").read_text())["model"]
    if (
        len(r["stations"]),
        len(r["lines"]),
        len(r["boundary"]),
        r["time"],
        r["source"],
    ) != (5, 8, 28, REF, "0021990100"):
        raise ValueError("AH5 scope changed")
    with database(ATLAS.resolve()) as db:
        for (p,) in db.execute(
            "SELECT payload FROM records JOIN targets ON target=key AND generation=active WHERE key=?",
            ("model:SG_CON_SUBSTATION_B",),
        ):
            row = json.loads(p)["source_codes"]
            if row["ID"] in r["stations"]:
                r["stations"][row["ID"]]["name"] = row["NAME"]
    r["series_code"] = "SGAI-AH5"
    r["evidence"] = {
        "archive_sha256": digest(
            {
                p: hashlib.sha256((OUT / p).read_bytes()).hexdigest()
                for p in r["evidence"]
            }
        ),
        "atlas": atlas_fingerprint(),
    }
    net, review = solve(r)
    review["reference_flow"] = [
        dict(
            id=x["id"],
            p_from_mw=y.p_from_mw,
            q_from_mvar=y.q_from_mvar,
            p_to_mw=y.p_to_mw,
            q_to_mvar=y.q_to_mvar,
        )
        for x, y in zip(r["lines"], net.res_line.itertuples(), strict=True)
    ]
    item = dict(record=r, case_id=digest(r), review=review)
    lib = dict(
        atlas=atlas_fingerprint(), source=SOURCE, engine=pp.__version__, items=[item]
    )
    save(folder / "ah5.json", lib)
    pp.to_json(net, str(folder / "SGAI-AH5.json"))
    with zipfile.ZipFile(folder / "SGAI-AH5-v1.zip", "w", zipfile.ZIP_DEFLATED) as z:
        for f in ["ah5.json", "SGAI-AH5.json"]:
            z.write(folder / f, f)
        z.write("docs/integration/SGAI-AH5.md", "README.md")
    print(digest(lib), review["max_p_mw"], review["max_q_mvar"])


if __name__ == "__main__":
    run()
