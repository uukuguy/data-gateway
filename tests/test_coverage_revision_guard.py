"""Commit on a second connection while a real two-day report is in flight."""

from contextlib import closing
import json
import sqlite3

import pytest

from data_gateway.service import Gateway
from grid_database.domain.coverage_index import CoverageIndex, source_revision
from grid_database.domain.object_metrics import ObjectMetrics

START = "2025-01-31T23:00:00+08:00"
MID = "2025-02-01T00:00:00+08:00"
END = "2025-02-01T01:00:00+08:00"


@pytest.fixture
def source(tmp_path, monkeypatch):
    path = tmp_path / "source.sqlite"
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE H_2025(ID TEXT,MEAS_TYPE TEXT,DATASOURCE_ID TEXT,CREATE_TIME TIMESTAMP,V00 REAL,
                PRIMARY KEY(ID,MEAS_TYPE,DATASOURCE_ID,CREATE_TIME));
            INSERT INTO H_2025 VALUES ('site','P','a','2025-01-31 23:00:00',1);
            INSERT INTO H_2025 VALUES ('site','P','a','2025-02-01 00:00:00',2);
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        config = tmp_path / "gateway.json"
        settings = dict(driver="sqlite", schemas=["main"], source_id="test")
        config.write_text(
            json.dumps(
                dict(
                    data_backend="database",
                    database=dict(settings, data_path=path.name),
                    metadata_database=dict(settings, metadata_path=path.name),
                    database_series=[
                        dict(
                            id="power",
                            table_pattern="main.H_{year}",
                            value_columns=["V00"],
                            sample_seconds=3600,
                            bucket_seconds=3600,
                        )
                    ],
                    limits=dict(cache_path="daily.sqlite"),
                )
            )
        )
        gateway = Gateway.from_file(config)
        ref = dict(
            mapping_id="power",
            measurement_id="P",
            measurement_object_type="plant",
            object_ref=dict(object_id="site", object_type="plant"),
            revision=source_revision(gateway),
        )

        def definitions(self, *args, **kwargs):
            return dict(
                metrics=[
                    dict(
                        query_options=[
                            dict(metric_ref=dict(ref, revision=self._revision()))
                        ]
                    )
                ]
            )

        monkeypatch.setattr(ObjectMetrics, "list", definitions)

        def commit():
            before = path.stat()
            db.execute(
                "UPDATE H_2025 SET V00=NULL WHERE CREATE_TIME='2025-02-01 00:00:00'"
            )
            assert path.stat().st_mtime_ns == before.st_mtime_ns
            assert (tmp_path / "source.sqlite-wal").stat().st_size > 0

        yield gateway, ref, commit, CoverageIndex(tmp_path / "daily.coverage.sqlite")


def report(gateway, ref, end=END, mode="use"):
    return gateway.get_metric_coverage_report(
        [{"metric_ref": ref}], START, end, cache_mode=mode
    )


def rejected(packet):
    assert packet["status"] == "error" and packet["data"] is None
    assert packet["gaps"][0]["reason"] == "source_changed"


def test_wal_only_commit_invalidates_daily_cache_and_index(source):
    gateway, ref, commit, index = source
    assert report(gateway, ref)["status"] == "ok"
    old = index.list(ref["revision"], ref)
    assert old["total_entries"] == 2
    commit()
    fresh = dict(ref, revision=source_revision(gateway))
    assert fresh != ref
    assert (
        gateway.list_metric_coverage_index(metric_ref=ref)["gaps"][0]["reason"]
        == "metric_revision_changed"
    )
    stale = report(gateway, ref)
    assert stale["status"] == "partial"
    assert all(
        x["reason"] == "metric_revision_changed"
        for x in stale["data"]["incomplete_windows"]
    )
    new = report(gateway, fresh)["data"]
    assert new["source_revision"] == fresh["revision"]
    assert not any(x["cache_hit"] for x in new["items"])
    assert [x["assessment"]["sample_status"] for x in new["items"]] == [
        "complete",
        "incomplete",
    ]
    assert index.list(ref["revision"], ref) == old


@pytest.mark.parametrize("mode", ["use", "refresh", "bypass"])
def test_change_during_second_window_blocks_publication(source, monkeypatch, mode):
    gateway, ref, commit, index = source
    if mode == "use":
        assert report(gateway, ref, MID)["status"] == "ok"
    baseline = index.list(ref["revision"], ref)
    original = ObjectMetrics.sources

    def read(self, metric_ref, start_time, end_time):
        data = original(self, metric_ref, start_time, end_time)
        if end_time == END:
            commit()
        return data

    monkeypatch.setattr(ObjectMetrics, "sources", read)
    rejected(report(gateway, ref, mode=mode))
    assert index.list(ref["revision"], ref) == baseline
    with closing(sqlite3.connect(gateway.cache.path)) as cache:
        if cache.execute("SELECT 1 FROM sqlite_master WHERE name='results'").fetchone():
            assert cache.execute("SELECT COUNT(*) FROM results").fetchone()[0] == int(
                mode == "use"
            )


@pytest.mark.parametrize("operation", ["index", "cache"])
def test_change_during_retained_read_rejects_response(source, monkeypatch, operation):
    gateway, ref, commit, index = source
    assert report(gateway, ref)["status"] == "ok"
    if operation == "index":
        original = CoverageIndex.list

        def page(*args, **kwargs):
            result = original(*args, **kwargs)
            commit()
            return result

        monkeypatch.setattr(CoverageIndex, "list", page)
        rejected(gateway.list_metric_coverage_index(metric_ref=ref))
    else:
        original = gateway.cache._read

        def cached(*args, **kwargs):
            value = original(*args, **kwargs)
            assert value
            commit()
            return value

        monkeypatch.setattr(gateway.cache, "_read", cached)
        rejected(report(gateway, ref))


def test_transient_change_reported_by_inner_read_invalidates_entire_batch(
    source, monkeypatch
):
    from data_gateway.source_errors import SourceError

    gateway, ref, _, index = source
    original = ObjectMetrics.sources

    def read(self, metric_ref, start_time, end_time):
        if end_time == END:
            raise SourceError("source_changed", "changed while reading source")
        return original(self, metric_ref, start_time, end_time)

    monkeypatch.setattr(ObjectMetrics, "sources", read)
    rejected(report(gateway, ref))
    assert not index.list(ref["revision"], ref)["entries"]


def test_duplicate_windows_reuse_one_pending_observation(source):
    gateway, ref, _, index = source
    data = gateway.get_metric_coverage_report([{"metric_ref": ref}] * 2, START, END)[
        "data"
    ]
    assert [x["cache_hit"] for x in data["items"]] == [False, False, True, True]
    assert [x["index_written"] for x in data["items"]] == [True, True, False, False]
    assert index.list(ref["revision"], ref)["total_entries"] == 2
    refs = [x["observation_ref"] for x in data["items"]]
    assert refs[:2] == refs[2:] and refs[0] != refs[1]
    assert all(x["cache_hit"] for x in report(gateway, ref)["data"]["items"])


def test_commit_during_index_write_never_exposes_old_evidence_as_current(
    source, monkeypatch
):
    gateway, ref, commit, index = source
    put = CoverageIndex.put
    updated = False

    def write(self, *args, **kwargs):
        nonlocal updated
        if not updated:
            commit()
            updated = True
        return put(self, *args, **kwargs)

    monkeypatch.setattr(CoverageIndex, "put", write)
    rejected(report(gateway, ref))
    assert updated
    assert gateway.list_metric_coverage_index()["data"]["entries"] == []
    new = dict(ref, revision=source_revision(gateway))
    recovered = report(gateway, new)["data"]
    assert not any(item["cache_hit"] for item in recovered["items"])
    assert recovered["items"][1]["assessment"]["sample_status"] == "incomplete"
    for row in index.list(ref["revision"], ref)["entries"]:
        assert row["assessment"]["sample_status"] == "complete"


@pytest.mark.parametrize("changed", ["metadata", "data"])
def test_attached_file_identity_tracks_nonempty_wal_only(tmp_path, changed):
    from grid_database.database.drivers import SQLiteDriver

    paths = {name: tmp_path / (name + ".sqlite") for name in ("metadata", "data")}
    for path in paths.values():
        with closing(sqlite3.connect(path)) as db:
            db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE items(v INTEGER);")
    driver = SQLiteDriver(data_path=paths["data"], metadata_path=paths["metadata"])
    before = driver.cache_identity()
    with closing(sqlite3.connect(paths[changed], isolation_level=None)) as db:
        db.execute("PRAGMA wal_autocheckpoint=0")
        db.execute("SELECT * FROM items").fetchall()
        assert driver.cache_identity() == before
        db.execute("INSERT INTO items VALUES(1)")
        after = driver.cache_identity()
        assert after.pop(str(paths[changed]) + "-wal")[1] > 0
        assert after == before


def series(gateway, ref, *, direct=False, end=END, mode=None):
    args = dict(start_time=START, end_time=end, source_id="a")
    if mode:
        args.update(statistics=["count", "mean"], cache_mode=mode)
    if direct:
        return gateway.query_database_series("power", "site", "P", **args)
    return gateway.query_object_series(ref, **args)


@pytest.mark.parametrize("direct", [True, False])
@pytest.mark.parametrize("mode", [None, "use", "refresh", "bypass"])
def test_series_change_during_read_rejects_raw_and_statistics(
    source, monkeypatch, mode, direct
):
    from grid_database.database import series as reader

    gateway, ref, commit, _ = source
    if mode == "use":
        series(gateway, ref, end=MID, mode="use", direct=direct)
    before = reader.read_series
    reads = []

    def read(*args, **kwargs):
        rows = before(*args, **kwargs)
        reads.append(args[4].isoformat())
        if args[5].isoformat() == END:
            commit()
        return rows

    with monkeypatch.context() as patch:
        patch.setattr(reader, "read_series", read)
        rejected(series(gateway, ref, mode=mode, direct=direct))
    if mode == "use":
        assert reads == [MID]
    if mode in ("use", "refresh"):
        with closing(sqlite3.connect(gateway.cache.path)) as db:
            # Only the fully verified first month may remain under the old key.
            assert db.execute("SELECT count(*) FROM results").fetchone()[0] == 1
    fresh = dict(ref, revision=source_revision(gateway))
    recovered = series(gateway, fresh, mode="use", direct=direct)
    assert recovered["provenance"]["source_revision"] == fresh["revision"]
    inner = recovered["data"][0]["result"]
    assert inner["provenance"]["source_revision"] == fresh["revision"]
    assert not inner["calculation"]["cache_hit"]
    assert inner["data"] == {"mean": 1.0, "count": 1}


def test_monthly_cache_only_change_rejects_entire_result(source, monkeypatch):
    gateway, ref, commit, _ = source
    series(gateway, ref, mode="use")
    original = gateway.cache._read
    hits = []

    def cached(*args, **kwargs):
        entry = original(*args, **kwargs)
        assert entry
        hits.append(True)
        if len(hits) == 2:
            commit()
        return entry

    monkeypatch.setattr(gateway.cache, "_read", cached)
    rejected(series(gateway, ref, mode="use"))
    assert len(hits) == 2


@pytest.mark.parametrize("when", [1, 2])
def test_alignment_invalidates_all_bins_when_sources_change(source, monkeypatch, when):
    gateway, ref, commit, _ = source
    queries = [dict(metric_ref=ref, source_id=k) for k in ("a", "b")]
    original = ObjectMetrics.query
    reads = []

    def query(self, *args, **kwargs):
        result = original(self, *args, **kwargs)
        reads.append(True)
        if len(reads) == when:
            commit()
        return result

    monkeypatch.setattr(ObjectMetrics, "query", query)
    rejected(gateway.align_object_metrics(queries, START, END, 3600))
    assert len(reads) == when


def test_stable_revision_is_shared_by_cached_stats_and_aligned_sources(source):
    from copy import deepcopy
    from scripts.capstone_bucket_evidence import check_series_revision

    gateway, ref, _, _ = source
    queries = [dict(metric_ref=ref, source_id=k) for k in ("a", "b")]
    args = dict(metric_ref=ref, statistics=["count", "mean"])
    series(gateway, ref, mode="use")
    cached = series(gateway, ref, mode="use")
    assert cached["data"][0]["result"]["calculation"]["cache_hit"]
    aligned = gateway.align_object_metrics(queries, START, END, 3600)
    assert check_series_revision("query_object_series", args, cached) == ref["revision"]
    assert (
        check_series_revision("align_object_metrics", {"queries": queries}, aligned)
        == ref["revision"]
    )

    broken = deepcopy(cached)
    broken["data"][0]["result"]["provenance"]["source_revision"] = "stale"
    with pytest.raises(AssertionError):
        check_series_revision("query_object_series", args, broken)
    for i in range(2):
        broken = deepcopy(aligned)
        broken["data"]["series"][i]["provenance"]["source_revision"] = "stale"
        with pytest.raises(AssertionError):
            check_series_revision("align_object_metrics", {"queries": queries}, broken)


@pytest.mark.parametrize("annual", [True, False])
def test_discovery_revision_after_scan(source, monkeypatch, annual):
    from grid_database.database import availability, series

    gateway, ref, commit, _ = source
    if annual:
        module, name = availability, "metric_availability"

        def lookup(metric):
            return gateway.get_metric_availability(metric, 2025, 2025, "a")
    else:
        module, name = series, "read_series"

        def lookup(metric):
            return gateway.discover_metric_sources(metric, START, END)

    original = getattr(module, name)

    def scan(*args, **kwargs):
        data = original(*args, **kwargs)
        commit()
        return data

    with monkeypatch.context() as patch:
        patch.setattr(module, name, scan)
        rejected(lookup(ref))
    assert lookup(ref)["gaps"][0]["reason"] == "metric_revision_changed"
    fresh = dict(ref, revision=source_revision(gateway))
    assert lookup(fresh)["data"]["source_revision"] == fresh["revision"]


def test_refresh_before_first_index_page_is_visible_even_with_identical_samples(
    source, tmp_path
):
    gateway, ref, _, _ = source
    import asyncio
    from scripts.capstone_plant_coverage import indexed_windows, observation

    async def read_page(tool, **args):
        assert tool == "list_metric_coverage_index"
        return gateway.list_metric_coverage_index(**args)["data"]

    peer = Gateway.from_file(tmp_path / "gateway.json")
    first, other = report(gateway, ref)["data"]["items"]
    (replacement,) = report(peer, ref, end=MID, mode="refresh")["data"]["items"]
    assert replacement["result"]["data"] == first["result"]["data"]
    assert replacement["observation_ref"] != first["observation_ref"]
    expected = {(START, MID): observation(first), (MID, END): observation(other)}
    with pytest.raises(AssertionError, match="daily observation replaced"):
        asyncio.run(indexed_windows(read_page, ref, expected))
    # Only an explicitly selected new receipt can be reconciled with this index.
    updated = {**expected, (START, MID): observation(replacement)}
    pages, _ = asyncio.run(indexed_windows(read_page, ref, updated))
    assert pages == 1 and expected[(START, MID)] == observation(first)
    page = gateway.list_metric_coverage_index(metric_ref=ref, limit=1)["data"]
    (current,) = page["entries"]
    assert current["observation_ref"] == replacement["observation_ref"]
    assert current["observation_ref"] != first["observation_ref"]
    cached, unchanged = report(gateway, ref)["data"]["items"]
    assert (
        cached["cache_hit"] and cached["observation_ref"] == current["observation_ref"]
    )
    assert unchanged["observation_ref"] == other["observation_ref"]
    (newer,) = report(peer, ref, end=MID, mode="bypass")["data"]["items"]
    assert newer["observation_ref"] != current["observation_ref"]
    assert newer["index_written"]
    stale = gateway.list_metric_coverage_index(
        metric_ref=ref,
        limit=1,
        offset=page["next_offset"],
        expected_index_ref=page["index_ref"],
    )
    assert stale["gaps"][0]["reason"] == "coverage_index_changed"
    (before,) = report(gateway, ref, end=MID)["data"]["items"]
    assert (
        before["cache_hit"] and before["observation_ref"] == cached["observation_ref"]
    )
    latest = gateway.list_metric_coverage_index(metric_ref=ref)["data"]["entries"]
    assert [x["observation_ref"] for x in latest] == [
        newer["observation_ref"],
        other["observation_ref"],
    ]


def test_identical_payload_and_clock_do_not_alias_new_observation(source, monkeypatch):
    gateway, ref, _, index = source
    response = {"status": "ok", "data": {"scan_complete": True, "sources": []}}
    monkeypatch.setattr(gateway, "discover_metric_sources", lambda **kw: response)
    monkeypatch.setattr(gateway.cache, "effective_now", lambda: 123.0)
    (first,) = report(gateway, ref, end=MID, mode="refresh")["data"]["items"]
    (second,) = report(gateway, ref, end=MID, mode="refresh")["data"]["items"]
    assert first["result"] == second["result"] == response
    assert (
        first["observation_ref"]
        and first["observation_ref"] != second["observation_ref"]
    )
    (current,) = index.list(ref["revision"], ref)["entries"]
    assert current["observation_ref"] == second["observation_ref"]
    # Pre-upgrade observations have no identity even if the payload matches.
    with closing(sqlite3.connect(index.path)) as db, db:
        payload = json.loads(db.execute("SELECT payload FROM coverage").fetchone()[0])
        del payload["observation_ref"]
        db.execute("UPDATE coverage SET payload=?", (json.dumps(payload),))
    (legacy,) = index.list(ref["revision"], ref)["entries"]
    assert legacy["observation_ref"] is None
    assert legacy["result"] == response


@pytest.mark.parametrize("delay", ["next_window", "cache_write", "index_write"])
def test_late_publication_never_replaces_newer_observation(
    source, tmp_path, monkeypatch, delay
):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event

    gateway, ref, _, _ = source
    peer = Gateway.from_file(tmp_path / "gateway.json")
    entered, resume = Event(), Event()

    def pause():
        entered.set()
        assert resume.wait(10)

    if delay == "next_window":
        read = gateway.discover_metric_sources

        def delayed_read(**kwargs):
            if kwargs["start_time"] == MID:
                pause()
            return read(**kwargs)

        monkeypatch.setattr(gateway, "discover_metric_sources", delayed_read)
    elif delay == "cache_write":
        store = gateway.cache._store

        def delayed_store(*args, **kwargs):
            pause()
            return store(*args, **kwargs)

        monkeypatch.setattr(gateway.cache, "_store", delayed_store)
    else:
        put = CoverageIndex.put

        def delayed_put(self, *args, **kwargs):
            if not entered.is_set():
                pause()
            return put(self, *args, **kwargs)

        monkeypatch.setattr(CoverageIndex, "put", delayed_put)

    with ThreadPoolExecutor(max_workers=1) as pool:
        slow = pool.submit(
            report, gateway, ref, END if delay == "next_window" else MID, "refresh"
        )
        try:
            assert entered.wait(10)
            (newer,) = report(peer, ref, MID, "refresh")["data"]["items"]
            pin = peer.list_metric_coverage_index(metric_ref=ref)["data"]["index_ref"]
        finally:
            resume.set()
        items = slow.result(timeout=10)["data"]["items"]
    late = items[0]
    (cached,) = report(peer, ref, MID)["data"]["items"]
    page = peer.list_metric_coverage_index(metric_ref=ref)["data"]
    assert cached["cache_hit"] and cached["observation_ref"] == newer["observation_ref"]
    assert (
        page["entries"][0]["observation_ref"]
        == newer["observation_ref"]
        != late["observation_ref"]
    )
    assert not late["index_written"]
    assert late["cache_written"] is (delay == "index_write")
    if delay == "next_window":
        assert items[1]["index_written"] and items[1]["cache_written"]
        assert page["entries"][1]["observation_ref"] == items[1]["observation_ref"]
    else:
        assert page["index_ref"] == pin


@pytest.mark.parametrize("mode", ["refresh", "use", "bypass"])
def test_duplicate_window_publication_flags_and_retained_identity(source, mode):
    gateway, ref, _, index = source
    data = gateway.get_metric_coverage_report(
        [{"metric_ref": ref}] * 2, START, MID, cache_mode=mode
    )["data"]
    a, b = data["items"]
    assert a["cache_written"] is (mode != "bypass") and a["index_written"]
    assert b["index_written"] is (mode != "use")
    assert b["cache_written"] is (mode == "refresh")
    assert b["cache_hit"] is (mode == "use")
    assert (a["observation_ref"] == b["observation_ref"]) is (mode == "use")
    (entry,) = index.list(ref["revision"], ref)["entries"]
    assert entry["observation_ref"] == b["observation_ref"]
    (cached,) = report(gateway, ref, MID)["data"]["items"]
    assert cached["cache_hit"] is (mode != "bypass")
    assert (cached["observation_ref"] == b["observation_ref"]) is (mode != "bypass")


@pytest.mark.parametrize("persistent", [False, True])
def test_delayed_observations_keep_original_age_and_cannot_displace_newer_cache(
    tmp_path, monkeypatch, persistent
):
    from data_gateway.cache import ResultCache

    cache = ResultCache(tmp_path / "clock.sqlite" if persistent else None)
    now = 150
    monkeypatch.setattr(cache, "effective_now", lambda: now)
    with cache.lock:
        assert cache._store("one", "latest", 300, 2, 1000, observed_at=120)
        assert cache._store("two", "unchanged", 300, 2, 1000, observed_at=140)
        assert not cache._store("one", "late", 300, 1, 1000, observed_at=110)
        assert cache._read("one", 2, 1000) == ("latest", 30, 300)
        assert cache._read("two", 2, 1000) == ("unchanged", 10, 300)
        now = 420
        assert cache._read("one", 2, 1000) is None
        assert not cache._store("one", "expired", 300, 2, 1000, observed_at=120)
        assert cache._read("two", 2, 1000) == ("unchanged", 280, 300)


@pytest.mark.parametrize(
    "fail_cache,fail_index", [(True, False), (False, True), (True, True)]
)
def test_independent_publication_failures(source, fail_cache, fail_index):
    gateway, ref, _, index = source
    original = report(gateway, ref)["data"]["items"]
    cache_path = gateway.cache.path
    failures = []
    if fail_cache:
        failures.append((cache_path, "results"))
    if fail_index:
        failures.append((index.path, "coverage"))
    for path, table in failures:
        with closing(sqlite3.connect(path)) as db:
            db.execute(f"""CREATE TRIGGER reject_write BEFORE INSERT ON {table}
                        BEGIN SELECT RAISE(ABORT, 'test failure'); END""")

    packet = report(gateway, ref, MID, "refresh")
    assert packet["status"] == "ok"
    data = packet["data"]
    fresh = data["items"][0]
    assert fresh["observation_ref"] != original[0]["observation_ref"]
    assert data["cache_storage"] == ("memory" if fail_cache else "sqlite")
    assert fresh["cache_written"]
    cached = report(gateway, ref, MID)["data"]["items"][0]
    assert cached["cache_hit"] and cached["observation_ref"] == fresh["observation_ref"]
    page = gateway.list_metric_coverage_index(metric_ref=ref)
    assert page["status"] == "ok"
    assert fresh["index_written"] is (not fail_index)
    expected = original[0] if fail_index else fresh
    assert [e["observation_ref"] for e in page["data"]["entries"]] == [
        expected["observation_ref"],
        original[1]["observation_ref"],
    ]

    for path, _ in failures:
        with closing(sqlite3.connect(path)) as db:
            db.execute("DROP TRIGGER reject_write")
    recovered = report(gateway, ref, MID, "refresh")["data"]["items"][0]
    assert recovered["index_written"] and recovered["cache_written"]
    page = gateway.list_metric_coverage_index(metric_ref=ref)["data"]
    assert page["entries"][0]["observation_ref"] == recovered["observation_ref"]


def test_reopened_gateway_reconciles_old_disk_cache_with_independent_index(
    source, tmp_path
):
    gateway, ref, _, _ = source
    original = report(gateway, ref, MID)["data"]["items"][0]
    with closing(sqlite3.connect(gateway.cache.path)) as db:
        db.execute("""CREATE TRIGGER reject_write BEFORE INSERT ON results
                    BEGIN SELECT RAISE(ABORT, 'test failure'); END""")
        fresh = report(gateway, ref, MID, "refresh")["data"]["items"][0]
        assert fresh["index_written"] and gateway.cache.storage == "memory"
        db.execute("DROP TRIGGER reject_write")

    reopened = Gateway.from_file(tmp_path / "gateway.json")
    hit = report(reopened, ref, MID)["data"]["items"][0]
    assert hit["cache_hit"] and hit["observation_ref"] == original["observation_ref"]
    page = reopened.list_metric_coverage_index(metric_ref=ref)["data"]
    assert (
        page["entries"][0]["observation_ref"]
        == fresh["observation_ref"]
        != hit["observation_ref"]
    )
    repaired = report(reopened, ref, MID, "refresh")["data"]["items"][0]
    assert repaired["cache_written"] and repaired["index_written"]
    next_reader = Gateway.from_file(tmp_path / "gateway.json")
    hit = report(next_reader, ref, MID)["data"]["items"][0]
    page = next_reader.list_metric_coverage_index(metric_ref=ref)["data"]
    assert hit["cache_hit"]
    assert (
        hit["observation_ref"]
        == page["entries"][0]["observation_ref"]
        == repaired["observation_ref"]
    )


def test_unconfigured_memory_cache_does_not_create_index(source, tmp_path):
    _, ref, _, _ = source
    config = tmp_path / "gateway.json"
    settings = json.loads(config.read_text())
    settings["limits"]["cache_path"] = None
    config.write_text(json.dumps(settings))
    gateway = Gateway.from_file(config)
    item = report(gateway, ref, MID)["data"]["items"][0]
    assert item["cache_written"] and not item["index_written"]
    page = gateway.list_metric_coverage_index(metric_ref=ref)
    assert page["status"] == "unavailable"
    assert page["gaps"][0]["reason"] == "coverage_index_not_configured"
    assert not list(tmp_path.glob("*.coverage.sqlite"))


@pytest.mark.parametrize("changed", [False, True])
def test_inaccessible_index_can_resume_only_unchanged_selection(source, changed):
    gateway, ref, _, index = source
    read = gateway.list_metric_coverage_index
    empty = read(metric_ref=ref)
    assert empty["status"] == "ok" and empty["data"]["total_entries"] == 0
    first, second = report(gateway, ref)["data"]["items"]
    page = read(metric_ref=ref, limit=1)["data"]
    args = dict(
        metric_ref=ref,
        limit=1,
        offset=page["next_offset"],
        expected_index_ref=page["index_ref"],
    )
    saved = index.path.rename(index.path.with_suffix(".saved"))
    index.path.mkdir()
    failed = read(**args)
    assert failed["status"] == "unavailable" and failed["data"] is None
    gap = failed["gaps"][0]
    assert gap["reason"] == "coverage_index_unavailable"
    assert gap["scope"]["recovery"] == "retry_same_page_after_recovery"
    assert str(index.path) not in json.dumps(failed["gaps"])
    index.path.rmdir()
    saved.rename(index.path)
    if changed:
        report(gateway, ref, MID, "refresh")
        assert read(**args)["gaps"][0]["reason"] == "coverage_index_changed"
        assert (
            read(metric_ref=ref)["data"]["entries"][0]["observation_ref"]
            != first["observation_ref"]
        )
    else:
        resumed = read(**args)["data"]
        assert resumed["index_ref"] == page["index_ref"]
        assert resumed["entries"][0]["observation_ref"] == second["observation_ref"]


@pytest.mark.parametrize(
    "payload",
    [
        "private-invalid-json",
        "{}",
        {"result": []},
        {"result": {"status": "ok", "data": {"sources": [None]}}},
        {"result": {"status": "ok", "data": []}},
        {"observation_ref": 12},
    ],
)
def test_invalid_stored_observation_does_not_escape_as_invalid_arguments(
    source, payload
):
    gateway, ref, _, index = source
    original = report(gateway, ref)["data"]["items"]
    with closing(sqlite3.connect(index.path)) as db, db:
        if isinstance(payload, dict):
            stored = json.loads(
                db.execute(
                    "SELECT payload FROM coverage WHERE start=?", (MID,)
                ).fetchone()[0]
            )
            payload = json.dumps({**stored, **payload})
        db.execute("UPDATE coverage SET payload=? WHERE start=?", (payload, MID))
    read = gateway.list_metric_coverage_index
    assert read(metric_ref=ref, limit=1)["status"] == "ok"
    failed = read(metric_ref=ref)
    assert failed["status"] == "error" and failed["data"] is None
    gap = failed["gaps"][0]
    assert gap["reason"] == "coverage_index_invalid"
    assert gap["scope"]["recovery"] == "repair_index"
    assert "private-invalid-json" not in json.dumps(failed)
    assert (
        report(gateway, ref)["data"]["items"][1]["observation_ref"]
        == original[1]["observation_ref"]
    )


def test_invalid_sqlite_index_is_not_a_transient_read_failure(source):
    gateway, ref, _, index = source
    index.path.write_bytes(b"private-corrupt-index" * 100)
    packet = gateway.list_metric_coverage_index(metric_ref=ref)
    assert packet["status"] == "error" and packet["data"] is None
    assert packet["gaps"][0]["reason"] == "coverage_index_invalid"
    assert "private-corrupt-index" not in json.dumps(packet)
    assert index.path.read_bytes() == b"private-corrupt-index" * 100


def test_stored_observation_cannot_be_substituted_between_windows(source):
    gateway, ref, _, index = source
    report(gateway, ref)
    with closing(sqlite3.connect(index.path)) as db, db:
        db.execute(
            "UPDATE coverage SET payload=(SELECT payload FROM coverage WHERE start=?) WHERE start=?",
            (START, MID),
        )
    packet = gateway.list_metric_coverage_index(metric_ref=ref)
    assert packet["status"] == "error" and packet["data"] is None
    assert packet["gaps"][0]["reason"] == "coverage_index_invalid"
