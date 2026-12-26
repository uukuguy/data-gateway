"""Force cancellation precisely between a charged reservation and dispatch."""

import sqlite3
import pytest
from epri_national_dispatch_bus.execution import QueryEngine, Page, Point, next_reservation
from epri_national_dispatch_bus.planning import plan_query


def create(tmp_path):
    engine = QueryEngine(tmp_path)
    plan = plan_query(
        source_fingerprint="offline",
        start="2026-01-01T00:00:00+08:00",
        end="2026-01-01T01:00:00+08:00",
        max_window_seconds=7200,
        timezone="Asia/Shanghai",
        query={"metric": "fixture"},
    )
    return engine, engine.create(plan, max_source_calls=3)


def unexpected(*args):
    pytest.fail("cancelled job dispatched a source request")


def test_reservation_never_wraps_or_reinterprets_corrupt_counters():
    ceiling = 2**63 - 1
    assert next_reservation(ceiling - 1, ceiling) == ceiling
    assert next_reservation(ceiling, ceiling) is None
    assert next_reservation(ceiling, 0) is None
    for invalid in (False, True, -1, 1.0, "1", None):
        with pytest.raises(ValueError, match="counters"):
            next_reservation(invalid, 2)
        with pytest.raises(ValueError, match="counters"):
            next_reservation(0, invalid)


def test_cancel_after_reserve(tmp_path, monkeypatch):
    engine, job = create(tmp_path)
    dispatch = engine._dispatch

    def cancel_first(db, job_id, attempt):
        assert not db.in_transaction
        engine.cancel(job_id)
        return dispatch(db, job_id, attempt)

    monkeypatch.setattr(engine, "_dispatch", cancel_first)
    state = engine.advance(job, unexpected, source_fingerprint="offline")
    assert state["state"] == "cancelled"
    assert state["source_calls"] == 1
    assert state["recent_attempts"][0]["state"] == "not_dispatched"
    state = QueryEngine(tmp_path).advance(
        job, unexpected, source_fingerprint="offline", retry_failed=True
    )
    assert state["state"] == "cancelled" and state["source_calls"] == 1


def test_interrupted_before_reservation(tmp_path):
    engine, job = create(tmp_path)
    with engine._db() as db:
        db.execute("UPDATE jobs SET state='running' WHERE id=?", (job,))
    state = QueryEngine(tmp_path).summary(job)
    assert state["state"] == "paused" and state["source_calls"] == 0


def test_failed_reservation_cannot_leave_a_running_owner_or_debit(tmp_path):
    engine, job = create(tmp_path)
    with engine._db() as db:
        db.execute("""CREATE TRIGGER abort_reservation BEFORE INSERT ON attempts
                      WHEN NEW.state='reserved'
                      BEGIN SELECT raise(ABORT,'test failure at reservation'); END""")
    with pytest.raises(sqlite3.IntegrityError, match="test failure at reservation"):
        engine.advance(job, unexpected, source_fingerprint="offline")
    current = engine.summary(job)
    assert current["state"] == "queued" and current["source_calls"] == 0
    assert not current["recent_attempts"]


def test_failed_final_transition_rolls_back_page_without_duplicate_dispatch(tmp_path):
    engine, job = create(tmp_path)
    with engine._db() as db:
        db.execute("""CREATE TRIGGER abort_final BEFORE UPDATE OF state ON jobs
                      WHEN NEW.state='succeeded'
                      BEGIN SELECT raise(ABORT,'test failure at publication'); END""")
    calls = []

    def read(shard, cursor, timeout):
        calls.append(cursor)
        return Page([Point("fixture", shard.start, "1", "MW", "valid")])

    result = engine.advance(job, read, source_fingerprint="offline", max_calls=1)
    assert result["state"] == "failed" and result["source_calls"] == 1
    assert result["failure"]["stage"] == "page_commit"
    assert result["point_count"] == result["completed_shards"] == 0
    assert result["aggregates"] == [] and result["recent_attempts"][0]["state"] == "failed"
    reopened = QueryEngine(tmp_path)
    with reopened._db() as db:
        db.execute("DROP TRIGGER abort_final")
    for flag in (False, "true", 1):
        blocked = reopened.advance(job, unexpected, source_fingerprint="offline", retry_failed=flag)
        assert blocked["state"] == "failed" and blocked["source_calls"] == 1
    done = reopened.advance(job, read, source_fingerprint="offline", retry_failed=True, max_calls=1)
    assert done["state"] == "succeeded" and done["source_calls"] == 2
    assert done["completed_shards"] == done["point_count"] == 1 and calls == [None, None]


def test_unknown_state_cannot_be_reinterpreted_as_explicit_retry(tmp_path):
    engine, job = create(tmp_path)
    with engine._db() as db:
        db.execute("UPDATE jobs SET state='future_state' WHERE id=?", (job,))
    observed = engine.advance(job, unexpected, source_fingerprint="offline", retry_failed=True)
    assert observed["state"] == "future_state" and observed["source_calls"] == 0


def test_cancel_with_committed_page(tmp_path):
    engine, job = create(tmp_path)

    def fetch(shard, cursor, timeout):
        if cursor is None:
            return Page(
                [Point("a", shard.start, "1", "MW", "valid")], next_cursor="page2"
            )
        assert cursor == "page2"
        engine.cancel(job)
        return Page([Point("b", shard.start, "2", "MW", "valid")])

    state = engine.advance(job, fetch, source_fingerprint="offline")
    assert state["state"] == "cancelled"
    assert state["point_count"] == 1 and state["source_calls"] == 2
    assert QueryEngine(tmp_path).summary(job)["aggregates"] == state["aggregates"]
