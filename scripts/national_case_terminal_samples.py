"""Read exact grid-time samples at line terminals. Preserve distinct reporting sources."""

import asyncio
from collections import defaultdict
from datetime import datetime
import json

from .national_terminal_sources import discover, inventory_path, validate, window
from .national_case_evidence import ROOT, ENDS, batches, scopes, setup


def terminal_ids(limit):
    ends = defaultdict(list)
    for path in (ROOT / ENDS).glob("*.json"):
        doc = json.loads(path.read_text())
        for r in doc["rows"]:
            ends[str(r["LINE_ID"])].append(str(r["ID"]))
    chosen = set()
    for _, case in scopes():
        candidates = [r["id"] for r in case["lines"] if len(ends[r["id"]]) == 2]
        for line in candidates[:limit]:
            chosen.update(ends[line])
    return chosen


async def measure(limit):
    point = json.loads((ROOT / "snapshot.json").read_text())
    dt = datetime.fromisoformat(point["time"])
    table = "SG_DEV_ACLINE_H1_MEA_" + str(dt.year)
    slot = point["slot"]
    cols = [
        "ID",
        "ACLINEEND_ID",
        "ST_ID",
        "CREATE_TIME",
        "DATASOURCE_ID",
        "MEAS_TYPE",
        slot,
    ]
    ids = terminal_ids(limit)
    if limit is None:
        ids -= set(samples(point))
    async with setup() as session:
        _, extra = window(point)
        if limit is None:
            extra.append(await discover(session, point))
        rows = await batches(
            session,
            table,
            "ACLINEEND_ID",
            ids,
            columns=cols,
            size=100,
            extra=extra,
        )
        if limit is None:
            await discover(session, point)
    print(
        "Requested terminals",
        len(ids),
        "Returned",
        len({r["ACLINEEND_ID"] for r in rows}),
    )


def samples(point, *, require_recheck=False):
    dt = datetime.fromisoformat(point["time"]).replace(minute=0)
    table = "SG_DEV_ACLINE_H1_MEA_" + str(dt.year)
    slot = point["slot"]
    by_end = {}
    _, expected = window(point)
    allowed = [expected[:1], expected]
    path = inventory_path(point)
    sources = None
    if path.exists():
        inventory = json.loads(path.read_text())
        sources = validate(inventory, point)
        allowed.append(
            [*expected, dict(field="DATASOURCE_ID", op="in", value=sorted(sources))]
        )
    for path in sorted((ROOT / table).glob("*.json")):
        doc = json.loads(path.read_text())
        filters = doc["filters"]
        if (
            filters[0]["field"] != "ACLINEEND_ID"
            or slot not in doc["columns"]
            or filters[1:] not in allowed
        ):
            continue
        ids = filters[0]["value"]
        if (
            doc["table"] != table
            or filters[0]["op"] != "in"
            or not isinstance(ids, list)
            or not ids
            or len(set(ids)) != len(ids)
            or not doc.get("job_id")
            or not doc.get("retrieved")
            or not {
                "ACLINEEND_ID",
                "ST_ID",
                "CREATE_TIME",
                "DATASOURCE_ID",
                "MEAS_TYPE",
                slot,
            }.issubset(doc["columns"])
        ):
            raise ValueError("Invalid terminal query")
        if doc["source"] != point["source"]:
            raise ValueError("Observation source mismatch")
        batch = {
            i: dict(job_id=doc["job_id"], retrieved=doc["retrieved"], rows=[])
            for i in filters[0]["value"]
        }
        for row in doc["rows"]:
            is_pq = row["MEAS_TYPE"] in expected[1]["value"]
            if (
                (len(filters) >= 3 and not is_pq)
                or (
                    is_pq
                    and sources is not None
                    and row["DATASOURCE_ID"] not in sources
                )
                or str(row["ACLINEEND_ID"]) not in batch
                or slot not in row
            ):
                raise ValueError("Terminal outside requested source scope")
            if str(row["CREATE_TIME"]) != str(int(dt.timestamp() * 1000)):
                raise ValueError("Unexpected hour")
            batch[str(row["ACLINEEND_ID"])]["rows"].append(row)
        retrieved = datetime.fromisoformat(doc["retrieved"])
        if (
            len(filters) == 4
            and require_recheck
            and retrieved > datetime.fromisoformat(inventory["retrieved"])
        ):
            raise ValueError("Recheck source inventory after terminal collection")
        for key, entry in batch.items():
            if key in by_end:
                previous = datetime.fromisoformat(by_end[key]["retrieved"])
                if retrieved == previous and entry != by_end[key]:
                    raise ValueError("Ambiguous simultaneous terminal batches")
                if retrieved < previous:
                    continue
            by_end[key] = entry
    return by_end


if __name__ == "__main__":
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--lines-per-grid", type=int, default=1)
    group.add_argument(
        "--all",
        action="store_true",
        help="Collect all confirmed two-end lines in the first batch",
    )
    args = parser.parse_args()
    if args.lines_per_grid <= 0:
        parser.error("Expected a positive limit")
    asyncio.run(measure(None if args.all else args.lines_per_grid))
