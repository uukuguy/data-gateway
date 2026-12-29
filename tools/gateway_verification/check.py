"""Offline proof, bounded model check, negative controls and adapter replay."""

import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile

from epri_national_dispatch_bus.daily_features import audit, describe
if __package__:
    from .proofs import audit as check_proofs
else:
    from proofs import audit as check_proofs

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CAP = Path(os.getenv("CAPSTONE_ROOT", ROOT.parent / "capstone")).resolve()
PINNED_LEAN = Path.home() / ".elan/toolchains/leanprover--lean4---v4.36.0/bin/lean"


def resolve_lean(env=None, *, pinned=PINNED_LEAN, which=shutil.which):
    source = os.environ if env is None else env
    explicit = source.get("LEAN4")
    if explicit:
        return explicit
    if pinned.is_file():
        return str(pinned)
    return which("lean") or str(pinned)


LEAN = resolve_lean()
JAR = Path(
    os.getenv("TLA2TOOLS_JAR", CAP / "runs/verification/tla2tools.jar")
).resolve()
# GitHub v1.8.0 release asset, refreshed 2026-12-24. Also accept the prior pinned build.
TLC_BUILDS = {
    "b6cd3c359d6b9f5ee8af6699fb8e0e87606cbbff644954fbe79fd8f4b68da6f7",
    "9b36e67cd0e1200c7c9cb7cb33ee3b23ace9df55d15e90a9a939f04a5a771ea1",
}


def check_claims():
    from epri_national_dispatch_bus.daily_features import (
        claim_policy,
        candidate_allowed,
    )

    rows = check_proofs(LEAN, "Claims")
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


def check_series():
    from data_gateway.statistics import window_claims

    rows = check_proofs(LEAN, "Series")
    expected = []
    for i in range(64):
        verdict = window_claims(*(bool(i & (1 << bit)) for bit in range(6)))
        expected.append(" ".join(str(x).lower() for x in verdict))
    if rows != expected:
        raise RuntimeError("Lean and Python window summary guards differ")
    print("Lean and Python agree on all 64 sample summary inputs")


def check_station():
    from epri_national_dispatch_bus.ah4 import analysis_permissions

    rows = check_proofs(LEAN, "Station")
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


def check_navigation():
    from data_gateway.navigation import publication_step
    from epri_national_dispatch_bus.navigation_policy import (
        disposition, metric_step, scope_allowed, scoped_default, source_allowed,
    )

    from epri_national_dispatch_bus.offline_snapshot import snapshot_route

    rows = check_proofs(LEAN, "Navigation")
    expected = []
    for function, n in [(scope_allowed, 4), (scoped_default, 4), (snapshot_route, 4), (source_allowed, 6), (metric_step, 3),
                        (disposition, 4), (publication_step, 4)]:
        for mask in range(1 << n):
            args = [bool(mask & (1 << bit)) for bit in range(n)]
            expected.append(str(function(*args)).lower())
    if rows != expected:
        raise RuntimeError("Navigation transitions differ from Lean")
    print("Lean and Python agree on 16 scope, 16 registered defaults, 16 snapshot, 64 source, 8 metric, 16 disposition and 16 publication inputs")


def check_admission():
    from epri_national_dispatch_bus.access_guard import queue_step, dispatch_step, next_failures, policy
    from grid_database.access_guard import (
        queue_step as db_queue_step,
        dispatch_step as db_dispatch_step,
        next_failures as db_next_failures,
        policy as db_policy,
    )
    from epri_national_dispatch_bus.delivery_runs import delivery_step
    from epri_national_dispatch_bus.execution import next_reservation, query_start, query_after_commit

    rows = check_proofs(LEAN, "Admission")
    expected = []
    for function, n in [(queue_step, 2), (dispatch_step, 3)]:
        for mask in range(1 << n):
            expected.append(function(*(bool(mask & (1 << bit)) for bit in range(n))))
    expected.extend(str(next_failures(n, ok)) for n in range(4) for ok in (False, True))
    expected.extend(delivery_step(*(bool(i & (1 << bit)) for bit in range(4))) for i in range(16))
    expected.extend(str(next_reservation(used, budget) or "refused") for used in range(5) for budget in range(5))
    states = ("queued", "paused", "running", "failed", "succeeded", "cancelled", "budget_exhausted", "unknown")
    expected.extend(str(query_start(state, retry)).lower() for state in states for retry in (False, True))
    expected.extend(query_after_commit(*(bool(i & (1 << bit)) for bit in range(3))) for i in range(8))
    rules = policy([])
    db_rules = db_policy([])
    limits = ("max_pending", "queue_seconds", "failures_to_open", "cooldown_seconds")
    if rows != expected or [rules[k] for k in limits] != [2, 2, 3, 300]:
        raise RuntimeError("Source admission does not match the verified lane")
    db_matches = (
        all(db_queue_step(bool(m & 1), bool(m & 2)) == queue_step(bool(m & 1), bool(m & 2)) for m in range(4))
        and all(
            db_dispatch_step(bool(m & 1), bool(m & 2), bool(m & 4)) == dispatch_step(bool(m & 1), bool(m & 2), bool(m & 4))
            for m in range(8)
        )
        and all(db_next_failures(n, ok) == next_failures(n, ok) for n in range(4) for ok in (False, True))
        and [db_rules[k] for k in limits] == [2, 2, 3, 300]
    )
    if not db_matches:
        raise RuntimeError("Dameng source admission does not match the verified lane")
    print("Lean and Python agree on 4 queue, 8 dispatch, 8 recovery, 16 delivery, 25 debit, 16 start and 8 commit inputs")


FAIRNESS = {
    "Guard": ("Settled", [r"/\ WF_vars(\E ok \in BOOLEAN : Finish(ok))", r"/\ \A i \in Ids : WF_vars(Drop(i))"]),
    "Job": ("Settles", [r"/\ WF_vars(Worker)"]),
    "Navigation": ("Publishes", [r"/\ WF_vars(Next)"]),
}


def check_model(name, faults):
    property_name, fairness = FAIRNESS.get(name, ("", []))
    for fault in [None, *faults, *fairness]:
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            model = (HERE / f"{name}.tla").read_text()
            if fault:
                if model.count(fault) != 1:
                    raise RuntimeError(f"{name} mutation does not select one transition: {fault}")
                model = model.replace(fault, "" if fault in fairness else faults[fault])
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
            if fault in fairness:
                expected = f"Temporal property {property_name} was violated"
                if r.returncode != 13 or expected not in r.stdout:
                    raise RuntimeError(f"TLC failed to detect stalled {name} progress\n" + r.stdout)
                print(f"TLC rejected {name} liveness mutation: {fault}")
            elif fault:
                if r.returncode != 12 or "Invariant Safety is violated" not in r.stdout:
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
    parser = argparse.ArgumentParser()
    parser.add_argument("--gateway-only", action="store_true", help="Do not run the cross-repository adapter check")
    args = parser.parse_args()
    version = subprocess.check_output([LEAN, "--version"], text=True, timeout=15)
    if not version.startswith("Lean (version 4.36.0,"):
        raise RuntimeError("The gateway checks require Lean 4.36.0")
    if not JAR.is_file():
        raise RuntimeError(f"Pinned TLC jar not found at {JAR}; set TLA2TOOLS_JAR")
    if not __debug__ or hashlib.sha256(JAR.read_bytes()).hexdigest() not in TLC_BUILDS:
        raise RuntimeError("Expected enabled assertions and a pinned TLC build")
    check_admission()
    check_claims()
    check_series()
    check_station()
    check_navigation()
    check_model(
        "Navigation",
        {
            r"scoped \cap complete \cap selectable": r"complete \cap selectable",
            r"pending' = scoped \cap complete": "pending' = scoped",
            r"complete \cap selectable": "complete",
            r"IF changed \/ blocked": "IF blocked",
            r"changed \/ blocked THEN": "changed THEN",
            r"pending \cap enabled": "pending",
        },
    )
    check_model("Guard", {
        r"active = 0 /\ cool = 0": "active = 0",
        r"i \in pending /\ active = 0 /\ cool = 0 /\ delay = 0": r"i \in pending /\ active = 0 /\ cool = 0",
        r"active = 0 /\ cool = 0 /\ delay = 0": r"cool = 0 /\ delay = 0",
        r"i \notin pending /\ Cardinality": r"TRUE /\ Cardinality",
        "Cardinality(pending) < 3": "Cardinality(pending) <= 3",
    })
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
            r"""runtime' = active /\ phase' = "done" """.strip(): r"""runtime' = 0 /\ phase' = "done" """.strip(),
            r"""phase' = "done" /\ runtime' = active""": r"""phase' = "done" /\ runtime' = 0""",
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
    if not args.gateway_only:
        replay()
