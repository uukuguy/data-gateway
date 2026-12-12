"""Exercise provider grant changes against a disposable daily coverage database."""

import argparse
import asyncio
from collections import deque
import json
from pathlib import Path
from secrets import token_hex
from tempfile import TemporaryDirectory

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.progressive_discovery import EXTENSION
from data_gateway.server import create_server
from scripts.check_capstone_months import serve
from scripts.check_capstone_native_grants import ReadGate, first_query, write_grants
from scripts.check_capstone_observations import (
    START,
    MID,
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


def verify_inflight(events):
    """Check recorded dispatch boundaries, including denials while the report is open."""
    selected = [e for e in events if e.get("tool") in (REPORT, INDEX)]
    calls = deque(selected)
    seen = set()

    def start(tool, stage=None, parent=None):
        event = calls.popleft() if calls else None
        assert event and event["event"] == "started" and event["tool"] == tool
        assert event.get("stage") == stage and event["span_id"] not in seen
        seen.add(event["span_id"])
        if parent:
            assert event["request_id"] == parent["request_id"]
            assert event["parent_span_id"] == parent["span_id"]
        return event

    def finish(opened, reason=None):
        event = calls.popleft() if calls else None
        assert event and event["event"] == "finished"
        for key in ("tool", "request_id", "stage", "span_id", "parent_span_id"):
            assert opened.get(key) == event.get(key)
        if reason:
            assert (
                event["status"] in ("error", "failed")
                and event.get("error_code") == reason
            )
        else:
            assert event["status"] == "ok" and not event.get("error_code")

    def cached_read(tool):
        request = start(tool)
        execute = start(tool, "tool.execute", request)
        if tool == REPORT:
            for _ in range(2):
                finish(start(tool, "cache.decode", execute))
        finish(execute)
        finish(request)

    def window_reads(parent):
        count = 0
        while calls and calls[0].get("stage") == "database.read":
            finish(start(REPORT, "database.read", parent))
            count += 1
        assert count > 0
        return count

    report = start(REPORT)
    execute = start(REPORT, "tool.execute", report)
    before = window_reads(execute)
    finish(start(REPORT), "authorization_view_changed")
    finish(start(INDEX), "tool_not_authorized")
    cached_read(REPORT)
    cached_read(INDEX)
    after = window_reads(execute)
    for _ in range(2):
        finish(start(REPORT, "cache.encode", execute))
    finish(execute)
    finish(report)
    finish(start(REPORT), "tool_not_authorized")
    cached_read(REPORT)
    cached_read(INDEX)
    cached_read(INDEX)
    assert not calls
    assert len({e["request_id"] for e in selected}) == 9
    return dict(
        requests=9,
        matched_events=len(selected),
        denied_during_scan=2,
        denied_after_completion=1,
        reads_before_change=before,
        reads_after_change=after,
        prior_evidence_visible_until_completion=True,
        published_windows=2,
        restored_index_verified=True,
    )


async def inflight_report(
    gateway, path, grant, reader, owner, request, prior, catalog, owner_catalog
):
    gate = ReadGate()
    discover = gateway.discover_metric_sources
    scans = []

    def paused(**kwargs):
        if kwargs["start_time"] == MID:
            assert scans == [START]
            gate.wait_in_worker()
        result = discover(**kwargs)
        scans.append(kwargs["start_time"])
        return result

    async def verify_published(items):
        hit = await invoke(owner, owner_catalog, REPORT, **request, cache_mode="use")
        page = await invoke(
            owner, owner_catalog, INDEX, metric_ref=request["queries"][0]["metric_ref"]
        )
        for receipt, cached, indexed in zip(
            items, hit["items"], page["entries"], strict=True
        ):
            assert (
                cached["cache_hit"]
                and matches(receipt, cached)
                and matches(receipt, indexed)
            )

    offset = path.stat().st_size
    protected = [item["observation_ref"] for item in prior]
    async with reader.connect() as opened:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(gateway, "discover_metric_sources", paused)
            async with first_query(
                invoke(reader, catalog, REPORT, **request, cache_mode="refresh"), gate
            ) as pending:
                grant(False)
                bound = await opened.session.call_tool(
                    REPORT,
                    arguments=dict(request, cache_mode="use"),
                    meta=binding(catalog, REPORT),
                )
                check_denial(bound, protected, bound=True)
                plain = await opened.session.call_tool(INDEX, arguments={})
                check_denial(plain, protected, bound=False)
                await verify_published(prior)
                assert not pending.done() and scans == [START]
            fresh = pending.result()["items"]
            assert scans == [START, MID]
        for old, new in zip(prior, fresh, strict=True):
            assert (
                new["cache_written"] and new["index_written"] and not new["cache_hit"]
            )
            assert (
                new["observation_ref"]
                and old["observation_ref"] != new["observation_ref"]
            )
        denied = await opened.session.call_tool(
            REPORT, arguments=dict(request, cache_mode="use")
        )
        check_denial(
            denied,
            [*protected, *(item["observation_ref"] for item in fresh)],
            bound=False,
        )
        await verify_published(fresh)
        grant(True)
        restored = await invoke(
            reader,
            await reader.prepare(),
            INDEX,
            metric_ref=request["queries"][0]["metric_ref"],
        )
        assert all(
            matches(x, y) for x, y in zip(fresh, restored["entries"], strict=True)
        )
    events = [json.loads(line) for line in path.read_bytes()[offset:].splitlines()]
    return verify_inflight(events)


async def exercise(root, adapter, gateway, patch):
    server = create_server(gateway)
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
        diagnostics = await inflight_report(
            gateway,
            root / "calls.jsonl",
            grant,
            reader,
            owner,
            request,
            changed["items"],
            current,
            first,
        )
        assert dispatched[9:] == [REPORT, REPORT, INDEX, REPORT, INDEX, INDEX]
    diagnostic_text = (root / "calls.jsonl").read_text()
    assert a not in diagnostic_text and b not in diagnostic_text
    assert all(value not in diagnostic_text for value in protected)
    return dict(
        inflight=diagnostics,
        scope="isolated_synthetic_http",
        model_called=False,
        principals=2,
        authorized_shared_observations=2,
        restricted_catalog_hidden=True,
        stale_adapter_rejections=len(probes),
        stale_binding_rejections=len(probes) + 1,
        unbound_rejections=len(probes) + 3,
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
        patch.setenv("DATA_GATEWAY_DIAGNOSTICS_PATH", str(root / "calls.jsonl"))
        return await exercise(root, data_gateway_mcp, fixture(root), patch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
