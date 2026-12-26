"""Optional prevalidated study cases. Only mount on the original private Atlas."""
import hashlib
import json
from pathlib import Path
import shutil
import tempfile
import time

from .source import BridgeError


def catalog(bus):
    path = getattr(bus, "case_library_path", None)
    if not path or not hasattr(bus, "archive"):
        raise BridgeError("case_library_unavailable")
    doc = json.loads((Path(path) / "catalog.json").read_text())
    if (doc.get("schema") != "national-grid-library/1" or doc.get("demo_only") is not True
            or doc.get("source_fingerprint") != bus.fingerprint):
        raise BridgeError("national_case_source_changed")
    return doc["cases"]


def available(bus, page_index, page_size):
    rows = catalog(bus)
    end = page_index * page_size
    keys = ("grid_id", "name", "level", "case_id", "model_revision", "buses", "lines", "islands")
    return dict(schema="national-grid-library/1", demo_only=True, real_power_flow_ready=False,
                grids=[{k: r[k] for k in keys} for r in rows[end-page_size:end]],
                next_page=page_index + 1 if end < len(rows) else None, total=len(rows),
                engines=["pandapower", "pypsa"], minimum_kv=220, boundary="internal",
                readiness="已验收的研究算例。用 grid_id 和 expected_case_id 调用 get_national_grid_case，purpose=study。")


def restore(bus, case_id, grid, engine, directory):
    """Return existing publication format with renewed leases on verified copies."""
    if not getattr(bus, "case_library_path", None):
        return None
    matches = [c for c in catalog(bus) if c["grid_id"] == grid and c["case_id"] == case_id]
    if not matches:
        return None
    if len(matches) != 1 or not grid.isdigit() or engine not in ("pandapower", "pypsa"):
        raise BridgeError("case_library_invalid")
    row = matches[0]
    folder = Path(bus.case_library_path) / grid
    data = json.loads((folder / (engine + ".json")).read_text())
    meta = data["metadata"]
    if (data["case_id"] != case_id or data["engine"] != engine or data["passed"] is not True
            or data["model_revision"] != row["model_revision"] or row["status"] != "passed"
            or meta["quality"]["demo_only"] is not True or meta["quality"]["real_power_flow_ready"] is not False
            or meta["sha256"] != data["bundle"]["sha256"] or meta["target_format"] != engine):
        raise BridgeError("case_library_invalid")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        for kind in ("native", "bundle"):
            file = data[kind]
            if file != row["engines"][engine][kind] or Path(file["filename"]).name != file["filename"]:
                raise BridgeError("case_library_invalid")
            dest = Path(temp) / kind
            shutil.copyfile(folder / file["filename"], dest)
            with dest.open("rb") as stream:
                key = hashlib.file_digest(stream, "sha256").hexdigest()
            if key != file["sha256"] or key != file["artifact"] or dest.stat().st_size != file["bytes"]:
                raise BridgeError("case_library_invalid")
            dest.replace(directory / key)
    meta["expires_at"] = time.time() + 86390
    return dict(**data, demo_only=True, operating_case_verified=False, prebuilt=True,
                evidence_location="bundle: source-model.json, demo-assumptions.json, element-map.json")


def observations(bus, case_id, grid, directory):
    """Publish scoped evidence only. Never route a partial archive to a solver."""
    import re
    import zipfile

    path = getattr(bus, "observation_library_path", None)
    if not path:
        return None
    schema = "national-grid-observations/1"
    doc = observation_catalog(bus)
    matches = [r for r in doc["cases"] if r["grid_id"] == grid and r["case_id"] == case_id]
    if not matches:
        return None
    if len(matches) != 1 or not re.fullmatch("[0-9a-f]{64}", matches[0]["sha256"]):
        raise BridgeError("case_library_invalid")
    key = matches[0]["sha256"]
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with tempfile.TemporaryDirectory(dir=directory) as temp:
        dest = Path(temp) / "observations.zip"
        shutil.copyfile(Path(path) / (key + ".zip"), dest)
        with dest.open("rb") as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != key:
                raise BridgeError("case_library_invalid")
        with zipfile.ZipFile(dest) as archive:
            meta = json.loads(archive.read("manifest.json"))
        if (meta.get("schema") != schema or meta.get("real_power_flow_ready") is not False
                or meta.get("atlas_fingerprint") != bus.fingerprint or meta.get("grid_id") != grid
                or meta.get("case_id") != case_id or not meta.get("blockers")
                or (hasattr(bus, "expected_source") and meta["grid_observation"].get("source") != bus.expected_source)):
            raise BridgeError("case_library_invalid")
        size = dest.stat().st_size
        dest.replace(directory / key)
    return dict(schema=schema, artifact=key, sha256=key, bytes=size, filename="observations.zip",
                real_power_flow_ready=False, counts=meta["counts"], line_gaps=meta["line_gaps"],
                grid_observation=meta["grid_observation"], expires_at=time.time()+86390)


def historical_bus(live, atlas, folder):
    """Bounded to the original source. No live query fallback or shared job store."""
    from .private_replay import create_bus

    archive = create_bus(live.root / "historical-grid", atlas)
    archive.observation_library_path = folder
    archive.expected_source = live.fingerprint
    observation_catalog(archive)
    return archive


def observation_catalog(bus):
    doc = json.loads((Path(bus.observation_library_path) / "catalog.json").read_text())
    if (not hasattr(bus, "archive") or doc.get("schema") != "national-grid-observations/1"
            or doc.get("atlas_fingerprint") != bus.fingerprint or doc.get("real_power_flow_ready") is not False
            or (hasattr(bus, "expected_source") and doc.get("source_fingerprint") != bus.expected_source)):
        raise BridgeError("national_case_source_changed")
    return doc
