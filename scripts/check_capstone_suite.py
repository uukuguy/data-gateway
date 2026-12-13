"""Run gateway-side Capstone acceptance on disposable HTTP services only."""

import argparse
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BASELINES = ROOT / "docs/validation/agent-benchmark-20261213"


@dataclass(frozen=True)
class Scenario:
    receipt: str
    module: str
    args: tuple[str, ...] = ()
    cache_seconds: int = 0

    @property
    def name(self):
        return self.receipt + ("-cached" if self.cache_seconds else "")


def scenarios():
    yield Scenario("navigation", "navigation")
    yield Scenario("discovery-replay", "discovery_replay")
    for publication, normal, prefix in (
        ((), "native-grants", "grants"),
        (("--publication",), "provider-publication", "publication"),
    ):
        yield Scenario(normal, "native_grants", publication)
        for stage in ("inflight", "queued"):
            yield Scenario(
                f"{prefix}-{stage}", "native_grants", (*publication, "--" + stage)
            )
    for name in ("shared-session", "receipt-loss"):
        for ttl in (0, 120):
            yield Scenario(name, name.replace("-", "_"), cache_seconds=ttl)
    for name in ("query-evidence", "cross-service-revision"):
        yield Scenario(name, name.replace("-", "_"))
    for name in (
        "observations",
        "coverage-grants",
        "segment-receipts",
        "alignment-receipts",
        "topology-artifacts",
    ):
        module = "artifacts" if name == "topology-artifacts" else name.replace("-", "_")
        yield Scenario(name, module, ("--capstone-root",))


def canonical(raw):
    def unique(pairs):
        fields = dict(pairs)
        if len(fields) != len(pairs):
            raise ValueError("Duplicate receipt field")
        return fields

    value = json.loads(raw, object_pairs_hook=unique)
    return json.dumps(
        value, sort_keys=True, allow_nan=False, separators=(",", ":")
    ).encode()


def check(case, source):
    report = dict(name=case.name, catalog_cache_seconds=case.cache_seconds)
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("DATA_GATEWAY_", "MCP_AUTH_"))
    }
    env.update(
        PYTHONPATH=os.pathsep.join(
            map(
                str,
                (
                    source,
                    ROOT / "providers/grid-database/src",
                    ROOT / "services/epri-query-mcp/src",
                    ROOT / "services/epri-catalog-mcp/src",
                    ROOT / "src",
                ),
            )
        ),
        DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS=str(case.cache_seconds),
    )
    args = list(case.args)
    if "--capstone-root" in args:
        args.append(str(source.parents[2]))
    command = [sys.executable, "-m", "scripts.check_capstone_" + case.module, *args]
    try:
        expected = canonical((BASELINES / f"capstone-{case.receipt}.json").read_bytes())
    except (OSError, ValueError):
        return dict(report, status="invalid_baseline")
    try:
        run = subprocess.run(
            command, cwd=ROOT, env=env, capture_output=True, timeout=180
        )
    except subprocess.TimeoutExpired:
        return dict(report, status="timeout")
    if run.returncode:
        return dict(report, status="driver_failed", exit_code=run.returncode)
    try:
        actual = canonical(run.stdout)
    except ValueError:
        return dict(report, status="invalid_receipt")
    if expected != actual:
        return dict(report, status="receipt_mismatch")
    return dict(
        report, status="passed", receipt_sha256=hashlib.sha256(actual).hexdigest()
    )


def suite(source):
    entries = []
    for case in scenarios():
        result = check(case, source)
        print(case.name, result["status"], file=sys.stderr, flush=True)
        entries.append(result)
    passed = sum(e["status"] == "passed" for e in entries)
    return dict(
        scope="isolated_capstone_http",
        passed=passed,
        failed=len(entries) - passed,
        driver="fixed_script",
        autonomous_planning_verified=False,
        business_answer_verified=False,
        model_evaluated=False,
        production_verified=False,
        cases=entries,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--capstone-src",
        type=Path,
        default=ROOT.parent / "capstone/packages/capstone-agent/src",
    )
    source = parser.parse_args().capstone_src.resolve()
    if not __debug__ or not (source / "capstone_agent/data_gateway_mcp.py").is_file():
        parser.error("Enable assertions and supply the Capstone agent source directory")
    summary = suite(source)
    print(json.dumps(summary, indent=2))
    raise SystemExit(1 if summary["failed"] else 0)
