"""Offline proof, bounded model check, negative controls and adapter replay."""

import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

from epri_national_dispatch_bus.daily_features import audit, describe

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAP = Path(os.getenv("CAPSTONE_ROOT", ROOT.parent / "capstone")).resolve()
LEAN = os.getenv(
    "LEAN4", str(Path.home() / ".elan/toolchains/leanprover--lean4---v4.36.0/bin/lean")
)
JAR = Path(
    os.getenv("TLA2TOOLS_JAR", CAP / "runs/verification/tla2tools.jar")
).resolve()


def check_claims():
    from epri_national_dispatch_bus.daily_features import (
        claim_policy,
        candidate_allowed,
    )

    rows = subprocess.check_output(
        [LEAN, "--run", HERE / "Claims.lean"], text=True
    ).splitlines()
    expected = []
    for i in range(64):
        verdict = claim_policy(*(bool(i & (1 << bit)) for bit in range(6)))
        expected.append(" ".join(str(x).lower() for x in verdict))
    for i in range(16):
        expected.append(
            str(candidate_allowed(*(bool(i & (1 << bit)) for bit in range(4)))).lower()
        )
    if rows != expected:
        raise RuntimeError("Lean and Python claim decisions differ")
    print("Lean and Python agree on 64 claim and 16 candidate inputs")


def check_station():
    from epri_national_dispatch_bus.ah4 import analysis_permissions

    rows = subprocess.check_output(
        [LEAN, "--run", HERE / "Station.lean"], text=True
    ).splitlines()
    keys = (
        "demo_only",
        "power_flow_ready",
        "real_power_flow_ready",
        "injection_verified",
        "thermal_rating_verified",
    )
    expected = []
    for i in range(32):
        decision = analysis_permissions(
            {k: bool(i & (1 << bit)) for bit, k in enumerate(keys)}
        )
        expected.append(
            " ".join(
                str(decision[k]).lower()
                for k in (
                    "station_equivalent_replay",
                    "operating_power_flow",
                    "operational_overload_claim",
                )
            )
        )
    if rows != expected:
        raise RuntimeError("Station permissions differ from Lean")
    print("Lean and Python agree on all 32 station quality combinations")


def check_model(name, faults):
    for fault in [None, *faults]:
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            model = (HERE / f"{name}.tla").read_text()
            if fault:
                model = model.replace(fault, faults[fault])
            (folder / f"{name}.tla").write_text(model)
            shutil.copy(HERE / f"{name}.cfg", folder)
            r = subprocess.run(
                ["java", "-cp", JAR, "tlc2.TLC", "-workers", "1", name],
                cwd=d,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                timeout=90,
            )
            if fault:
                if not r.returncode or "Invariant Safety is violated" not in r.stdout:
                    raise RuntimeError("TLC failed to catch mutation\n" + r.stdout)
                print(f"TLC rejected {name} mutation: {fault}")
            elif r.returncode or "No error has been found" not in r.stdout:
                raise RuntimeError(r.stdout)
            else:
                print(
                    next(
                        line
                        for line in r.stdout.splitlines()
                        if "distinct states found" in line
                    )
                )


def replay():
    fixture = runpy.run_path(str(ROOT / "tests/test_national_daily_features.py"))
    day = fixture["DAY"]
    row = fixture["ROW"]
    spec = describe(day)
    binding = dict(
        ID="040150000020230006", DATASOURCE_ID="0021500000", MEAS_TYPE="00002001"
    )
    section = dict(
        day,
        table="SG_CON_SECTION_H_STA_POW_2026",
        filters=[
            dict(f, value=binding.get(f["field"], f["value"])) for f in day["filters"]
        ],
    )
    section_spec = describe(section)
    signed = dict(
        row,
        **binding,
        AVERAGE=576.7191,
        MIN_VALUE=-16.17,
        MAX_VALUE=1103.0161,
        MAX_VALUE_TIME=1797571980000,
        MIN_VALUE_TIME=1797523560000,
        INTEGRAL_POWER=13841.2588,
    )
    reports = [
        audit(spec, [dict(row=row, codes={})], True),
        audit(spec, [], True),
        audit(section_spec, [dict(row=signed, codes={})], True),
        audit(section_spec, [dict(row=dict(signed, MIN_VALUE_TIME=0), codes={})], True),
    ]
    adapter = (
        CAP
        / "packages/capstone-agent/src/capstone_agent/resources/national-features-adapter.mjs"
    )
    subprocess.run(
        ["node", HERE / "replay.mjs", adapter],
        input=json.dumps(reports),
        text=True,
        check=True,
    )


if __name__ == "__main__":
    check_claims()
    check_station()
    check_model("Guard", {r"active = 0 /\ cool = 0": "active = 0"})
    check_model(
        "Job",
        {
            r'phase = "reserved" /\ ~cancelled': 'phase = "reserved"',
            r'phase = "sent" /\ ~cancelled': 'phase = "sent"',
            "charged < 3": "charged <= 3",
            """IF unknown' THEN "failed" ELSE "idle" """.strip(): '"idle"',
        },
    )
    check_model(
        "Publication",
        {
            r'phase = "ready" /\ ~stale': 'phase = "ready"',
            r'phase = "restart" /\ journal /\ owner': r'phase = "restart" /\ journal',
            'phase = "restored"': 'phase = "restore"',
            "runtime' = active": "runtime' = 0",
        },
    )
    check_model(
        "Release",
        {
            r'phase = "live" /\ baseOK /\ clean': r'phase = "live" /\ clean',
            r'Stop == /\ phase = "live" /\ baseOK /\ clean': r'Stop == /\ phase = "live" /\ baseOK',
            'phase = "checked"': 'phase = "candidate"',
            "binding' = 0": "binding' = binding",
        },
    )
    replay()
