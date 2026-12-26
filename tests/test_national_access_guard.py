import pytest
from epri_national_dispatch_bus.access_guard import Gate, lane
from epri_national_dispatch_bus.source import BridgeError


def test_shared_channels():
    assert (
        lane({"service": "dcloud.bigdata.measure.ConMeasureHis"})
        == lane({"params": {"tablenameeng": "SG_DEV_X_H1_MEA_2026"}})
        == "measurement"
    )
    assert lane({"query_class": "historical_aggregate"}) == "measurement"
    assert lane({"query_class": "model_detail"}) == "model"


@pytest.mark.parametrize("interval", [1, 0.5])
def test_admission(interval):
    now = [1.0]

    def sleep(t):
        now[0] += t

    gate = Gate("test", interval, lambda: now[0], sleep)
    calls = []

    def send(r, t):
        calls.append(now[0])
        with pytest.raises(BridgeError):
            gate.run(send, r, 10)
        return t

    assert gate.run(send, {}, 10) == 10
    with pytest.raises(BridgeError):
        gate.run(send, {}, 0.2)
    assert gate.run(send, {}, 10) == 10 - interval
    assert calls == [1, 1 + interval]

    def fail(*args):
        calls.append(now[0])
        raise BridgeError("source_timeout")

    for i in range(3):
        with pytest.raises(BridgeError, match="source_timeout"):
            gate.run(fail, {}, 10)
    sleep(299)
    with pytest.raises(BridgeError, match="source_busy"):
        gate.run(fail, {}, 10)
    assert len(calls) == 5
    sleep(1)
    assert gate.run(send, {}, 10) == 10 and gate.failures == 0


def test_guard_envelope_and_policy():
    from epri_national_dispatch_bus.access_guard import policy, projection
    from epri_national_dispatch_bus.operations import SOURCE_CALLS

    gate = Gate("measurement", 1, lambda: 10)
    gate.closed_until = 310
    counter = [2, [], {}]
    token = SOURCE_CALLS.set(counter)
    try:
        with pytest.raises(BridgeError):
            gate.run(lambda *_: pytest.fail("unexpected call"), {}, 5)
        event = projection(counter)["source_access_policy"]
        assert event["reason"] == "source_circuit_open"
        assert not event["source_access_attempted"] and not event["retryable"]
        assert counter[0] == 2 and event["retry_after_seconds"] == 300
        assert policy(["fetch_national_measurements", "read_national_measurements"])[
            "protected_tools"
        ] == ["fetch_national_measurements"]
    finally:
        SOURCE_CALLS.reset(token)


def test_policy_survives_tool_projection(tmp_path, monkeypatch):
    import asyncio
    import json
    from pathlib import Path
    from data_gateway.instance_context import InstanceContext
    from data_gateway.toolset_runtime import ToolsetRuntime
    from epri_national_dispatch_bus.access_guard import GATES

    path = tmp_path / "config.json"
    contract = Path(
        "providers/epri-national-dispatch-bus/contracts/national_service_discovery.json"
    ).resolve()
    path.write_text(
        json.dumps(
            dict(
                toolset_sources=[str(contract)],
                tool_connections={
                    "epri-national-dispatch-bus": dict(
                        state_path=str(tmp_path / "bus"),
                        url="http://fixture",
                        token_file=str(path),
                    )
                },
            )
        )
    )
    runtime = ToolsetRuntime(InstanceContext.from_file(path))
    locked = Gate("model", 0.5, lambda: 1)
    locked.closed_until = 301
    monkeypatch.setitem(GATES, "model", locked)
    monkeypatch.setattr(
        "epri_national_dispatch_bus.source.HTTPBridge.call",
        lambda *_: pytest.fail("unexpected source call"),
    )
    reply = asyncio.run(
        runtime.call("search_national_directory", {"kind": "tables", "query": "test"})
    ).structuredContent
    assert reply["provenance"]["source_requests"] == 0
    assert (
        reply["provenance"]["source_access_policy"]["reason"] == "source_circuit_open"
    )


def test_gate_one_active_two_waiters_and_cleanup():
    from concurrent.futures import ThreadPoolExecutor
    from threading import Event
    import time

    gate = Gate("test", 0.01)
    entered, release = Event(), Event()
    calls = []

    def send(request, remaining):
        calls.append(request["id"])
        if request["id"] == 0:
            entered.set()
            assert release.wait(3)
            raise BridgeError("source_timeout")
        return request["id"]

    with ThreadPoolExecutor(max_workers=3) as pool:
        owner = pool.submit(gate.run, send, {"id": 0}, 5)
        try:
            assert entered.wait(1)
            waiters = [pool.submit(gate.run, send, {"id": i}, 5) for i in (1, 2)]
            deadline = time.monotonic() + 1
            while time.monotonic() < deadline:
                with gate.state:
                    if len(gate.pending) == 3:
                        break
                time.sleep(0.002)
            else:
                pytest.fail("Both waiters must be admitted")
            for i in (1, 3):
                with pytest.raises(BridgeError, match="source_busy"):
                    gate.run(send, {"id": i}, 1)
            assert calls == [0]
        finally:
            release.set()
        with pytest.raises(BridgeError, match="source_timeout"):
            owner.result()
        assert [job.result() for job in waiters] == [1, 2]
    assert sorted(calls) == [0, 1, 2]
    assert not gate.pending and not gate.lock.locked()


def test_early_wakeup_does_not_spend_another_source_call():
    gate = Gate("measurement", 1, lambda: 1, lambda _: None)
    gate.run(lambda *_: None, {"id": 1}, 10)
    with pytest.raises(BridgeError, match="source_busy"):
        gate.run(lambda *_: pytest.fail("interval bypassed"), {"id": 2}, 10)
    assert not gate.pending and not gate.lock.locked()


@pytest.mark.parametrize("timeout", [0, 0.1, float("nan"), float("inf")])
def test_impossible_deadline_never_sends(timeout):
    gate = Gate("measurement", 1)
    with pytest.raises(BridgeError, match="source_busy"):
        gate.run(lambda *_: pytest.fail("deadline bypassed"), {}, timeout)
    assert not gate.pending and not gate.lock.locked()


def test_one_failed_probe_after_cooldown_reopens_and_success_recovers():
    now = [0.0]
    gate = Gate("model", 0.5, lambda: now[0])

    def fail(*args):
        raise BridgeError("source_timeout")

    for tick in [0, 1, 2, 302]:
        now[0] = tick
        with pytest.raises(BridgeError, match="source_timeout"):
            gate.run(fail, {}, 10)
    assert gate.failures == 3 and gate.closed_until == 602
    now[0] = 601
    with pytest.raises(BridgeError, match="source_busy"):
        gate.run(fail, {}, 10)
    now[0] = 602
    assert gate.run(lambda *_: "ok", {}, 10) == "ok"
    assert not gate.failures and not gate.pending
