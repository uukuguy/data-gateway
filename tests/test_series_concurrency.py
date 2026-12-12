"""Bounded, repeatable synthetic concurrency baseline. No network or external data."""

import asyncio
import json
import os
import resource
import sys
from datetime import datetime, timedelta
from time import perf_counter

from data_gateway.provider_access import ProviderGrant, access_scope, current_principal
from test_series_tools import START, fixture as fixture, plan, run


def test_parallel_principals_and_cache_reuse(fixture):
    build, calls, profiles, options = fixture
    users = 8
    rounds = int(os.environ.get("DG_SERIES_ROUNDS", "1"))
    assert 1 <= rounds <= 50
    end = (datetime.fromisoformat(START) + timedelta(seconds=2000)).isoformat()
    profiles[0].update(seconds=1, chunk_seconds=500, valid_to=end, cache_seconds=3600)
    grant = ProviderGrant(frozenset({"grid"}))
    active = peak = 0

    async def slow_power(object_id, start_time, end_time):
        nonlocal active, peak
        active += 1
        peak = max(active, peak)
        try:
            await asyncio.sleep(0.005)
            start = datetime.fromisoformat(start_time)
            value = int(current_principal.get())
            return {
                "status": "ok",
                "data": {
                    "unit": "MW",
                    "points": [
                        {
                            "time": (start + timedelta(seconds=i)).isoformat(),
                            "value": value,
                        }
                        for i in range(500)
                    ],
                },
            }
        finally:
            active -= 1

    options["async_power"] = slow_power
    server = build()
    refs = {}
    digests = {}

    async def client(user, mode):
        with access_scope(grant, principal=str(user)):
            if mode != "replay":
                refs[user] = await plan(
                    server,
                    series_ids=["load"],
                    operation="summary",
                    end_time=end,
                    cache_mode="refresh" if mode == "refresh" else "use",
                )
            packet = await run(
                server, refs[user], "replay" if mode == "replay" else "advance"
            )
            assert packet["status"] == "ok", packet.get("gaps")
            measured = packet["data"]["series"][0]
            assert measured["valid"] == 2000 and measured["mean"] == str(user)
            analysis = packet["provenance"]["analysis"]
            digest = analysis["result_sha256"]
            assert digests.setdefault(user, digest) == digest
            if mode != "replay":
                assert all(
                    s["cache_hit"] == (mode == "warm") for s in analysis["shards"]
                )

    async def scenario():
        elapsed = {"cold": 0, "refresh": 0, "warm": 0, "replay": 0}
        for n in range(rounds):
            for mode in ("refresh" if n else "cold", "warm", "replay"):
                before = len(calls)
                start = perf_counter()
                await asyncio.gather(*(client(user, mode) for user in range(users)))
                elapsed[mode] += perf_counter() - start
                assert len(calls) - before == (
                    users * 4 if mode in ("cold", "refresh") else 0
                )
        assert 1 < peak <= 4 and active == 0 and len(set(digests.values())) == users
        rss = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(
            json.dumps(
                dict(
                    users=users,
                    rounds=rounds,
                    source_calls=len(calls),
                    peak_active=peak,
                    seconds={k: round(v, 3) for k, v in elapsed.items()},
                    sqlite_bytes=server.series_store.path.stat().st_size,
                    process_peak_rss_bytes=(
                        rss if sys.platform == "darwin" else rss * 1024
                    ),
                )
            )
        )

    asyncio.run(scenario())


def test_distinct_plans_sharing_legacy_lock_can_run_together(tmp_path):
    import fcntl
    from data_gateway.progressive_discovery import fingerprint
    from data_gateway.series_store import SeriesStore

    store = SeriesStore(tmp_path, ttl=10, clock=lambda: 0)
    seen = {}
    for _ in range(257):
        ref = store.create("user", {})
        stripe = int(fingerprint(ref)[:2], 16)
        if stripe in seen:
            break
        seen[stripe] = ref
    other = SeriesStore(tmp_path, ttl=10, clock=lambda: 0)
    with store.lease(ref) as first, other.lease(seen[stripe]) as second:
        assert first and second
        with other.lease(ref) as duplicate:
            assert not duplicate
    with (tmp_path / f"lock-{stripe}").open("a") as legacy:
        fcntl.flock(legacy, fcntl.LOCK_EX)
        with store.lease(ref) as acquired:
            assert not acquired
    assert len(list(tmp_path.glob("plan-lock-*"))) == 2
    SeriesStore(tmp_path, clock=lambda: 11).create("user", {})
    assert not list(tmp_path.glob("plan-lock-*"))
