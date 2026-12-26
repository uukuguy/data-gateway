"""Recheck the fixed branch selection in the preceding hour, without reselecting."""

import asyncio
from collections import defaultdict
from datetime import datetime, timedelta
import json
import os
import zipfile
from .national_branch_experiment import METRICS, reading, replay
from .national_case_evidence import ROOT, setup, batches
from .national_terminal_sources import window


async def check(folder):
    import pandapower as pp

    point = json.loads((ROOT / "snapshot.json").read_text())
    at = datetime.fromisoformat(point["time"]) - timedelta(hours=1)
    table, filters = window(dict(point, time=at.isoformat()))
    chosen = json.loads((folder / "replays/index.json").read_text())
    fixed = [r for r in chosen if r["observation_time"] == point["time"]]
    if not fixed:
        raise ValueError("No fixed selection")
    ids = set()
    sources = set()
    nets = []
    for row in fixed:
        net = pp.from_json(folder / "replays" / row["file"])
        ends = list(net.bus.name)
        ids.update(ends)
        sources.add(row["source"])
        nets.append((row, ends, net.bus.vn_kv.at[0]))
    filters[1]["value"] = METRICS
    filters.append(dict(field="DATASOURCE_ID", op="in", value=sorted(sources)))
    cache = folder / "holdout"
    cache.mkdir(exist_ok=True)
    slots = ["V%02d" % m for m in range(50, 60)]
    async with setup() as session:
        await batches(
            session,
            table,
            "ACLINEEND_ID",
            ids,
            size=80,
            columns=[
                "ACLINEEND_ID",
                "DATASOURCE_ID",
                "CREATE_TIME",
                "MEAS_TYPE",
                "ST_ID",
                *slots,
            ],
            extra=filters,
            root=cache,
        )
    data = defaultdict(list)
    expected = [dict(field="ACLINEEND_ID", op="in", value=sorted(ids)), *filters]
    docs = [
        d
        for f in (cache / table).glob("*.json")
        if (d := json.loads(f.read_text()))["filters"] == expected
    ]
    (doc,) = docs
    if doc["source"] != point["source"] or doc["table"] != table:
        raise ValueError("Wrong source")
    for x in doc["rows"]:
        if str(x["CREATE_TIME"]) != str(int(at.replace(minute=0).timestamp() * 1000)):
            raise ValueError("Wrong hour")
        data[x["ACLINEEND_ID"], x["DATASOURCE_ID"], x["MEAS_TYPE"]].append(x)
    report = []
    for row, ends, vn in nets:
        with zipfile.ZipFile(
            ROOT.parent / "observations" / (row["observation_sha256"] + ".zip")
        ) as z:
            (line,) = [
                a
                for a in json.loads(z.read("lines.json"))
                if a["atlas"]["id"] == row["line_id"]
            ]
        for slot in slots:
            stamp = at.replace(minute=int(slot[1:])).isoformat()
            result = dict(
                grid=row["grid"],
                time=stamp,
                job=doc["job_id"],
                line_id=row["line_id"],
                source=row["source"],
            )
            try:
                samples = [reading(data, k, row["source"], slot) for k in ends]
                net = replay(line, vn, ends, samples, stamp, row["source"])
                result.update(
                    errors=net.gateway_quality["errors"],
                    measured=net.gateway_quality["measured"],
                )
            except (ValueError, pp.LoadflowNotConverged) as exc:
                result["rejected"] = str(exc)
            report.append(result)
        errors = [
            max(v["errors"].values())
            for v in report
            if v["grid"] == row["grid"] and "errors" in v
        ]
        print(
            row["grid"],
            len(errors),
            sum(y <= 0.02 for y in errors),
            max(errors, default=None),
        )
    (cache / "report.json").write_text(
        json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)
    )


if __name__ == "__main__":
    os.umask(0o077)
    asyncio.run(check(ROOT.parent / "experiment" / "pilot"))
