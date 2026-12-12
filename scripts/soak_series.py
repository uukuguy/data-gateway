"""Exercise one isolated gateway across repeated expiry and cache cycles."""

import argparse
import asyncio
from collections import Counter
from datetime import datetime, timezone
import gc
import json
import math
import os
from pathlib import Path
import time
import threading

import pytest

from data_gateway.atomic_files import atomic_write_json
from data_gateway.monitor_store import MonitorStore
from data_gateway.provider_access import ProviderGrant, access_scope, current_principal
from data_gateway.runtime_monitor import rss

from scripts.series_fixture import START, plan, run, synthetic_gateway

STAGES = (1800, 14400, 86400)


def interval(elapsed):
    return 2 if elapsed < STAGES[0] else 10 if elapsed < STAGES[1] else 30


def resources(root, store):
    files = [p for p in root.rglob("*") if p.is_file()]
    with store.tx() as db:
        jobs, pending = db.execute(
            "SELECT count(*),count(*) FILTER (WHERE state IN ('queued','running','paused')) FROM jobs"
        ).fetchone()
        shards = db.execute("SELECT count(*) FROM shards").fetchone()[0]
        writers = db.execute("SELECT count(*) FROM cache_writers").fetchone()[0]
    return dict(
        rss_bytes=rss(),
        cpu_seconds=time.process_time(),
        objects=len(gc.get_objects()),
        tasks=len(asyncio.all_tasks()),
        threads=threading.active_count(),
        descriptors=len(os.listdir("/dev/fd")),
        files=len(files),
        disk_bytes=sum(p.stat().st_size for p in files),
        sqlite_bytes=store.path.stat().st_size,
        log_bytes=sum(p.stat().st_size for p in files if "calls.jsonl" in p.name),
        wal_bytes=sum(p.stat().st_size for p in files if p.name.endswith("-wal")),
        locks=sum(p.name.startswith("plan-lock-") for p in files),
        jobs=jobs,
        pending=pending,
        shards=shards,
        writers=writers,
    )


async def exercise(root, duration, ttl, tick, patch):
    patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "calls.jsonl"))
    build, calls, profiles, options = synthetic_gateway(root, patch)
    users = range(8)
    grant = ProviderGrant(frozenset({"grid", "audit"}))
    active = peak = 0

    async def power(object_id, start_time, end_time):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        try:
            await asyncio.sleep(0.003)
            value = (100 if start_time == START else 120) + int(current_principal.get())
            return {
                "status": "ok",
                "data": {
                    "unit": "MW",
                    "points": [{"time": start_time, "value": value}],
                },
            }
        finally:
            active -= 1

    options["async_power"] = power
    server = build()
    store = server.series_store
    store.ttl = ttl
    monitor = MonitorStore(root / "monitor.sqlite", server.diagnostics.path)
    refs = {}
    latency = []
    digests = {}
    counts = Counter()

    async def client(user, mode):
        with access_scope(grant, principal=str(user)):
            t = time.monotonic()
            if mode != "replay":
                refs[user] = await plan(
                    server, cache_mode="refresh" if mode == "refresh" else "use"
                )
            response = await run(
                server, refs[user], "replay" if mode == "replay" else "advance"
            )
            latency.append((time.monotonic() - t) * 1000)
            assert response["status"] == "ok"
            assert response["data"]["comparison"]["difference"] == str(user - 2)
            analysis = response["provenance"]["analysis"]
            assert (
                digests.setdefault(user, analysis["result_sha256"])
                == analysis["result_sha256"]
            )
            if mode != "replay":
                assert all(
                    r["cache_hit"] == (mode == "warm") for r in analysis["shards"]
                )
            counts[mode] += 1

    start = last_sample = time.monotonic()
    last_cycle = start
    sample_due = 0
    max_gap = 0
    completed_stages = []
    with (root / "samples.jsonl").open("x", buffering=1) as out:
        while True:
            cycle = time.monotonic()
            elapsed = cycle - start
            max_gap = max(max_gap, cycle - last_cycle)
            last_cycle = cycle
            for mode in ("refresh", "warm", "replay"):
                calls.clear()
                async with asyncio.timeout(30):
                    await asyncio.gather(*(client(user, mode) for user in users))
                assert len(calls) == (24 if mode == "refresh" else 0)
                counts["source_calls"] += len(calls)
            assert active == 0 and 1 < peak <= 4 and len(set(digests.values())) == 8
            now = int(time.time())
            coverage = monitor.ingest(now)
            counts["log_lines"] += coverage["lines"]
            counts["malformed"] += coverage["malformed"]
            monitor.sample(
                now,
                dict(
                    process="soak",
                    cpu_seconds=time.process_time(),
                    rss_bytes=rss(),
                    active=active,
                    running_jobs=0,
                ),
                coverage["state"] == "ok",
            )
            finished = time.monotonic()
            elapsed = finished - start
            crossed = [t for t in STAGES if t <= elapsed and t not in completed_stages]
            if elapsed >= sample_due or crossed or elapsed >= duration:
                completed_stages.extend(crossed)
                sample = dict(
                    at=datetime.now(timezone.utc).isoformat(),
                    pid=os.getpid(),
                    elapsed=round(elapsed, 3),
                    stage_seconds=completed_stages,
                    target_seconds=duration,
                    ttl=ttl,
                    counts=dict(counts),
                    max_cycle_gap=round(max_gap, 3),
                    peak_active=peak,
                    p95_ms=round(
                        sorted(latency)[math.ceil(len(latency) * 0.95) - 1], 3
                    ),
                    per_second=round(len(latency) / (finished - last_sample), 3),
                    coverage=coverage["state"],
                    **resources(root, store),
                )
                assert sample["pending"] == sample["writers"] == 0
                assert sample["locks"] <= sample["jobs"] <= store.max_jobs
                assert sample["disk_bytes"] < 1 << 30
                out.write(json.dumps(sample) + "\n")
                atomic_write_json(root / "latest.json", sample)
                latency.clear()
                last_sample = finished
                sample_due = elapsed + min(60, max(5, duration / 100))
            if elapsed >= duration:
                return sample
            period = tick or interval(elapsed)
            await asyncio.sleep(
                max(0, min(start + duration, cycle + period) - time.monotonic())
            )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--seconds", type=int, default=60)
    parser.add_argument("--ttl", type=int, default=90)
    parser.add_argument("--tick", type=float)
    args = parser.parse_args()
    if (
        not __debug__
        or args.seconds < 1
        or args.ttl < 1
        or (args.tick is not None and not 0.1 <= args.tick <= 60)
    ):
        parser.error(
            "Use positive duration and TTL, enabled assertions and 0.1–60 s tick"
        )
    root = args.output.resolve()
    root.mkdir(parents=True, exist_ok=False, mode=0o700)
    atomic_write_json(
        root / "run.json",
        dict(
            pid=os.getpid(),
            started=datetime.now(timezone.utc).isoformat(),
            seconds=args.seconds,
            ttl=args.ttl,
            tick=args.tick,
        ),
    )
    try:
        with pytest.MonkeyPatch.context() as patch:
            result = asyncio.run(
                exercise(root, args.seconds, args.ttl, args.tick, patch)
            )
    except BaseException as exc:
        atomic_write_json(
            root / "failure.json", dict(error=type(exc).__name__, pid=os.getpid())
        )
        raise
    atomic_write_json(root / "finished.json", result)
    print(json.dumps(result), flush=True)


if __name__ == "__main__":
    main()
