import json
from datetime import datetime, timezone
from pathlib import Path
import pytest
from data_gateway.monitor_store import MonitorStore, bucket

NOW = 1797000000


def event(req, span=None, **kw):
    return dict(
        at=datetime.fromtimestamp(NOW, timezone.utc).isoformat(),
        request_id=req,
        span_id=span or req,
        stage="source.read" if span else None,
        event="finished",
        tool="fetch",
        status="ok",
        elapsed_ms=12,
        **kw,
    )


@pytest.mark.parametrize(
    "file",
    [
        "summer-incident-20261110/original-call-counts",
        "summer-second-run-20261110/call-counts",
    ],
)
def test_archived_counts_reconstructed(tmp_path, file):
    golden = json.loads(
        (Path(__file__).parents[1] / "docs/validation" / (file + ".json")).read_text()
    )
    run = golden["attempt_id"]
    n = golden["gateway_tool_calls"]
    m = golden.get("source_read_calls", golden.get("source_calls"))
    errors = golden.get("source_business_501", 0)
    rows = [event(str(i), run_id=run) for i in range(n)]
    rows += [
        event(
            str(i % n),
            str(i),
            run_id=run,
            source_outcome="response_received",
            source_business_result=(
                "declared_error" if i < errors else "declared_success"
            ),
            sql="secret",
        )
        for i in range(m)
    ]
    path = tmp_path / "calls.jsonl"
    path.write_text(
        "".join(json.dumps(row) + "\n" for row in rows * 2 + [event("other")])
    )
    store = MonitorStore(tmp_path / "index.sqlite", path)
    store.ingest(NOW)
    result = store.report(NOW - 60, NOW + 1, "5s", {"run_id": run}, 0, 10)
    assert [
        result["counts"][k] for k in ("tools", "sources", "responses", "source_errors")
    ] == [n, m, m, errors]
    assert len(result["rows"]) == 10
    assert b"secret" not in store.path.read_bytes()
    assert store.ingest(NOW)["lines"] == 0


def test_rotate_partial_truncate_history(tmp_path):
    path = tmp_path / "calls.jsonl"
    store = MonitorStore(tmp_path / "index.sqlite", path)
    assert store.ingest(NOW)["state"] == "missing"
    path.write_text(json.dumps(event("a")) + "\n{")
    store.ingest(NOW)
    path.rename(tmp_path / "calls.jsonl.1")
    path.write_text(json.dumps(event("b")) + "\n")
    store.ingest(NOW)
    path.write_text(json.dumps(event("c")) + "\n")
    assert store.ingest(NOW)["truncated"]
    store.sample(NOW, dict(process="x", cpu_seconds=1, rss_bytes=10, active=2, jobs=[]))
    store.sample(
        NOW + 1, dict(process="x", cpu_seconds=1.25, rss_bytes=20, active=1, jobs=[])
    )
    store.sample(NOW + 2, None)
    report = store.report(NOW, NOW + 3, "1s", {}, 0, 20)
    assert report["counts"]["tools"] == 3
    assert [x["cpu"] for x in report["points"]] == [None, 25, None]
    store.ingest(NOW + 8 * 86400)
    report = store.report(NOW - 60, NOW + 60, "1m", {}, 0, 20)
    assert report["counts"]["tools"] == 3 and not report["rows"]
    assert max(x["rss_peak"] or 0 for x in report["points"]) == 20
    store.ingest(NOW + 370 * 86400)
    assert store.report(NOW - 60, NOW + 60, "1m", {}, 0, 20)["counts"]["tools"] == 0


def test_natural_month():
    t = int(datetime.fromisoformat("2026-11-30T16:00:00+00:00").timestamp())
    assert bucket(t, "1mo") == t and bucket(t - 1, "1mo") != t


def test_runtime_admin(tmp_path, monkeypatch):
    from data_gateway.server import create_server, BearerMiddleware
    from data_gateway.instance_context import InstanceContext
    from starlette.testclient import TestClient
    from types import SimpleNamespace

    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path))
    cfg = tmp_path / "gateway.json"
    cfg.write_text('{"toolset_sources":[]}')
    gateway = InstanceContext.from_file(cfg)
    server = create_server(gateway)
    gateway._resources["test"] = SimpleNamespace(
        monitor_state=lambda: [
            dict(
                job_id="a", state="running", page_size=5, source_calls=60, sql="SECRET"
            )
        ]
    )
    with TestClient(
        BearerMiddleware(server.streamable_http_app(), "reader", "manager"),
        base_url="http://127.0.0.1:8000",
    ) as client:
        assert (
            client.get(
                "/admin/runtime", headers={"Authorization": "Bearer reader"}
            ).status_code
            == 401
        )
        with server.diagnostics.call("sample"):
            before = server.diagnostics.path.read_bytes()
            for _ in range(2):
                r = client.get(
                    "/admin/runtime", headers={"Authorization": "Bearer manager"}
                )
                assert r.status_code == 200 and "SECRET" not in r.text
                assert (
                    r.json()["active"] == 1
                    and r.json()["rss_bytes"] > 0
                    and r.json()["jobs"][0]["cost_warning"]
                )
            assert before == server.diagnostics.path.read_bytes()
        assert server.diagnostics.active == 0


def test_workbench_monitor(tmp_path, monkeypatch):
    from data_gateway.task_ui import create_task_app
    from starlette.testclient import TestClient
    import time
    from threading import Event

    ready = Event()

    def delayed_store(*args):
        if not ready.wait(timeout=5):
            raise TimeoutError("monitor startup barrier")
        return MonitorStore(*args)

    monkeypatch.setattr("data_gateway.monitor_routes.MonitorStore", delayed_store)
    monkeypatch.setenv("DATA_GATEWAY_WORKBENCH_TOKEN", "protected")
    monkeypatch.delenv("DATA_GATEWAY_MANAGEMENT_TOKEN", raising=False)
    log = tmp_path / "calls.jsonl"
    log.write_text(
        json.dumps(
            event("single", run_id="run")
            | {"at": datetime.now(timezone.utc).isoformat()}
        )
        + "\n"
    )
    monkeypatch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(log))
    app = create_task_app(None, None, tmp_path / "runs", tmp_path / "presets")
    with TestClient(app) as client:
        assert client.get("/api/monitor").status_code == 401
        client.headers["Authorization"] = "Bearer protected"
        for bad in (
            "path=x",
            "limit=501",
            "grain=3",
            "run_id=x&run_id=y",
            "offset=-1",
            "start=0",
            "end=foo",
        ):
            assert client.get("/api/monitor?" + bad).status_code == 400
        assert "运行监视" in client.get("/monitor").text
        path = "/api/monitor?run_id=run"
        starting = client.get(path)
        assert starting.status_code == 503
        assert starting.json() == {"error": "监视索引尚未就绪"}
        ready.set()
        for _ in range(40):
            response = client.get(path)
            if response.status_code == 503:
                assert response.json() == starting.json()
            else:
                assert response.status_code == 200, response.text
                packet = response.json()
                if packet["updated"] is not None and packet["counts"]["tools"]:
                    break
            time.sleep(0.05)
        else:
            pytest.fail("monitor did not finish its initial collection")
        assert packet["counts"]["tools"] == 1 and packet["runtime"] is None
        assert packet["connection"] == "not_configured"
        assert "protected" not in str(packet)


def test_started_finished_filter_and_late_source(tmp_path):
    path = tmp_path / "calls.jsonl"
    root = event("request", run_id="run") | {"span_id": "root"}
    rows = [
        root | {"event": "started"},
        root
        | {
            "stage": "tool.execute",
            "provider_id": "grid",
            "cache_hit": True,
            "job_id": "job",
            "status": "error",
        },
        root | {"status": "error"},
        root | {"event": "started"},
        event(
            "request",
            "span",
            provider_id="grid",
            run_id="run",
            source_outcome="response_received",
            source_business_result="declared_error",
        ),
    ]
    path.write_text(
        "!\n" + "x" * 70000 + "\n" + "".join(json.dumps(row) + "\n" for row in rows)
    )
    store = MonitorStore(tmp_path / "index.sqlite", path)
    assert store.ingest(NOW)["malformed"] == 2
    r = store.report(NOW, NOW + 1, "1s", {"provider": "grid", "run_id": "run"}, 0, 25)
    assert r["counts"]["request_errors"] == r["counts"]["source_errors"] == 1
    assert r["rows"][1]["cache_hit"] == 1 and r["rows"][1]["span_id"] == "root"
    assert r["rows"][1]["failure_stage"] == "tool.execute"
    assert r["rows"][0]["failure_stage"] == "source.read"


def test_unreachable_and_restart(tmp_path, monkeypatch):
    import asyncio
    import httpx
    from data_gateway.monitor_routes import Monitor

    monkeypatch.setenv("DATA_GATEWAY_MANAGEMENT_TOKEN", "private")
    seen = []

    async def fail(self, url, **kwargs):
        seen.append(url)
        raise httpx.ConnectError("unreachable")

    monkeypatch.setattr(httpx.AsyncClient, "get", fail)

    async def check():
        monitor = Monitor(tmp_path, None, "http://localhost:8000/mcp")
        task = asyncio.create_task(monitor.collect())
        try:
            async with asyncio.timeout(2):
                while monitor.latest["updated"] is None:
                    await asyncio.sleep(0.01)
            assert (
                monitor.latest["connection"] == "unreachable"
                and monitor.latest["runtime"] is None
            )
            assert seen == ["http://localhost:8000/admin/runtime"]
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    asyncio.run(check())


def test_on_site_check_requires_both_runs_and_finished_calls(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "scripts"))
    from verify_monitor_runs import AS_OF, EXPECTED, verify

    path = tmp_path / "calls.jsonl"
    assert not verify(path)["verified"]
    at = datetime.fromtimestamp(AS_OF - 86400, timezone.utc).isoformat()
    lines = []
    for run, (tools, sources, _) in EXPECTED.items():
        for i in range(tools):
            lines.append(event(f"{run}-{i}", run_id=run) | {"at": at})
        for i in range(sources):
            lines.append(
                event(
                    f"{run}-{i%tools}",
                    str(i),
                    run_id=run,
                    source_outcome="response_received",
                    sql="secret",
                )
                | {"at": at}
            )
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    packet = verify(path)
    assert packet["verified"] and "secret" not in json.dumps(packet)
    lines[0]["event"] = "started"
    path.write_text("".join(json.dumps(line) + "\n" for line in lines))
    assert not verify(path)["verified"]


def test_national_snapshot_covers_measurements_and_deliveries_without_recovery(
    tmp_path, monkeypatch
):
    monkeypatch.syspath_prepend(
        str(Path(__file__).parents[1] / "providers/epri-national-dispatch-bus/src")
    )
    from epri_national_dispatch_bus.operations import NationalBus
    from data_gateway.runtime_monitor import snapshot
    from types import SimpleNamespace

    bus = NationalBus(
        dict(state_path=str(tmp_path), source_fingerprint="source-a"),
        call=lambda *_: pytest.fail("unexpected source read"),
    )
    assert bus.monitor_state() == []
    assert bus._measurement_service is None and bus._delivery_service is None
    service = bus.measurements()
    service.metric_definitions[("PwrgridConMeasure", "metric")] = {
        "name": "private",
        "description": "secret",
    }
    job = service.prepare(
        "PwrgridConMeasure",
        ["obj"],
        "metric",
        "source",
        "2026-01-01T00:00:00+08:00",
        "2026-01-01T12:00:00+08:00",
        max_source_calls=8,
    )["job_id"]
    delivery = bus.deliveries()
    ref = delivery.prepare([job], max_source_calls=7)["job_ref"]
    monkeypatch.setattr(
        delivery.jobs,
        "get_job",
        lambda *a: pytest.fail("monitor must never trigger recovery"),
    )
    monkeypatch.setattr(
        service,
        "status",
        lambda *a: pytest.fail("monitor must not fetch full source status"),
    )
    service.workers[job] = SimpleNamespace(is_alive=lambda: True)
    state = snapshot(
        SimpleNamespace(diagnostics=SimpleNamespace(active=0, write_failures=0)),
        SimpleNamespace(_resources={"national": bus}),
        "test",
    )
    jobs = {item["job_id"]: item for item in state["jobs"]}
    assert jobs[job]["total_shards"] == 2 and jobs[job]["completed_shards"] == 0
    assert jobs[job]["max_source_calls"] == 8 and jobs[job]["background_running"]
    assert jobs[ref]["type"] == "delivery" and jobs[ref]["max_source_calls"] == 7
    assert jobs[ref]["reserved_calls"] == 0 and jobs[ref]["source_calls"] is None
    assert state["running_jobs"] == 1 and "secret" not in json.dumps(state)
    other = NationalBus(
        dict(state_path=str(tmp_path), source_fingerprint="source-b"),
        call=lambda *_: pytest.fail("unexpected source read"),
    )
    other.deliveries()
    assert not other.monitor_state()


def test_runtime_counts_workers_before_clipping_and_distinguishes_queued():
    from data_gateway.runtime_monitor import snapshot
    from types import SimpleNamespace

    jobs = [dict(job_id=str(i), state="queued") for i in range(60)] + [
        dict(job_id="live", state="running")
    ]
    gateway = SimpleNamespace(
        _resources={"source": SimpleNamespace(monitor_state=lambda: jobs)}
    )
    result = snapshot(
        SimpleNamespace(diagnostics=SimpleNamespace(active=0, write_failures=0)),
        gateway,
        "local",
    )
    assert result["running_jobs"] == 1
    assert result["jobs"][0]["job_id"] == "live" and len(result["jobs"]) == 50
    assert result["jobs_truncated"]
