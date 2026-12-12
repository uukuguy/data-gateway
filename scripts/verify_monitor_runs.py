"""On-site check of the two November runs. Never outputs or exports log rows."""

import argparse
from datetime import datetime
import json
from pathlib import Path
import tempfile

from data_gateway.monitor_store import MonitorStore, DAY

# Use historical event time so this read-only check also works on archived rotations.
AS_OF = int(datetime.fromisoformat("2026-11-12T00:00:00+08:00").timestamp())
EXPECTED = {
    "attempt_b12805721862dc14": (51, 36, 36),
    "attempt_1da1d9adbdd1a835": (126, 1188, 1188),
}


def verify(log):
    with tempfile.TemporaryDirectory(prefix="monitor-review-") as directory:
        store = MonitorStore(Path(directory) / "index.sqlite", log)
        malformed = 0
        for _ in range(100):
            progress = store.ingest(AS_OF)
            malformed += progress["malformed"]
            if progress["state"] != "backfilling":
                break
        else:
            return {"verified": False, "reason": "backfill_limit"}
        report = {"verified": not malformed, "malformed": malformed, "runs": {}}
        for run, baseline in EXPECTED.items():
            counts = store.report(AS_OF - 6 * DAY, AS_OF, "1h", {"run_id": run}, 0, 1)[
                "counts"
            ]
            with store.db() as db:
                pending = db.execute(
                    "SELECT count(*) FROM events WHERE run_id=? AND (status='running' OR status IS NULL)",
                    (run,),
                ).fetchone()[0]
            delta = {
                key: counts[key] - expected
                for key, expected in zip(
                    ("tools", "sources", "responses"), baseline, strict=True
                )
            }
            report["runs"][run] = {
                "observed": counts,
                "delta": delta,
                "unfinished": pending,
            }
            if pending or any(delta.values()):
                report["verified"] = False
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "log", type=Path, help="Local calls.jsonl with adjacent .1 to .5 rotations"
    )
    args = parser.parse_args()
    packet = verify(args.log)
    print(json.dumps(packet, sort_keys=True))
    raise SystemExit(0 if packet["verified"] else 1)
