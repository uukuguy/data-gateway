"""Offline observations for a306bef. Run from repo root with .venv/bin/python.
Print observations, without asserting that a defect must remain present.
"""
import asyncio
import json
import os
import sqlite3
import subprocess
import sys
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import MagicMock, patch
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(ROOT), str(ROOT / "providers/epri-national-dispatch-bus/src")]

from data_gateway.derived_trial import SliceViews
from data_gateway.dynamic_slice import DynamicSlice
from data_gateway.server import create_server
from data_gateway.service import Gateway
from epri_national_dispatch_bus.execution import Page, QueryEngine
from epri_national_dispatch_bus.planning import plan_query
from epri_national_dispatch_bus.operations import NationalBus
from scripts.build_dictionary_index import build


async def metadata(root):
    source = root / "source.jsonl"
    source.write_text("")
    index = root / "index.sqlite"
    build(source, index)
    with sqlite3.connect(index) as db:
        for pos, code in enumerate(["A1", "A2", "B1", "B2"]):
            db.execute("INSERT INTO entries VALUES ('fixture',1,?,'field','sample',?,?,'{}',NULL)",
                       (pos, code, code))
    config = root / "gateway.json"
    config.write_text('{"toolset_sources":[],"limits":{"cache_path":null}}')
    with patch.dict(os.environ, {"DATA_GATEWAY_STANDARD_DICTIONARY": str(index),
                                 "DATA_GATEWAY_STATE_DIR": str(root / "state"),
                                 "DATA_GATEWAY_ENABLE_DERIVED_PREVIEW": "1"}):
        server = create_server(Gateway.from_file(config))
        page = await server.call_tool("search_gateway_dictionary", {"queries": ["A", "B"], "limit": 2})
        data = page.structuredContent["data"]
        print("batch", [r["code"] for r in data["rows"]], data["query_hits"], data["truncated"])
        response = await server.call_tool("resolve_gateway_metadata", {
            "queries": ["A"], "include_dictionary": False, "include_slice_views": False,
            "include_metric_bindings": False, "include_national_catalog": True})
        packet = response.structuredContent
        print("catalog only", packet["status"], [v["gaps"][0]["reason"] for v in
              packet["data"]["sections"].values() if v.get("gaps")])
        snapshot = server._tool_manager.progressive_snapshot
        for n in (0, 1000):
            views = SliceViews(root / "state" / "slice-views")
            for i in range(n):
                views.save({"tool": "unpublished_fixture", "arguments": {"id": i}})
            snapshot()
            timings = []
            for _ in range(11):
                start = perf_counter()
                snap = snapshot()
                timings.append(1000 * (perf_counter() - start))
            print("snapshot", n, "views", len(snap.entries), "tools", round(median(timings), 2), "ms")


async def series():
    selector = {}
    async def read(name, args):
        if name == "find_business_objects":
            return {"status": "ok", "data": {"objects": [{"object_ref": {"id": "fixture"}}]}}
        if name == "list_object_metrics":
            metrics = [{"query_options": [{"metric_ref": {"id": "candidate"}}]}]
            metrics.extend({"query_options": []} for _ in range(49))
            return {"status": "ok", "data": {"metrics": metrics, "next_offset": 50}}
        if name == "discover_metric_sources":
            return {"status": "ok", "data": {**selector, "sources": [{"source_id": None, "non_null_records": 10}]}}
        if name == "query_object_series":
            return {"status": "ok", "data": {"stage": "read"}}
        raise AssertionError(name)

    client = DynamicSlice(read)
    start, end = "2026-06-01T00:00:00+08:00", "2026-06-01T00:10:00+08:00"
    candidate = await client.prepare("series", "metric", "grid", ["example"], start, end)
    print("first page", candidate["reads"][0]["requires_choice"], candidate["issues"])
    print("unknown selector", (await client.series_page({}, start, end, None))["data"]["stage"])
    selector["has_source_column"] = False
    print("no selector", (await client.series_page({}, start, end, None))["data"]["stage"])


async def jurisdiction():
    from data_gateway.semantic_slice_source import evaluate_national

    async def read(name, args):
        if name == "search_national_directory":
            return {"status": "ok", "data": {"rows": [
                {"PROPERTY_NAME_ENG": field, "DATA_TYPE": "VARCHAR"}
                for field in ("ID", "NAME", "PARENT_ID", "PG_ID", "REGION", "LEVEL")]}}
        if name == "query_national_model_records":
            return {"status": "ok", "data": {"rows": []}}
        if name in {"prepare_national_query", "advance_national_query"}:
            return {"status": "ok", "data": {"job_id": "example", "state": "succeeded"}}
        if name == "read_national_result":
            return {"status": "error", "gaps": [{"reason": "fixture_read_failed"}]}
        raise AssertionError(name)

    _, data = await evaluate_national(read, "SG_CON_SUBSTATION_B", {"substation_name": "示例站"})
    print("failed result read", data)


def freshness():
    from grid_database.database.aggregate_cache import _dameng_unchanged

    driver = MagicMock()
    marker = "2026-06-01 00:00:00"
    driver.session.return_value.__enter__.return_value.read.return_value = [{"marker": marker}]
    profile = {"built_at": "2026-06-02T00:00:00+00:00", "change_markers": {"CREATE_TIME": marker},
               "row_count": 2}
    unchanged = _dameng_unchanged(SimpleNamespace(driver=driver), SimpleNamespace(physical="fixture"),
                                  profile, force_check=True)
    print("unchanged with same maximum", unchanged, "cached count", profile["row_count"])


def interruption(root):
    plan = plan_query("fixture", "2026-06-01T00:00:00Z", "2026-06-01T00:01:00Z",
                      3600, "UTC", {"metric": "fixture"})
    engine = QueryEngine(root)
    job = engine.create(plan)
    calls = []

    def fetch(shard, cursor, timeout):
        calls.append(shard.index)
        if len(calls) == 1:
            raise SystemExit("simulate interruption between source dispatch and commit")
        return Page([])

    try:
        engine.advance(job, fetch, source_fingerprint="fixture")
    except SystemExit:
        pass
    reopened = QueryEngine(root)
    before = reopened.summary(job)["state"]
    after = reopened.advance(job, fetch, source_fingerprint="fixture", retry_failed=False)
    print("interruption", before, after["state"], "shards requested", calls)


def process_exit(root):
    """Exit a separate synthetic dispatcher without unwinding Python frames."""
    plan = plan_query("fixture", "2026-06-01T00:00:00Z", "2026-06-01T00:01:00Z",
                      3600, "UTC", {"metric": "fixture"})
    job = QueryEngine(root).create(plan)
    child = """
import os, sys
from epri_national_dispatch_bus.execution import QueryEngine

def fetch(*args):
    os._exit(19)

QueryEngine(sys.argv[1]).advance(sys.argv[2], fetch, source_fingerprint="fixture")
"""
    completed = subprocess.run([sys.executable, "-c", child, str(root), job], cwd=ROOT, timeout=30)
    if completed.returncode != 19:
        raise RuntimeError("Synthetic worker did not reach dispatch")
    engine = QueryEngine(root)
    requests = []

    def retry(shard, cursor, timeout):
        requests.append(shard.index)
        return Page([])

    resumed = engine.advance(job, retry, source_fingerprint="fixture")
    automatic = len(requests)
    retried = engine.advance(job, retry, source_fingerprint="fixture", retry_failed=True)
    print("process exit", resumed["state"], "ordinary calls", automatic, "explicit calls",
          len(requests) - automatic, retried["state"],
          [item["state"] for item in retried.get("recent_attempts", [])])


def history(root):
    def call(request, timeout):
        params = request["params"]
        if params["tablenameeng"] == "SG_META_PROPERTY":
            rows = [{"PROPERTY_NAME_ENG": {"value": k}} for k in ("ID", "CREATE_TIME", "MEAS_TYPE")]
            count = len(rows)
        else:
            # Simulate an equal-count source replacement between page requests.
            hours = [0, 2] if params["pageIndex"] == 1 else [2, 3]
            rows = [{"ID": {"value": "grid"}, "MEAS_TYPE": {"value": "metric"},
                     "CREATE_TIME": {"value": f"2025-06-15 0{h}:00:00"}} for h in hours]
            count = 4
        return {"success": True, "body": json.dumps({"code": "200", "data": {"count": count, "values": rows}})}

    bus = NationalBus({"state_path": str(root)}, call=call)
    job = bus.prepare_records("SG_CON_PWRGRID_H1_MEA_2025", ["ID", "CREATE_TIME", "MEAS_TYPE"],
                              domain="container", page_size=2)["job_id"]
    state = bus.advance(job, max_pages=2)
    print("history", state["state"], state["stored_rows"], [g["reason"] for g in state["gaps"]],
          [r["CREATE_TIME"] for r in bus.read(job)["rows"]])


def storage(root):
    """Compare artifact bytes at equal page boundaries with a deterministic clock."""
    from data_gateway.analysis_store import Store

    if not hasattr(Store, "put_dataset_page"):
        return
    for mode in ("cumulative", "delta"):
        store = Store(root / mode, "fixture")
        totals, all_rows, previous = {}, [], None
        with patch("data_gateway.analysis_store.time.time", return_value=1800000000):
            query = store.put("production_query", {"fixture": True})
            for page in range(1, 31):
                rows = [{"object_id": "fixture", "valid": True, "value": (page-1)*60+i} for i in range(60)]
                all_rows.extend(rows)
                if mode == "cumulative":
                    previous = store.put("dataset", {"rows": all_rows, "metadata": {"page": page}}, [query])
                else:
                    previous, _ = store.put_dataset_page(rows, {"page": page}, previous, query)
                if page in (1, 10, 20, 30):
                    totals[page] = sum(p.stat().st_size for p in store.path.glob("*.artifact"))
        assert store.get(previous, "dataset")["data"]["rows"] == all_rows
        print("artifact bytes", mode, totals)


if __name__ == "__main__":
    with TemporaryDirectory() as tmp:
        root = Path(tmp)
        asyncio.run(metadata(root))
        asyncio.run(series())
        asyncio.run(jurisdiction())
        views = SliceViews(root / "saved")
        first, second = [views.save({"tool": "fixture", "name": key, "validation": {"request_id": key}})
                         for key in ("old", "new")]
        print("view", first == second, views.load(second))
        freshness()
        interruption(root / "jobs")
        process_exit(root / "worker")
        history(root / "history")
        storage(root / "artifacts")
