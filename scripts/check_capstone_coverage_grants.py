"""Exercise provider grant changes against a disposable daily coverage database."""

import argparse
import asyncio
import json
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.progressive_discovery import EXTENSION
from data_gateway.server import create_server
from scripts.check_capstone_months import serve
from scripts.check_capstone_native_grants import write_grants
from scripts.check_capstone_observations import (
    START,
    END,
    INDEX,
    REPORT,
    discover_metric,
    fixture,
    matches,
)

PROVIDER = "grid-default"


def tool_key(catalog, name):
    (key,) = (k for k, tool in catalog["tools"].items() if tool["name"] == name)
    return key


def binding(catalog, name):
    view = catalog["progressive"]
    tool = catalog["tools"][tool_key(catalog, name)]["progressive"]
    return {
        EXTENSION: dict(
            version="1",
            access_view_id=view["access_view_id"],
            expected_publication_revision=view["publication_revision"],
            expected_tool_contract_revision=tool["tool_contract_revision"],
        )
    }


async def invoke(client, catalog, name, /, **args):
    reply = await client.call(tool_key(catalog, name), args, catalog)
    assert not reply.get("isError") and reply["structuredContent"]["status"] == "ok"
    return reply["structuredContent"]["data"]


def check_denial(result, protected, *, bound):
    assert result.isError
    if bound:
        assert result.structuredContent["executed"] is False
        assert result.structuredContent["error"]["code"] == "authorization_view_changed"
    else:
        assert not result.structuredContent
        assert any(
            "not authorized" in getattr(item, "text", "").lower()
            for item in result.content
        )
    body = result.model_dump_json()
    assert all(value and value not in body for value in protected)


async def exercise(root, adapter, server, patch):
    a, b = token_hex(24), token_hex(24)

    def grant(allowed):
        write_grants(
            root,
            {
                a: dict(providers=[PROVIDER], investigation_subject="observer-a"),
                b: dict(
                    providers=[PROVIDER if allowed else "unrelated"],
                    investigation_subject="observer-b",
                ),
            },
        )

    grant(True)
    runtime = server.toolset_runtime
    dispatched = []
    original = runtime.call

    async def counted(name, *args, **kwargs):
        if name in (REPORT, INDEX):
            dispatched.append(name)
        return await original(name, *args, **kwargs)

    patch.setattr(runtime, "call", counted)
    app = BearerMiddleware(server.streamable_http_app(), token_hex(24))
    async with serve(root, app, adapter) as make:
        owner, reader = make("owner.json", a), make("reader.json", b)
        first, previous = await owner.prepare(), await reader.prepare()
        ref = await discover_metric(
            lambda tool, **args: invoke(owner, first, tool, **args)
        )
        request = dict(queries=[dict(metric_ref=ref)], start_time=START, end_time=END)
        source = await invoke(owner, first, REPORT, **request, cache_mode="refresh")
        cached = await invoke(reader, previous, REPORT, **request, cache_mode="use")
        assert len(source["items"]) == 2
        assert all(
            y["cache_hit"] and matches(x, y)
            for x, y in zip(source["items"], cached["items"], strict=True)
        )
        page = await invoke(reader, previous, INDEX, metric_ref=ref, limit=1)
        assert matches(source["items"][0], page["entries"][0])
        continuation = dict(
            metric_ref=ref,
            limit=1,
            offset=page["next_offset"],
            expected_index_ref=page["index_ref"],
        )
        assert continuation["offset"] == 1 and dispatched == [REPORT, REPORT, INDEX]
        protected = [
            page["index_ref"],
            *(item["observation_ref"] for item in source["items"]),
        ]
        probes = [
            (REPORT, dict(request, cache_mode=mode))
            for mode in ("use", "refresh", "bypass")
        ]
        probes.extend([(INDEX, continuation), (INDEX, {})])
        async with reader.connect() as opened:
            grant(False)
            limited = await reader.prepare()
            assert not {REPORT, INDEX} & {v["name"] for v in limited["tools"].values()}
            for name, args in probes:
                with pytest.raises(
                    adapter.GatewayError, match="^gateway_publication_changed$"
                ):
                    await invoke(reader, previous, name, **args)
                bound = await opened.session.call_tool(
                    name, arguments=args, meta=binding(previous, name)
                )
                plain = await opened.session.call_tool(name, arguments=args)
                check_denial(bound, protected, bound=True)
                check_denial(plain, protected, bound=False)
            assert dispatched == [REPORT, REPORT, INDEX]
            tail = await invoke(owner, first, INDEX, **continuation)
            assert matches(source["items"][1], tail["entries"][0])
            grant(True)
            restored = await reader.prepare()
            resumed = await invoke(reader, restored, INDEX, **continuation)
            assert resumed == tail
            hit = await invoke(reader, restored, REPORT, **request, cache_mode="use")
            assert all(
                y["cache_hit"] and matches(x, y)
                for x, y in zip(source["items"], hit["items"], strict=True)
            )
            assert dispatched == [REPORT, REPORT, INDEX, INDEX, INDEX, REPORT]

            # A grant restored to the same provider does not pin old observations.
            grant(False)
            changed = await invoke(
                owner, first, REPORT, **request, cache_mode="refresh"
            )
            assert all(
                not matches(old, new)
                for old, new in zip(source["items"], changed["items"], strict=True)
            )
            denied = await opened.session.call_tool(INDEX, arguments=continuation)
            check_denial(
                denied,
                [*protected, *(item["observation_ref"] for item in changed["items"])],
                bound=False,
            )
            assert dispatched[6:] == [REPORT]
            grant(True)
            current = await reader.prepare()
            stale = await reader.call(tool_key(current, INDEX), continuation, current)
            packet = stale["structuredContent"]
            assert packet["status"] == "error" and packet["data"] is None
            assert packet["gaps"][0]["reason"] == "coverage_index_changed"
            latest = await invoke(reader, current, INDEX, metric_ref=ref)
            assert latest["index_ref"] != page["index_ref"]
            assert all(
                matches(x, y)
                for x, y in zip(changed["items"], latest["entries"], strict=True)
            )
            assert dispatched[6:] == [REPORT, INDEX, INDEX]
    return dict(
        scope="isolated_synthetic_http",
        model_called=False,
        principals=2,
        authorized_shared_observations=2,
        restricted_catalog_hidden=True,
        stale_adapter_rejections=len(probes),
        stale_binding_rejections=len(probes),
        unbound_rejections=len(probes) + 1,
        restored_stale_page_rejected=True,
        denied_dispatches=0,
        other_principal_continuation_verified=True,
        restored_cache_and_page_verified=True,
    )


async def run(capstone_root):
    source = (capstone_root / "packages/capstone-agent/src").resolve()
    with TemporaryDirectory() as folder, pytest.MonkeyPatch.context() as patch:
        patch.syspath_prepend(str(source))
        from capstone_agent import data_gateway_mcp

        assert Path(data_gateway_mcp.__file__).resolve().is_relative_to(source)
        root = Path(folder)
        patch.setenv("DATA_GATEWAY_ACCESS_FILE", str(root / "access.json"))
        patch.setenv("DATA_GATEWAY_STATE_DIR", str(root / "state"))
        return await exercise(
            root, data_gateway_mcp, create_server(fixture(root)), patch
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
