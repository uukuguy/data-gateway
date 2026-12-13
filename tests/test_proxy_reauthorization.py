"""The native route rechecks its independent grant and registry during I/O."""

import asyncio

import httpx
import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.mcp_service_proxy import MCPServiceProxy
from data_gateway.mcp_services import Registry


@pytest.mark.parametrize("stage", ["upload", "headers", "stream"])
@pytest.mark.parametrize("change", ["grant", "disabled", "replaced"])
def test_stop_native_exchange_after_change(tmp_path, monkeypatch, stage, change):
    path = tmp_path / "access.json"
    path.write_text('{"reader":{"mcp_services":["native"]}}')
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", str(path))
    registry = Registry(tmp_path / "registry")
    initial = dict(enabled=True, url="http://upstream/mcp", headers={}, revision="one")
    registry._write({"native": initial})
    calls = []
    sent = []
    closed = []

    def revoke():
        if change == "grant":
            path.write_text("{}")
        elif change == "disabled":
            registry._write({"native": dict(initial, enabled=False)})
        else:
            registry._write({"native": dict(initial, revision="two")})

    class Stream(httpx.AsyncByteStream):
        async def __aiter__(self):
            yield b"data: first\n\n"
            if stage == "stream":
                revoke()
            yield b"data: withheld\n\n"

        async def aclose(self):
            closed.append(True)

    async def upstream(request):
        calls.append(request.method)
        if stage == "headers":
            revoke()
        return httpx.Response(
            200,
            headers={
                "mcp-session-id": "internal",
                "content-type": "text/event-stream",
                "content-length": "29",
            },
            stream=Stream(),
        )

    async def exercise():
        async with httpx.AsyncClient(transport=httpx.MockTransport(upstream)) as client:
            proxy = MCPServiceProxy(
                None, registry, lambda scope, service: True, client=client
            )
            app = BearerMiddleware(proxy, "root")
            scope = dict(
                type="http",
                path="/mcp/services/native",
                method="POST",
                headers=[(b"authorization", b"Bearer reader")],
            )
            received = False

            async def receive():
                nonlocal received
                if received:
                    await asyncio.Event().wait()
                received = True
                if stage == "upload":
                    revoke()
                return {"type": "http.request", "body": b"{}", "more_body": False}

            async def send(message):
                sent.append(message)

            await asyncio.wait_for(app(scope, receive, send), 2)
            assert not proxy.sessions

    asyncio.run(exercise())
    assert calls == ([] if stage == "upload" else ["POST"])
    assert bool(closed) == (stage != "upload")
    assert b"content-length" not in dict(sent[0]["headers"])
    assert sent[0]["status"] == (
        200 if stage == "stream" else 403 if change == "grant" else 404
    )
    body = b"".join(msg.get("body", b"") for msg in sent)
    assert b"withheld" not in body
    if stage == "stream":
        assert body == b"data: first\n\n"
    else:
        assert b"first" not in body
        assert b"mcp-session-id" not in dict(sent[0]["headers"])
    assert not sent[-1].get("more_body")


def test_registry_guard_rechecks_only_changed_versions(tmp_path, monkeypatch):
    registry = Registry(tmp_path / "registry")
    service = dict(enabled=True, url="http://upstream/mcp", headers={}, revision="one")
    registry._write({"native": service})
    current = registry.revision_guard("native", "one")
    calls = []
    resolve = registry.resolve

    def counted(service_id):
        calls.append(service_id)
        return resolve(service_id)

    monkeypatch.setattr(registry, "resolve", counted)
    assert current() and current()
    assert calls == ["native"]
    registry._write({"native": service, "other": dict(service, revision="another")})
    assert current() and current()
    assert calls == ["native", "native"]
    registry._write({})
    assert not current()
