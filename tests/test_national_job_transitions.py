"""Force cancellation precisely between a charged reservation and dispatch."""

import pytest
from epri_national_dispatch_bus.execution import QueryEngine, Page, Point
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
