"""Rebuild the five AH13 experiments without live reads."""

import json
import os
from .build_ah5_day import compile_day, OUT, digest
from .national_week_capture import SOURCE
from .national_case_evidence import atlas_fingerprint


def run():
    import pandapower as pp

    os.umask(0o077)
    folder = OUT / "SGAI-AH13"
    base = json.loads((folder / "evidence.json").read_text())["record"]
    if (
        digest(base)
        != "e8b8f1f479a7c072a8fd963824ef5dc86ec61f9df04990c23e65b395c1e2238a"
        or base["evidence"]["atlas"] != atlas_fingerprint()
        or pp.__version__ != "3.4.0"
    ):
        raise ValueError("Unexpected baseline")
    compile_day(
        folder,
        dict(atlas=atlas_fingerprint(), source=SOURCE, engine=pp.__version__),
        base,
        "SGAI-AH13",
    )


if __name__ == "__main__":
    run()
