"""Single-page, non-retrying AH5 reads. Default mode is offline."""

import asyncio
import json
import os
from datetime import datetime
from .national_case_evidence import setup, original_rows
from .national_week_capture import OUT, SOURCE, save
from .national_anhui_compare import valid
from epri_national_dispatch_bus.ah4 import REF

CACHE = OUT / "ah5-points"
TARGETS = ("06:03", "08:28", "14:14", "18:47")


def requests(r, time):
    t = datetime.fromisoformat(time)
    if (
        t.isoformat() not in [f"2026-12-18T{x}:00+08:00" for x in TARGETS]
        or r["source"] != "0021990100"
    ):
        raise ValueError("Outside AH5 scope")
    extended = r.get("series_code") == "SGAI-AH13"
    if extended:
        old = json.loads((OUT / "SGAI-AH5/ah5.json").read_text())["items"][0]["record"]
        previous = iter(requests(old, time))
    for table, count in (
        [("BUSBAR", 29), ("TRANSFMWD", 27), ("ACLINE", 92)]
        if extended
        else [("BUSBAR", 10), ("TRANSFMWD", 9), ("ACLINE", 35)]
    ):
        key = "ACLINEEND_ID" if table == "ACLINE" else "ID"
        ids = {
            x["id"] for x in r["boundary"] if x["table"].startswith("SG_DEV_" + table)
        }
        metrics = ["00002001", "00002002"]
        if table == "BUSBAR":
            ids = {k for st in r["stations"].values() for k in st["bars"]}
            metrics = ["00002202"]
        if table == "ACLINE":
            ids.update(k for line in r["lines"] for k in line["ends"])
        if len(ids) != count:
            raise ValueError("Unexpected scope")
        folder = CACHE
        if extended:
            path, old_q = next(previous)
            overlap = set(old_q["filters"][0]["value"])
            if not overlap <= ids:
                raise ValueError("AH5 port mismatch")
            checked(json.loads(path.read_text()), old_q, t)
            yield path, old_q
            ids -= overlap
            folder = OUT / "ah13-points"
        for offset in range(0, len(ids), 45):
            batch = sorted(ids)[offset : offset + 45]
            suffix = f"-{offset}" if extended else ""
            filters = [
                dict(field=key, op="in", value=batch),
                dict(field="CREATE_TIME", op="eq", value=f"{t:%Y-%m-%d %H}:00:00"),
                dict(field="MEAS_TYPE", op="in", value=metrics),
                dict(field="DATASOURCE_ID", op="in", value=[r["source"]]),
            ]
            yield (
                folder / f"{t:%H%M}-{table}{suffix}.json",
                dict(
                    table=f"SG_DEV_{table}_H1_MEA_2026",
                    columns=[
                        key,
                        "DATASOURCE_ID",
                        "CREATE_TIME",
                        "MEAS_TYPE",
                        f"V{t.minute:02}",
                    ],
                    filters=filters,
                    max_source_calls=1,
                    page_size=100,
                    wait_seconds=10,
                    sync_max_pages=1,
                ),
            )


def checked(doc, q, t):
    if doc["query"] != q or doc["source"] != SOURCE:
        raise ValueError("Unrelated evidence")
    key, *_, slot = q["columns"]
    f = q["filters"]
    expected = {(i, m) for i in f[0]["value"] for m in f[2]["value"]}
    data = {}
    for row in doc["rows"]:
        pair = row[key], row["MEAS_TYPE"]
        if (
            pair in data
            or row["DATASOURCE_ID"] != f[3]["value"][0]
            or int(row["CREATE_TIME"]) != int(t.replace(minute=0).timestamp() * 1000)
            or not valid(row[slot])
        ):
            raise ValueError("Duplicate or invalid reading")
        data[pair] = float(row[slot])
    if set(data) != expected:
        raise ValueError(f"Expected {len(expected)} rows, got {len(data)}")
    return data


async def capture(time, extended=False):
    os.umask(0o077)
    CACHE.mkdir(exist_ok=True)
    items = json.loads((OUT / "SGAI-AH5/ah5.json").read_text())["items"]
    r = next(i["record"] for i in items if i["record"]["time"] == REF)
    if extended:
        r = json.loads((OUT / "SGAI-AH13/evidence.json").read_text())["record"]
        (OUT / "ah13-points").mkdir(exist_ok=True)
    for path, q in requests(r, time):
        if path.exists():
            checked(json.loads(path.read_text()), q, datetime.fromisoformat(time))
            continue
        if not path.exists():
            marker = path.with_suffix(".pending")
            marker.touch(exist_ok=False)
            async with setup() as s:
                packet = (
                    await s.call_tool("prepare_national_query", q)
                ).structuredContent or {}
                b = packet.get("data") or {}
                gaps = [g.get("reason") for g in packet.get("gaps", [])]
                save(marker, dict(job=b.get("job_id"), state=b.get("state"), gaps=gaps))
                if (
                    b.get("state") != "succeeded"
                    or b["plan"]["source_fingerprint"] != SOURCE
                    or set(gaps) - {"row_identity_unverified"}
                ):
                    raise ValueError("Stop: inspect pending job")
                page = (
                    await s.call_tool(
                        "read_national_result", dict(job_id=b["job_id"], limit=100)
                    )
                ).structuredContent["data"]
                rows = list(
                    original_rows(dict(rows=page["rows"], codes=page["source_codes"]))
                )
                if page.get("next_cursor") or len(rows) != b["stored_rows"]:
                    raise ValueError("Incomplete result")
                save(
                    path,
                    dict(source=SOURCE, query=q, job=b["job_id"], gaps=gaps, rows=rows),
                )
                marker.unlink()
        data = checked(json.loads(path.read_text()), q, datetime.fromisoformat(time))
        print(path.name, len(data), flush=True)
        await asyncio.sleep(5)


if __name__ == "__main__":
    import argparse

    p = argparse.ArgumentParser()
    p.add_argument("--capture", choices=TARGETS, required=True)
    p.add_argument("--ah13", action="store_true")
    args = p.parse_args()
    asyncio.run(capture(f"2026-12-18T{args.capture}:00+08:00", args.ah13))
