"""Resume private collection, publish validated offline observations and record actual coverage."""

import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import zipfile
from types import SimpleNamespace

from .national_case_evidence import ROOT
from .build_national_observations import build
from .validate_national_grid_case import validate
from epri_national_dispatch_bus.grid_history import historical_context
from epri_national_dispatch_bus.private_replay import create_bus


def verify(folder, atlas):
    catalog = json.loads((folder / "catalog.json").read_text())
    if not catalog["cases"] or len({r["grid_id"] for r in catalog["cases"]}) != len(catalog["cases"]):
        raise ValueError("Empty or ambiguous observation catalog")
    with tempfile.TemporaryDirectory() as tmp:
        bus = create_bus(tmp, atlas)
        if bus.fingerprint != catalog["atlas_fingerprint"]:
            raise ValueError("Observation library is for a different Atlas")
        for row in catalog["cases"]:
            path = folder / (row["sha256"] + ".zip")
            with path.open("rb") as stream:
                if hashlib.file_digest(stream, "sha256").hexdigest() != row["sha256"]:
                    raise ValueError("Corrupt observation archive")
            with zipfile.ZipFile(path) as z:
                if z.testzip():
                    raise ValueError("ZIP checksum mismatch")
                meta = json.loads(z.read("manifest.json"))
                if (
                    meta["case_id"] != row["case_id"]
                    or meta["grid_id"] != row["grid_id"]
                    or meta["counts"] != row["counts"]
                    or meta["real_power_flow_ready"] is not False
                    or not meta["blockers"]
                ):
                    raise ValueError("Observation metadata mismatch")
            stamp = meta["observation_time"]
            day = historical_context(bus, row["grid_id"], stamp[:10], 0, path)
            point = historical_context(bus, row["grid_id"], stamp, 0, path)
            if (
                day["uncaptured_days"]
                or point["uncaptured_days"]
                or not point["metrics"]
                or any(
                    v["age_minutes"] != 0 or v["value"] != float(meta["grid_observation"]["grid_totals_only"][m])
                    for m, v in point["metrics"].items()
                )
            ):
                raise ValueError("Common point does not agree with daily capture")
    print("Verified historical archives", len(catalog["cases"]), flush=True)


async def refresh():
    os.umask(0o077)
    folder = ROOT.parent / "observations"
    atlas = Path("runtime/atlas-replay")
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as work:
        stage = Path(work) / "staging"
        build(stage)
        verify(stage, atlas)
        with tempfile.TemporaryDirectory() as tmp:
            await validate(
                Path(tmp),
                SimpleNamespace(
                    atlas=atlas, grid="安徽电网", minimum_kv=220, library=None, observations=stage, capstone=False
                ),
            )
        for path in stage.glob("*.zip"):
            path.replace(folder / path.name)
        for filename in ("daily.csv", "coverage.csv", "catalog.json"):
            (stage / filename).replace(folder / filename)


async def resume():
    # Use completed batch caches. Source failures do not make a partial run successful.
    failures = []
    for module, argv in (
        ("national_case_evidence", ["lines"]),
        ("national_topology_review", []),
        ("national_case_evidence", ["transformers"]),
        ("national_operating_inputs", []),
        ("national_case_terminal_samples", ["--all"]),
    ):
        task = await asyncio.create_subprocess_exec(sys.executable, "-m", "scripts." + module, *argv)
        while task.returncode is None:
            try:
                await asyncio.wait_for(task.wait(), timeout=1800)
            except asyncio.TimeoutError:
                await refresh()
        if task.returncode:
            failures.append([module, *argv])
        await refresh()
    if failures:
        raise RuntimeError("Collection incomplete", failures)


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--resume", action="store_true", help="Resume source reads before rebuilding")
    asyncio.run(resume() if parser.parse_args().resume else refresh())
