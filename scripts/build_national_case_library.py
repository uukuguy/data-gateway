"""Build the first national Atlas study library, one private directory per grid."""
import argparse
from collections import Counter
from concurrent.futures import ProcessPoolExecutor, as_completed
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import traceback
import zipfile

from data_gateway.model_engines import validate_native
from epri_national_dispatch_bus.grid_case import (
    FORMATS, GRID, VERSION, case_directory, compile_study, digest, select_case,
)
from epri_national_dispatch_bus.private_replay import create_bus, database

LEVELS = {"国家级": 2, "区域级": 6, "省级": 28}


def candidates(atlas):
    with database(atlas) as db:
        rows = db.execute("""SELECT payload FROM records WHERE target=? AND generation=(
            SELECT active FROM targets WHERE key=?)""", ("model:" + GRID,) * 2)
        items = [json.loads(row[0])["attributes"] for row in rows]
    selected = [(r["LEVEL"], str(r["ID"]), r["NAME"]) for r in items if r["LEVEL"] in LEVELS]
    if len({r[1] for r in selected}) != len(selected) or any(not r[1].isdigit() for r in selected):
        raise ValueError("Invalid or ambiguous grid IDs")
    return sorted(selected, key=lambda r: (list(LEVELS).index(r[0]), r[1]))


def write_json(path, value):
    temp = path.with_suffix(".tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n")
    temp.replace(path)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verify_files(folder, entry):
    native, bundle = [folder / entry[k]["filename"] for k in ("native", "bundle")]
    for path, key in [(native, "native"), (bundle, "bundle")]:
        if path.stat().st_size != entry[key]["bytes"] or sha(path) != entry[key]["sha256"]:
            raise ValueError("Artifact digest mismatch")
    with zipfile.ZipFile(bundle) as z:
        if z.testzip() or z.read(native.name) != native.read_bytes():
            raise ValueError("Bundle and standalone native model differ")
        quality = json.loads(z.read("quality.json"))
        if (quality["baseline"]["model_revision"] != entry["model_revision"]
                or quality["target_format"] != entry["engine"] or not quality["quality"]["demo_only"]
                or quality["quality"]["real_power_flow_ready"]
                or hashlib.sha256(z.read("element-map.json")).hexdigest() != quality["element_map"]["sha256"]):
            raise ValueError("Invalid model metadata")


def build_one(atlas, root, candidate):
    level, grid, name = candidate
    folder = root / grid
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as temp:
        bus = create_bus(temp, atlas)
        case = select_case(bus.directory_catalog(), grid, True, 220, "internal")
        if not case["lines"]:
            return dict(grid_id=grid, name=name, level=level, status="no_internal_lines")
        key = digest([VERSION, bus.fingerprint, case])
        result = dict(grid_id=grid, name=name, level=level, case_id=key, selection=case["selection"],
                      buses=len(case["buses"]), lines=len(case["lines"]), excluded=case["excluded"],
                      demo_only=True, real_power_flow_ready=False, engines={})
        for engine in FORMATS:
            receipt = folder / (engine + ".json")
            entry = json.loads(receipt.read_text()) if receipt.exists() else {}
            if entry.get("case_id") == key and entry.get("passed"):
                verify_files(folder, entry)
            else:
                built = compile_study(bus, case, engine, None, key)
                entry = {k: built[k] for k in ("model_revision", "engine", "engine_version", "counts",
                                               "island_count", "artifact_ref", "metadata", "bundle", "native")}
                entry["case_id"] = key
                entry["bundle"]["filename"] = engine + ".zip"
                for kind in ("native", "bundle"):
                    file = entry[kind]
                    shutil.copyfile(case_directory(bus) / file["artifact"], folder / file["filename"])
                verify_files(folder, entry)
                write_json(receipt, entry)
                validation = validate_native(folder / entry["native"]["filename"], engine, calculate=True)
                entry["validation"] = validation
                entry["passed"] = bool(validation["power_flow_converged"] and validation["optimization_converged"]
                                       and validation["buses"] == result["buses"] and validation["lines"] == result["lines"])
                write_json(receipt, entry)
            result["engines"][engine] = {k: entry[k] for k in ("engine_version", "native", "bundle", "validation", "passed")}
            if result.setdefault("model_revision", entry["model_revision"]) != entry["model_revision"]:
                raise ValueError("Model revision mismatch")
            result["islands"] = entry["island_count"]
        result["status"] = "passed" if all(e["passed"] for e in result["engines"].values()) else "failed"
        write_json(folder / "case.json", result)
        return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--atlas", type=Path, default=Path("runtime/atlas-replay"))
    parser.add_argument("--output", type=Path, default=Path("runtime/national-grid-cases/batch-1"))
    parser.add_argument("--workers", type=int, choices=range(1, 9), default=4)
    args = parser.parse_args()
    os.umask(0o077)
    for k in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
        os.environ[k] = "1"
    root, atlas = args.output.resolve(), args.atlas.resolve()
    root.mkdir(parents=True, exist_ok=True)
    rows = candidates(atlas)
    results = {}
    print("Candidates", Counter(r[0] for r in rows), flush=True)
    with ProcessPoolExecutor(max_workers=args.workers) as pool:
        work = {pool.submit(build_one, atlas, root, row): row for row in rows}
        for f in as_completed(work):
            level, grid, name = work[f]
            try:
                item = f.result()
            except Exception as exc:
                (root / (grid + ".error.log")).write_text(traceback.format_exc())
                item = dict(grid_id=grid, name=name, level=level, status="error", error=type(exc).__name__)
            results[grid] = item
            print(len(results), level, name, item["status"], item.get("lines"), flush=True)
            write_json(root / "progress.json", results)
    cases = [results[r[1]] for r in rows if results[r[1]]["status"] != "no_internal_lines"]
    if Counter(r["level"] for r in cases) != LEVELS or any(r["status"] != "passed" for r in cases):
        raise SystemExit("Batch not accepted. Inspect progress.json and error logs.")
    write_json(root / "catalog.json", dict(schema="national-grid-library/1", demo_only=True,
               profile="atlas_internal_220kv", levels=LEVELS, cases=cases))
    from scripts.package_national_case_library import package
    package(root, atlas)
    print("Accepted", len(cases), flush=True)


if __name__ == "__main__":
    main()
