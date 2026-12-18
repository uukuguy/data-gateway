"""Benchmark a live catalog copy in a temporary directory. No source calls or active writes."""
import hashlib
import json
import os
import sqlite3
import statistics
import tempfile
import time
from pathlib import Path

from epri_national_dispatch_bus.operations import NationalBus


def benchmark(source, catalog, key, repeats=5):
    rows = source.execute(
        "SELECT r.identity,r.payload FROM records r JOIN targets t "
        "ON r.target=t.key AND r.generation=t.active WHERE r.target=?", (key,)
    ).fetchall()
    if not rows:
        raise ValueError(f"No active generation for {key}")
    switch_ms, page_ms, staging_ms = [], [], []
    for i in range(repeats + 1):
        generation = str(i)
        elapsed = 0
        with catalog.db() as db:
            catalog._retire_atlas(db, key)
            db.execute("INSERT OR IGNORE INTO targets(key) VALUES(?)", (key,))
            db.execute("UPDATE targets SET staging=? WHERE key=?", (generation, key))
        for offset in range(0, len(rows), 200):
            chunk = rows[offset:offset + 200]
            with catalog.db() as db:
                db.executemany("INSERT INTO records VALUES(?,?,?,?)",
                               [(key, generation, identity, payload) for identity, payload in chunk])
                items = [(identity, json.loads(payload)) for identity, payload in chunk]
                start = time.perf_counter()
                catalog._stage_atlas(db, key, generation, items)
                duration = (time.perf_counter() - start) * 1000
                if i:
                    page_ms.append(duration)
                elapsed += duration
        with catalog.db() as db:
            db.execute("BEGIN IMMEDIATE")
            start = time.perf_counter()
            catalog._refresh_atlas(db, key, generation)
            db.execute("UPDATE targets SET active=staging,staging=NULL,updated=? WHERE key=?",
                       (time.time(), key))
            duration = (time.perf_counter() - start) * 1000
            if i:
                switch_ms.append(duration)
                staging_ms.append(elapsed)
            db.execute("DELETE FROM records WHERE target=? AND generation<>?", (key, generation))
        from epri_national_dispatch_bus.data_atlas import _records
        if len(_records(catalog, key)) != len(rows):
            raise ValueError("Published generation incomplete")
    return dict(rows=len(rows), switch_ms=[round(t, 2) for t in switch_ms],
                median_switch_ms=round(statistics.median(switch_ms), 2),
                max_page_ms=round(max(page_ms), 2),
                median_total_staging_ms=round(statistics.median(staging_ms), 2))


def main():
    config = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())
    provider = config["tool_connections"]["epri-national-dispatch-bus"]
    fingerprint = provider.get("source_fingerprint") or hashlib.sha256(provider["url"].encode()).hexdigest()
    path = Path(provider["state_path"]) / "directory-catalog" / (hashlib.sha256(fingerprint.encode()).hexdigest() + ".sqlite3")
    with tempfile.TemporaryDirectory() as tmp, sqlite3.connect(path.as_uri() + "?mode=ro", uri=True) as source:
        catalog = NationalBus(dict(url="http://fixture", state_path=tmp)).directory_catalog()
        for key in ("dictionary:metrics", "dictionary:tables"):
            print(key, json.dumps(benchmark(source, catalog, key)), flush=True)


if __name__ == "__main__":
    main()
