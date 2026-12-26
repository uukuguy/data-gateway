"""Audit local historical capture with no network requests or assumed data."""

from collections import Counter
from datetime import datetime
import gzip
import json
import math
from .national_week_capture import DAYS, OUT, ROOT, SOURCE, SLOTS, ZONE, SWITCHES, save
from .national_case_snapshot import INDICATORS, SOURCE as GRID_SOURCE


def valid(v):
    try:
        return not isinstance(v, bool) and math.isfinite(float(v))
    except (ValueError, TypeError):
        return False


def audit():
    stats = {}

    def summarize(paths):
        counts = Counter()
        for f in paths:
            d = json.loads(
                gzip.decompress(f.read_bytes()) if f.suffix == ".gz" else f.read_bytes()
            )
            if d["source"] != SOURCE or not d.get("job_id"):
                raise ValueError("Unverified source")
            counts["files"] += 1
            counts["rows"] += len(d["rows"])
            counts["empty_queries"] += not d["rows"]
            if "V00" in d["columns"]:
                for r in d["rows"]:
                    counts["finite_slots"] += sum(valid(r[k]) for k in SLOTS)
                    counts["slots"] += 60
        return dict(counts)

    grids = {
        r["grid_id"]
        for r in json.loads((ROOT.parent / "observations/catalog.json").read_text())[
            "cases"
        ]
    }
    paths = []
    for day in DAYS:
        path = ROOT / "days" / (str(day) + ".json")
        doc = json.loads(path.read_text())
        expected = {
            (grid, GRID_SOURCE, m, h)
            for grid in grids
            for m in INDICATORS
            for h in range(24)
        }
        for r in doc["rows"]:
            dt = datetime.fromtimestamp(int(r["CREATE_TIME"]) / 1000, ZONE)
            if dt.date() != day or dt.minute or dt.second:
                raise ValueError("Wrong time")
            expected.remove((r["ID"], r["DATASOURCE_ID"], r["MEAS_TYPE"], dt.hour))
        if expected:
            raise ValueError("Incomplete historical day")
        paths.append(path)
    stats["grid_days"] = summarize(paths)
    stats["switches"] = summarize(
        [OUT / "events" / f"{t}-{day}.json" for day in DAYS for t in SWITCHES]
    )
    for kind in (
        "SG_DEV_BUSBAR_B",
        "SG_CON_LOAD_B",
        "ties",
        "sections",
        "branches",
        "converters",
    ):
        stats[kind] = summarize((OUT / kind).glob("*.json"))
    stats["device_batches"] = {
        folder.name: summarize(folder.glob("*.gz"))
        for folder in (OUT / "devices" / str(DAYS[-1])).glob("*")
        if folder.is_dir()
    }
    stats["checked_at"] = datetime.now(ZONE).isoformat()
    save(OUT / "coverage.json", stats)
    print(json.dumps(stats, indent=2))


if __name__ == "__main__":
    audit()
