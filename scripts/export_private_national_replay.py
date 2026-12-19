"""Run inside the trial provider. Stream only active catalog rows and completed measurement windows."""

import gzip
import json
import os
import sys

from epri_national_dispatch_bus.operations import NationalBus

cfg = json.load(open(os.environ["DATA_GATEWAY_CONFIG"]))["tool_connections"]["epri-national-dispatch-bus"]
bus = NationalBus(cfg)
catalog = bus.directory_catalog()
measurements = bus.measurements()
with gzip.open(sys.stdout.buffer, "wt", compresslevel=2) as output:

    def emit(*args):
        print(json.dumps(args, ensure_ascii=False, separators=(",", ":")), file=output)

    if "--records" in sys.argv:
        with bus.db() as db:
            db.execute("BEGIN")
            for job, plan in db.execute("SELECT id,plan FROM jobs WHERE state='succeeded' ORDER BY rowid"):
                emit("request", json.loads(plan)["request"])
                for (payload,) in db.execute("SELECT payload FROM records WHERE job=? ORDER BY seq", (job,)):
                    item = json.loads(payload)
                    emit("row", item["row"], item["codes"])
        emit("done")
        sys.exit(0)
    emit("defaults", cfg["metric_defaults"])
    with measurements.engine._db() as db:
        db.execute("BEGIN")
        for (job,) in db.execute("SELECT id FROM jobs WHERE state='succeeded' ORDER BY rowid"):
            plan, q = measurements._plan(job)
            emit(
                "window",
                q["method"],
                q["metric_id"],
                q["data_source_id"],
                q["sample_minutes"],
                plan.shards[0].start,
                plan.shards[-1].end,
                q["object_ids"],
            )
            for series, stamp, value, quality in db.execute(
                "SELECT series,time,value,quality FROM points WHERE job=? ORDER BY seq", (job,)
            ):
                emit("point", json.loads(series)["object_id"], stamp, value, quality)
    with catalog.db() as db:
        db.execute("BEGIN")
        for table in ("targets", "records", "atlas_generations", "atlas_metrics", "atlas_table_families"):
            sql = {
                "records": "SELECT r.* FROM records r JOIN targets t ON t.key=r.target AND t.active=r.generation",
                "targets": "SELECT key,active,NULL,0,expected,updated,state,0,NULL,page_size FROM targets WHERE active IS NOT NULL",
            }.get(table, "SELECT * FROM " + table)
            for row in db.execute(sql):
                emit(table, *row)
    emit("done")
