"""Matched historical probe for gaps in the Anhui peak, plus positive controls."""

import asyncio
import gzip
import json
import os
import random
from collections import defaultdict
from datetime import datetime, timedelta
from .national_week_capture import OUT, AC, save, setup
from .national_week_devices import capture
from .national_week_report import valid


def read(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def coverage(doc):
    key = doc["filters"][0]["field"]
    required = {"00002202"} if "BUSBAR" in doc["table"] else {"00002001", "00002002"}
    values = defaultdict(set)
    for r in doc["rows"]:
        if r["DATASOURCE_ID"]:
            for i in range(60):
                if valid(r[f"V{i:02}"]):
                    values[r[key], r["DATASOURCE_ID"], i].add(r["MEAS_TYPE"])
    return {(k, i) for (k, s, i), m in values.items() if required <= m}


async def run():
    os.umask(0o077)
    report = json.loads((OUT / "anhui-coverage.json").read_text())
    t = datetime.fromisoformat(report["peak"])
    groups = defaultdict(set)
    observed = defaultdict(set)
    for f in report["files"]:
        d = read(OUT / f)
        b = d["table"].split("_H1")[0]
        groups[b].update(d["filters"][0]["value"])
        observed[b].update(coverage(d))
    tests = {}
    for b, ids in groups.items():
        got = {k for k, i in observed[b] if i == t.minute}
        missing = ids - got
        controls = random.Random(42).sample(sorted(got), 50)
        tests[b] = (missing, set(controls))
        print(
            b,
            len(ids),
            len(missing),
            len(ids - {k for k, i in observed[b]}),
            min(sum((k, i) in observed[b] for k in ids) for i in range(60)),
        )
    results = {}
    async with setup() as s:
        for days in [7, 28]:
            day = t.date() - timedelta(days=days)
            results[str(day)] = {}
            for b, (missing, controls) in tests.items():
                ids = sorted(missing | controls)
                step = 90 if b == AC else 150
                seen = set()
                for n in range(0, len(ids), step):
                    batch = ids[n : n + step]
                    num = 8000 + n // step
                    await capture(s, b, batch, day, t.hour, num)
                    folder = OUT / "devices" / str(day) / b
                    (doc,) = [
                        x
                        for x in map(
                            read, folder.glob(f"{t.hour:02}-{num:04}-*.json.gz")
                        )
                        if x["filters"][0]["value"] == batch
                    ]
                    seen.update(coverage(doc))
                got = {k for k, i in seen if i == t.minute}
                result = dict(
                    missing=len(missing),
                    recovered=len(missing & got),
                    any_minute=len(missing & {k for k, i in seen}),
                    controls=len(controls & got),
                    sample=len(controls),
                )
                print(day, b, result)
                results[str(day)][b] = result
                save(OUT / "anhui-compare.json", results)


if __name__ == "__main__":
    asyncio.run(run())
