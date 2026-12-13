"""A live authorization check must never cache grants under a different file version."""

import asyncio
import os

import httpx
import pytest
from starlette.responses import JSONResponse

from data_gateway import http_middleware
from data_gateway.provider_access import current_grant, grant_still_valid

FIRST = '{"reader":{"providers":["first"]}}'
OTHER = '{"reader":{"providers":["other"]}}'


@pytest.fixture
def access(tmp_path, monkeypatch):
    path = tmp_path / "access.json"
    path.write_text(FIRST)
    monkeypatch.setenv("DATA_GATEWAY_ACCESS_FILE", str(path))
    return path


async def endpoint(scope, receive, send):
    await JSONResponse(sorted(current_grant.get().providers))(scope, receive, send)


def request(app):
    async def run():
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://localhost"
        ) as client:
            return await client.get("/mcp", headers={"Authorization": "Bearer reader"})

    return asyncio.run(run())


def replace(path, text):
    new = path.with_suffix(".new")
    new.write_text(text)
    new.replace(path)


@pytest.mark.parametrize("startup", [True, False])
def test_replacement_while_loading_cannot_authorize_old_scope(
    access, monkeypatch, startup
):
    if not startup:
        app = http_middleware.BearerMiddleware(endpoint, "root")
        replace(access, FIRST)
    load = http_middleware.load_grants
    calls = []

    def concurrent_change(path):
        data = load(path)
        calls.append(1)
        if len(calls) == 1:
            replace(access, OTHER)
        return data

    monkeypatch.setattr(http_middleware, "load_grants", concurrent_change)
    if startup:
        app = http_middleware.BearerMiddleware(endpoint, "root")
    assert request(app).json() == ["other"]
    assert request(app).json() == ["other"]
    assert len(calls) == 2


def test_same_size_rewrite_with_restored_mtime_revokes_inflight_grant(access):
    async def change_scope(scope, receive, send):
        before = access.stat()
        access.write_text(OTHER)
        os.utime(access, ns=(before.st_atime_ns, before.st_mtime_ns))
        assert not grant_still_valid()
        await JSONResponse({})(scope, receive, send)

    app = http_middleware.BearerMiddleware(change_scope, "root")
    assert request(app).status_code == 200
    app.app = endpoint
    assert request(app).json() == ["other"]


def test_continuous_replacement_is_bounded_and_recoverable(access, monkeypatch):
    app = http_middleware.BearerMiddleware(endpoint, "root")
    replace(access, FIRST)
    load = http_middleware.load_grants
    calls = []

    def rotate(path):
        data = load(path)
        calls.append(1)
        replace(access, OTHER)
        return data

    monkeypatch.setattr(http_middleware, "load_grants", rotate)
    response = request(app)
    assert response.status_code == 503
    assert response.json() == {"error": "access_configuration_unavailable"}
    assert len(calls) == 2
    monkeypatch.setattr(http_middleware, "load_grants", load)
    assert request(app).json() == ["other"]


@pytest.mark.parametrize(
    "invalid",
    [
        '{"reader":{"providers":["first"]},"reader":{"providers":["other"]}}',
        '{"reader":{"providers":["first"],"providers":["other"]}}',
    ],
)
def test_ambiguous_configuration_cannot_replace_current_grants(access, invalid):
    app = http_middleware.BearerMiddleware(endpoint, "root")
    replace(access, invalid)
    assert request(app).status_code == 503
    replace(access, OTHER)
    assert request(app).json() == ["other"]
