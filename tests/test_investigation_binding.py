from pathlib import Path

import pytest

from data_gateway.investigation import BindingStore, InvestigationError


def test_lost_response_cross_workspace_and_duplicate(tmp_path: Path):
    ledger = BindingStore(tmp_path / "ledger.sqlite", "fixture-instance")
    alpha = ledger.bind("capstone", "workspace-a", "investigation-a", "create-a", {"grid"})
    beta = ledger.bind("capstone", "workspace-b", "investigation-b", "create-b", {"grid"})
    assert ledger.bind("capstone", "workspace-a", "investigation-a", "create-a", {"grid"}) == alpha

    call = ("get_data", {"key": "synthetic"}, "grid", "revision-1")
    assert ledger.claim("capstone", alpha["binding_handle"], {"grid"}, "call-1", *call) is None
    duplicate = ledger.claim("capstone", alpha["binding_handle"], {"grid"}, "call-1", *call)
    assert duplicate["state"] == "unknown"
    ledger.finish(alpha["binding_handle"], "call-1", "request-1", "ok", 2.5, None)

    reopened = BindingStore(tmp_path / "ledger.sqlite", "fixture-instance")
    recovered = reopened.read("capstone", alpha["binding_handle"], {"grid"}, client_call_id="call-1")
    assert recovered["state"] == "observed"
    assert recovered["request_id"] == "request-1"
    assert reopened.claim("capstone", alpha["binding_handle"], {"grid"}, "call-1", *call) == recovered
    with pytest.raises(InvestigationError, match="receipt_not_visible"):
        reopened.read("capstone", beta["binding_handle"], {"grid"}, request_id="request-1")
    with pytest.raises(InvestigationError, match="receipt_not_visible"):
        reopened.read("capstone", alpha["binding_handle"], set(), client_call_id="call-1")
    with pytest.raises(InvestigationError, match="call_conflict"):
        reopened.claim("capstone", alpha["binding_handle"], {"grid"}, "call-1",
                       "get_data", {"key": "different"}, "grid", "revision-1")


def test_http_capstone_binding_recovers_after_response_loss(tmp_path, monkeypatch):
    import asyncio
    import json
    import sqlite3

    import httpx

    from data_gateway.server import BearerMiddleware, create_server
    from data_gateway.service import Gateway
    from data_gateway.toolset_runtime import ToolsetRuntime
    from tests.binding_fixture import write_saved_binding

    with sqlite3.connect(tmp_path / "data.sqlite") as db:
        db.executescript("CREATE TABLE sites (id INTEGER PRIMARY KEY); INSERT INTO sites VALUES (1);")
    database = {"driver": "sqlite", "source_id": "fixture", "data_path": "data.sqlite", "schemas": ["main"]}
    write_saved_binding(tmp_path, database)
    config = tmp_path / "gateway.json"
    config.write_text(json.dumps({"data_backend": "database", "database": database}))

    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    server = create_server(Gateway.from_file(config))
    original = ToolsetRuntime.call
    dispatched = []

    async def counted(self, name, arguments, **opts):
        if name == "query_source_records":
            dispatched.append(name)
        return await original(self, name, arguments, **opts)

    monkeypatch.setattr(ToolsetRuntime, "call", counted)
    app = BearerMiddleware(server.streamable_http_app(), "fixture-root-secret", grants={
        "fixture-service-secret": {"providers": ["grid-default"], "investigation_subject": "fixture-capstone"},
        "fixture-reader-secret": {"providers": ["grid-default"]},
    })

    class LossTransport(httpx.ASGITransport):
        async def handle_async_request(self, request):
            response = await super().handle_async_request(request)
            if request.headers.get("X-Synthetic-Drop") == "1":
                await response.aclose()
                raise httpx.ReadError("Synthetic response loss", request=request)
            return response

    async def exercise():
        async with server.session_manager.run():
            async with httpx.AsyncClient(transport=LossTransport(app=app), base_url="http://localhost:8000",
                    headers={"Authorization": "Bearer fixture-service-secret",
                             "Accept": "application/json, text/event-stream"}) as client:
                init = await client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "initialize",
                    "params": {"protocolVersion": "2025-06-18", "capabilities": {},
                               "clientInfo": {"name": "synthetic-capstone", "version": "1"}}})
                capabilities = init.json()["result"]["capabilities"]["experimental"]
                instance = capabilities["data-gateway/identity"]["instance_id"]
                assert capabilities["data-gateway/investigation"]["version"] == "gateway-investigation/1"
                assert capabilities["data-gateway/investigation-logs"]["version"] == "gateway-investigation-logs/1"
                assert (await client.get("/investigations/v1/log-contract")).status_code == 200
                assert (await client.get("/investigations/v1/contract")).status_code == 200
                assert (await client.get("/investigations/v1/contract",
                    headers={"Authorization": "Bearer fixture-root-secret"})).status_code == 404

                async def bind(workspace):
                    owner = {"workspace_id": workspace, "investigation_id": "synthetic-study"}
                    response = await client.post("/investigations/v1/bind",
                        json={"instance_id": instance, "idempotency_key": workspace, **owner})
                    assert response.status_code == 200, response.text
                    return {**owner, "binding_handle": response.json()["binding_handle"]}

                alpha, beta = await bind("workspace-a"), await bind("workspace-b")
                request = {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                    "name": "query_source_records", "arguments": {"table": "main.sites", "columns": ["id"]},
                    "_meta": {"gateway/diagnostics": {"client_call_id": "original-call", "task_id": "synthetic"},
                              "gateway/investigation": {"contract_version": "gateway-investigation/1", **alpha}}}}
                with pytest.raises(httpx.ReadError):
                    await client.post("/mcp", json=request, headers={"X-Synthetic-Drop": "1"})

                receipt_request = {**alpha, "client_call_id": "original-call"}
                found = await client.post("/investigations/v1/read", json=receipt_request)
                assert found.status_code == 200, found.text
                receipt = found.json()
                assert receipt["state"] == "observed" and receipt["observed_status"] == "ok"
                assert receipt["phase_read_status"] == "retained"
                assert "binding_handle" not in found.text
                assert "main.sites" not in found.text
                crossed = await client.post("/investigations/v1/read",
                    json={**beta, "request_id": receipt["request_id"]})
                other_owner = await client.post("/investigations/v1/read",
                    json={**receipt_request, "workspace_id": "workspace-b"})
                unprivileged = await client.post("/investigations/v1/read", json=receipt_request,
                    headers={"Authorization": "Bearer fixture-reader-secret"})
                assert crossed.status_code == other_owner.status_code == unprivileged.status_code == 404
                assert crossed.json() == other_owner.json() == unprivileged.json()
                assert capabilities["data-gateway/investigation-evidence"]["version"] == "gateway-investigation-evidence/1"
                assert (await client.get("/investigations/v1/evidence-contract")).status_code == 200
                monkeypatch.delenv("DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT", raising=False)
                assert (await client.post("/investigations/v1/evidence", json=receipt_request)).status_code == 403
                monkeypatch.setenv("DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT", "allow_sanitized")
                evidence = await client.post("/investigations/v1/evidence", json=receipt_request)
                assert evidence.status_code == 200 and evidence.json()["evidence_status"] == "retained"
                assert "request_id" not in evidence.json() and evidence.json()["first_confirmed_anomaly"] is None
                assert (await client.post("/investigations/v1/evidence",
                    json={**beta, "request_id": receipt["request_id"]})).status_code == 404
                first_log = await client.post("/investigations/v1/logs", json={**receipt_request, "limit": 1})
                assert first_log.status_code == 200 and len(first_log.json()["records"]) == 1
                second_log = await client.post("/investigations/v1/logs",
                    json={**receipt_request, "cursor": first_log.json()["next_cursor"]})
                assert second_log.status_code == 200 and len(second_log.json()["records"]) >= 1
                denied_log = await client.post("/investigations/v1/logs",
                    json={**beta, "request_id": receipt["request_id"]})
                assert denied_log.status_code == 404 and denied_log.json() == crossed.json()
                assert "main.sites" not in first_log.text + second_log.text
                resent = await client.post("/mcp", json={**request, "id": 3})
                duplicate = resent.json()["result"]["structuredContent"]
                assert duplicate["error"]["code"] == "call_already_registered"
                assert duplicate["receipt"]["request_id"] == receipt["request_id"]
                assert dispatched == ["query_source_records"]

    asyncio.run(exercise())


def test_expired_closed_and_cursor_scope(tmp_path, monkeypatch):
    from data_gateway import investigation

    now = 1000.0
    monkeypatch.setattr(investigation, "time", lambda: now)
    store = BindingStore(tmp_path / "ledger.sqlite", "fixture-instance")
    first = store.bind("capstone", "one", "study", "key-a", {"grid"})["binding_handle"]
    second = store.bind("capstone", "two", "study", "key-b", {"grid"})["binding_handle"]
    for handle in (first, second):
        for call in ("a", "b"):
            store.claim("capstone", handle, {"grid"}, call, "read", {}, "grid", "rev")
    cursor = store.list_receipts("capstone", first, {"grid"}, ("one", "study"), 1, None)["next_cursor"]
    assert store.list_receipts("capstone", first, {"grid"}, ("one", "study"), 1, cursor)["receipts"][0]["client_call_id"] == "b"
    with pytest.raises(InvestigationError, match="receipt_not_visible"):
        store.list_receipts("capstone", second, {"grid"}, ("two", "study"), 1, cursor)
    store.close("capstone", first, {"grid"}, ("one", "study"))
    assert store.read("capstone", first, {"grid"}, client_call_id="a")["state"] == "unknown"
    with pytest.raises(InvestigationError, match="binding_closed"):
        store.claim("capstone", first, {"grid"}, "c", "read", {}, "grid", "rev")
    now += investigation.BINDING_SECONDS + 1
    with pytest.raises(InvestigationError, match="binding_expired"):
        store.read("capstone", first, {"grid"}, client_call_id="a")


def test_removing_only_file_grant_does_not_open_http_access(tmp_path, monkeypatch):
    from starlette.applications import Starlette
    from starlette.responses import JSONResponse
    from starlette.routing import Route
    from starlette.testclient import TestClient

    from data_gateway.server import BearerMiddleware

    path = tmp_path / "grants.json"
    path.write_text('{"synthetic-bearer":{"providers":["grid"],"investigation_subject":"capstone"}}')
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", str(path))
    async def endpoint(request):
        return JSONResponse({"allowed": True})

    app = BearerMiddleware(Starlette(routes=[Route("/mcp", endpoint)]), None)
    with TestClient(app) as client:
        headers = {"Authorization": "Bearer synthetic-bearer"}
        assert client.get("/mcp", headers=headers).status_code == 200
        path.write_text("{}")
        assert client.get("/mcp", headers=headers).status_code == 401
        assert client.get("/mcp").status_code == 401


def test_published_contract_and_synthetic_exchange_agree(monkeypatch):
    import json

    from jsonschema import Draft202012Validator
    from data_gateway.investigation import contract

    monkeypatch.delenv("DATA_GATEWAY_INVESTIGATION_EXPORT", raising=False)
    root = Path(__file__).resolve().parents[1] / "docs/integration/gateway-investigation-v1"
    declared = json.loads((root / "contract.json").read_text())
    assert declared == contract()
    fixture = json.loads((root / "synthetic-exchange.json").read_text())
    cases = {
        "BindRequest": fixture["bind"], "BindingResponse": fixture["binding"],
        "CallMetadata": fixture["call"]["_meta"]["gateway/investigation"],
        "ReadRequest": fixture["read_after_response_loss"],
    }
    for model, sample in cases.items():
        Draft202012Validator(declared["schemas"][model]).validate(sample)
    for key in ("observed", "unknown", "not_visible", "expired"):
        shape = "Receipt" if key in {"observed", "unknown"} else "ErrorResponse"
        Draft202012Validator(declared["schemas"][shape]).validate(fixture[key])
