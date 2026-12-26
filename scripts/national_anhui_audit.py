"""Check exact-minute coverage without averaging sources or imputing inputs."""

from collections import defaultdict
from datetime import datetime
import gzip
import json
import os
from .national_week_capture import OUT, SOURCE, save
from .national_week_report import valid


def audit():
    os.umask(0o077)
    plan = json.loads((OUT / "anhui-peak.json").read_text())
    t = datetime.fromisoformat(plan["peak"])
    slot = f"V{t.minute:02}"
    stats = {}
    paths = []
    for base, ids, n in plan["jobs"]:
        entry = stats.setdefault(
            base, dict(target=0, queried=0, any_value=0, by_metric={}, pq_same_source=0)
        )
        entry["target"] += len(ids)
        folder = OUT / "devices" / str(t.date()) / base
        for path in folder.glob(f"{t.hour:02}-{n:04}-*.json.gz"):
            d = json.loads(gzip.decompress(path.read_bytes()))
            first = d["filters"][0]
            if first["value"] != ids or d["source"] != SOURCE or not d.get("job_id"):
                continue
            key = first["field"]
            seen = defaultdict(set)
            metrics = defaultdict(set)
            for r in d["rows"]:
                if (
                    int(r["CREATE_TIME"]) != int(t.replace(minute=0).timestamp() * 1000)
                    or r[key] not in ids
                ):
                    raise ValueError("wrong batch")
                if valid(r[slot]):
                    seen[r[key], r["DATASOURCE_ID"]].add(r["MEAS_TYPE"])
                    metrics[r["MEAS_TYPE"]].add(r[key])
            entry["queried"] += len(ids)
            entry["any_value"] += len({k for k, _ in seen})
            entry["pq_same_source"] += len(
                {k for (k, s), m in seen.items() if s and {"00002001", "00002002"} <= m}
            )
            for k, v in metrics.items():
                entry["by_metric"][k] = entry["by_metric"].get(k, 0) + len(v)
            paths.append(str(path.relative_to(OUT)))
            break
    result = dict(
        peak=plan["peak"], planned=len(plan["jobs"]), downloaded=len(paths), stats=stats
    )
    print(json.dumps(result, indent=2))
    save(OUT / "anhui-coverage.json", dict(**result, files=paths))


if __name__ == "__main__":
    audit()
