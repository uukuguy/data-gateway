"""Two independent Capstone sessions sharing one temporary coverage index."""

import argparse
import asyncio
from contextlib import asynccontextmanager, closing
from copy import deepcopy
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
from tempfile import TemporaryDirectory
from threading import Event

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from data_gateway.service import Gateway
from scripts.check_capstone_months import serve
from scripts.validate_capstone_local_architecture import POLICY

START = "2025-01-31T23:00:00+08:00"
MID = "2025-02-01T00:00:00+08:00"
END = "2025-02-01T01:00:00+08:00"
INDEX = "list_metric_coverage_index"
REPORT = "get_metric_coverage_report"


def fixture(root, *, sample_seconds=3600):
    with closing(sqlite3.connect(root / "metadata.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY,NAME TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('01','测试电网');
            CREATE TABLE SG_SYS_MEAS_B(OBJ_ID TEXT,MEAS_ID TEXT,TABLE_NAME_ENG TEXT,MEAS_TYPE INTEGER,NAME_CHN TEXT,DESCR TEXT,PRIMARY KEY(OBJ_ID,MEAS_ID));
            INSERT INTO SG_SYS_MEAS_B VALUES('0101','P','SG_CON_PWRGRID_B',2001,'发电有功','发电有功');
            CREATE TABLE SG_DIC_MEASTYPE(CODE INTEGER PRIMARY KEY,DIMENSION TEXT);
            INSERT INTO SG_DIC_MEASTYPE VALUES(2001,'MW');
            CREATE TABLE _dg_tables(source_schema,source_table,physical_name,storage,category,row_count,schema_json,imported);
        """)
        for table in ("SG_CON_PWRGRID_B", "SG_SYS_MEAS_B", "SG_DIC_MEASTYPE"):
            columns = [
                dict(name=r[1], type_name=r[2])
                for r in db.execute(f"PRAGMA table_info({table})")
            ]
            db.execute(
                "INSERT INTO _dg_tables VALUES('SG_DATACENTER',?,?,'metadata','source_records',1,?,1)",
                (table, table, json.dumps(dict(columns=columns))),
            )
    with closing(sqlite3.connect(root / "source.sqlite")) as db, db:
        db.executescript("""
            CREATE TABLE H_2025(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,V REAL,PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME));
            INSERT INTO H_2025 VALUES('01','P','a','2025-01-31 23:00:00',0);
            INSERT INTO H_2025 VALUES('01','P','a','2025-02-01 00:00:00',NULL);
        """)
        columns = [
            dict(name=r[1], type_name=r[2])
            for r in db.execute("PRAGMA table_info(H_2025)")
        ]
    with closing(sqlite3.connect(root / "metadata.sqlite")) as db, db:
        db.execute(
            "INSERT INTO _dg_tables VALUES('SG_DATACENTER','H_2025','H_2025','data','source_records',2,?,1)",
            (json.dumps(dict(columns=columns)),),
        )
    config = root / "config/gateway.database.sqlite.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps(
            dict(
                data_backend="database",
                database=dict(
                    driver="sqlite",
                    schemas=["SG_DATACENTER"],
                    source_id="fixture",
                    data_path=str(root / "source.sqlite"),
                    metadata_path=str(root / "metadata.sqlite"),
                ),
                database_series=[
                    dict(
                        id="grid",
                        object_table="SG_DATACENTER.SG_CON_PWRGRID_B",
                        object_type="0101",
                        table_pattern="SG_DATACENTER.H_{year}",
                        value_column="V",
                        sample_seconds=sample_seconds,
                        bucket_seconds=sample_seconds,
                    )
                ],
                limits=dict(cache_path=str(root / "daily.sqlite")),
            )
        )
    )
    return Gateway.from_file(config)


async def discover_metric(call):
    found = await call("find_business_objects", object_type="grid", name="测试电网")
    (obj,) = found["objects"]
    data = await call(
        "list_object_metrics",
        object_ref=obj["object_ref"],
        measurement_id="P",
    )
    (metric,) = data["metrics"]
    (choice,) = metric["query_options"]
    assert metric["unit"] == "MW"
    return choice["metric_ref"]


async def exercise(a, b, gateway):
    calls = []
    observations = set()

    async def bind(client):
        catalog = await client.prepare()
        assert "progressive" in catalog

        async def call(tool, *, reject=None, **args):
            reply = await client.call("data_gateway_" + tool, args, catalog)
            packet = reply["structuredContent"]
            calls.append(tool)
            if reject:
                expected = (
                    "unavailable" if reject == "coverage_index_unavailable" else "error"
                )
                assert packet["status"] == expected and packet["data"] is None
                assert packet["gaps"][0]["reason"] == reject
                return packet["gaps"][0]["scope"]
            assert not reply.get("isError") and packet["status"] == "ok", (
                tool,
                packet.get("gaps"),
            )
            return packet["data"]

        return call, await discover_metric(call)

    reader, ref = await bind(a)
    writer, peer = await bind(b)
    assert ref == peer

    async def report(
        call, mode, end=MID, *, delayed=False, index_failed=False, storage="sqlite"
    ):
        data = await call(
            REPORT,
            queries=[dict(metric_ref=ref)],
            start_time=START,
            end_time=end,
            cache_mode=mode,
        )
        assert (
            data["source_revision"] == ref["revision"] and data["all_windows_queried"]
        )
        assert data["cache_storage"] == storage
        windows = [(START, MID)] if end == MID else [(START, MID), (MID, END)]
        for item, (left, right) in zip(data["items"], windows, strict=True):
            assert (item["start_time"], item["end_time"]) == (left, right)
            assert item["metric_ref"] == ref
            identity = item["observation_ref"]
            assert isinstance(identity, str) and identity
            assert (identity in observations) is (mode == "use")
            observations.add(identity)
            assert item["cache_hit"] is (mode == "use")
            superseded = delayed and left == START
            assert item["index_written"] is (
                mode != "use" and not superseded and not index_failed
            )
            assert item["cache_written"] is (mode == "refresh" and not superseded)
        return data["items"]

    async def page(offset=0, pin=None):
        args = dict(metric_ref=ref, limit=1, offset=offset)
        if pin:
            args["expected_index_ref"] = pin
        data = await reader(INDEX, **args)
        assert data["source_revision"] == ref["revision"] and data["total_entries"] == 2
        assert data["next_offset"] == (1 if not offset else None)
        assert data["index_ref"] and (not pin or data["index_ref"] == pin)
        assert data["live_data_revalidated"] is False
        (entry,) = data["entries"]
        return data["index_ref"], entry

    empty = await reader(INDEX, metric_ref=ref)
    assert empty["entries"] == [] and empty["total_entries"] == 0
    original, unchanged = await report(reader, "refresh", END)
    snapshot = deepcopy([original, unchanged])
    assert [x["assessment"]["sample_status"] for x in snapshot] == [
        "complete",
        "incomplete",
    ]
    (replacement,) = await report(writer, "refresh")
    assert replacement["result"]["data"] == original["result"]["data"]
    pin, current = await page()
    assert not matches(original, current) and matches(replacement, current)
    (cached,) = await report(reader, "use")
    assert matches(cached, current)
    (newer,) = await report(writer, "bypass")
    await reader(
        INDEX,
        metric_ref=ref,
        limit=1,
        offset=1,
        expected_index_ref=pin,
        reject="coverage_index_changed",
    )
    (still_cached,) = await report(reader, "use")
    fresh, head = await page()
    assert fresh != pin and matches(newer, head) and not matches(still_cached, head)
    assert matches(still_cached, current)
    _, tail = await page(1, fresh)
    assert matches(unchanged, tail)
    (selected,) = await report(reader, "refresh")
    final, latest = await page()
    assert final != fresh and matches(selected, latest) and not matches(newer, latest)
    _, last = await page(1, final)
    assert matches(unchanged, last)
    # Stop the two-window request between scans without holding any cache lock.
    entered, resume = Event(), Event()
    discover = gateway.discover_metric_sources

    def hold_second(**kwargs):
        if kwargs["start_time"] == MID:
            entered.set()
            assert resume.wait(20)
        return discover(**kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(gateway, "discover_metric_sources", hold_second)
        slow = asyncio.create_task(report(reader, "refresh", END, delayed=True))
        try:
            assert await asyncio.to_thread(entered.wait, 10)
            (fast,) = await report(writer, "refresh")
            assert not slow.done()
        finally:
            resume.set()
            delayed, second = await slow
    (hit,) = await report(reader, "use")
    pinned, current = await page()
    assert (
        matches(fast, current)
        and matches(hit, current)
        and not matches(delayed, current)
    )
    assert delayed["result"]["data"] == fast["result"]["data"]
    _, remaining = await page(1, pinned)
    assert matches(second, remaining)
    # Reject writes only on the disposable fixture databases, keeping reads live.
    cache = gateway.cache.path
    with closing(sqlite3.connect(cache.with_name("daily.coverage.sqlite"))) as db:
        db.execute("""CREATE TRIGGER reject_write BEFORE INSERT ON coverage
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        (unindexed,) = await report(writer, "refresh", index_failed=True)
        (cached,) = await report(reader, "use")
        same, prior = await page()
        assert same == pinned and matches(fast, prior)
        assert matches(unindexed, cached) and not matches(cached, prior)
        db.execute("DROP TRIGGER reject_write")
    (recovered,) = await report(reader, "refresh")
    repaired, updated = await page()
    assert repaired != pinned and matches(recovered, updated)
    with closing(sqlite3.connect(cache)) as db:
        db.execute("""CREATE TRIGGER reject_write BEFORE INSERT ON results
                      BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        (in_memory,) = await report(writer, "refresh", storage="memory")
        (hit,) = await report(reader, "use", storage="memory")
        after, head = await page()
        _, tail = await page(1, after)
        assert after != repaired and matches(in_memory, head) and matches(hit, head)
        assert matches(second, tail)
    index = cache.with_name("daily.coverage.sqlite")
    continuation = dict(metric_ref=ref, limit=1, offset=1, expected_index_ref=after)
    for replace in (False, True):
        saved = index.rename(index.with_suffix(".saved"))
        index.mkdir()
        try:
            gap = await reader(
                INDEX, reject="coverage_index_unavailable", **continuation
            )
            assert gap["recovery"] == "retry_same_page_after_recovery"
        finally:
            index.rmdir()
            saved.rename(index)
        if not replace:
            _, resumed = await page(1, after)
            assert matches(second, resumed)
            continue
        (replacement,) = await report(writer, "refresh", storage="memory")
        await reader(INDEX, reject="coverage_index_changed", **continuation)
        latest, first = await page()
        _, tail = await page(1, latest)
        assert latest != after and matches(replacement, first) and matches(second, tail)

    with closing(sqlite3.connect(index)) as db, db:
        db.execute("UPDATE coverage SET payload=? WHERE start=?", ("invalid-json", MID))
    gap = await reader(INDEX, metric_ref=ref, reject="coverage_index_invalid")
    assert gap["recovery"] == "repair_index"
    assert [original, unchanged] == snapshot
    assert len(observations) == 12
    assert calls.count(REPORT) == 15 and calls.count(INDEX) == 20
    return dict(
        scope="isolated_synthetic_http",
        model_called=False,
        client_sessions=2,
        calls=len(calls),
        distinct_observations=len(observations),
        first_page_replacement_detected=True,
        stale_continuation_rejected=True,
        bypass_kept_cached_identity=True,
        unchanged_window_preserved=True,
        explicit_refresh_reconciled=True,
        original_receipts_preserved=True,
        publication_flags_verified=True,
        delayed_overwrite_prevented=True,
        unaffected_second_window_written=True,
        index_failure_reconciled=True,
        index_available_after_cache_fallback=True,
        empty_index_distinguished=True,
        same_page_resumed=True,
        changed_page_restarted=True,
        corrupt_evidence_rejected=True,
    )


def matches(saved, entry):
    identity = saved.get("observation_ref")
    return (
        isinstance(identity, str)
        and bool(identity)
        and all(
            saved[k] == entry.get(k)
            for k in (
                "metric_ref",
                "start_time",
                "end_time",
                "observation_ref",
                "assessment",
                "result",
            )
        )
    )


async def run(capstone_root):
    source = (capstone_root / "packages/capstone-agent/src").resolve()
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(source))
        from capstone_agent import data_gateway_mcp

        assert Path(data_gateway_mcp.__file__).resolve().is_relative_to(source)
        root = Path(folder)
        patch.delenv("DATA_GATEWAY_ACCESS_FILE", raising=False)
        patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
        token = token_hex(24)
        gateway = fixture(root)
        app = BearerMiddleware(create_server(gateway).streamable_http_app(), token)
        async with serve(root, app, data_gateway_mcp) as make:

            @asynccontextmanager
            async def opened(name):
                client = make(name, token)
                async with client.connect() as connection:

                    @asynccontextmanager
                    async def reuse():
                        yield connection

                    yield (
                        data_gateway_mcp.DataGatewayMcp(
                            root / name, POLICY, connect=reuse
                        ),
                        connection.session,
                    )

            async with (
                opened("reader.json") as (a, sa),
                opened("writer.json") as (b, sb),
            ):
                assert sa is not sb
                return await exercise(a, b, gateway)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
