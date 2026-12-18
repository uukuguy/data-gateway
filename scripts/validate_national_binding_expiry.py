"""Run in the gateway container. Exercise routing expiry on a temporary copy, no source calls."""
import json
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import time
from unittest.mock import patch

from epri_national_dispatch_bus.binding_atlas import BindingAtlas, BINDING_MAX_AGE_SECONDS


def main():
    connection = json.loads(Path(os.environ["DATA_GATEWAY_CONFIG"]).read_text())
    root = Path(connection["tool_connections"]["epri-national-dispatch-bus"]["state_path"])
    live = root / "measurements" / "jobs" / "queries.sqlite3"
    with sqlite3.connect(live.as_uri() + "?mode=ro", uri=True) as source:
        observations = source.execute("SELECT * FROM observed_metric_atlas ORDER BY rowid").fetchall()
    with TemporaryDirectory() as temp:
        atlas = BindingAtlas(Path(temp) / "copy.sqlite3")
        with sqlite3.connect(atlas.path) as db:
            db.executemany("INSERT INTO observed_metric_atlas VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)", observations)
        identities = {row[:4] for row in observations}

        def eligible():
            choices = [atlas.build_data_source_choice_point(*key) for key in identities]
            return sum(len(c["candidates"]) for c in choices), sum(
                c["recommended_option_id"] is not None for c in choices)

        current = eligible()
        if current[0] == 0:
            raise RuntimeError("Need at least one recent verified source to exercise expiry")
        future = time.time() + BINDING_MAX_AGE_SECONDS + 86400
        with patch("epri_national_dispatch_bus.binding_atlas.time") as clock:
            clock.time.return_value = future
            expired = eligible()
            if expired != (0, 0):
                raise RuntimeError("Expired observations still eligible")
            for fp, method, oid, mid in identities:
                if atlas.verified_metric_counts(fp, method, oid):
                    raise RuntimeError("Expired source retained in ranking")
                if atlas.candidate_history(fp, method, "metric_scope", [mid], oid):
                    raise RuntimeError("Expired source retained in choice history")
        with sqlite3.connect(atlas.path) as db:
            if db.execute("SELECT * FROM observed_metric_atlas ORDER BY rowid").fetchall() != observations:
                raise RuntimeError("Expiry must not rewrite historical evidence")
        if eligible() != current:
            raise RuntimeError("Unexpected change after restoring the clock")
        print(json.dumps(dict(observations=len(observations), identities=len(identities),
                              max_age_seconds=BINDING_MAX_AGE_SECONDS, eligible=current[0],
                              recommendations=current[1], expired_eligible=expired[0],
                              expired_recommendations=expired[1], history_preserved=True)))


if __name__ == "__main__":
    main()
