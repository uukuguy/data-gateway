"""Check receipt comparison and the two-client sequence without an external checkout."""

import asyncio
from copy import deepcopy

import pytest

from data_gateway.server import create_server
from scripts.check_capstone_observations import exercise, fixture, matches


@pytest.mark.parametrize(
    "field",
    ["metric_ref", "start_time", "end_time", "observation_ref", "assessment", "result"],
)
def test_cannot_reconcile_an_altered_receipt(field):
    original = dict(
        metric_ref={"revision": "r"},
        start_time="a",
        end_time="b",
        observation_ref="one",
        assessment=dict(sample_status="complete"),
        result=dict(status="ok"),
    )
    current = dict(deepcopy(original), observed_at_epoch=10)
    assert matches(original, current)
    current[field] = "changed"
    assert not matches(original, current)
    del current[field]
    assert not matches(original, current)


@pytest.mark.parametrize("identity", [None, "", True, 1])
def test_unknown_identities_cannot_match(identity):
    item = dict(observation_ref=identity)
    assert not matches(item, item)


def test_two_reader_sequence_against_isolated_mcp(tmp_path, monkeypatch):
    monkeypatch.delenv("DATA_GATEWAY_ACCESS_FILE", raising=False)
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "state"))
    gateway = fixture(tmp_path)
    server = create_server(gateway)

    class Adapter:
        async def prepare(self):
            return {"progressive": {}}

        async def call(self, name, args, catalog):
            reply = await server.call_tool(name.removeprefix("data_gateway_"), args)
            return dict(
                isError=reply.isError, structuredContent=reply.structuredContent
            )

    report = asyncio.run(exercise(Adapter(), Adapter(), gateway))
    assert report["calls"] == 39 and report["distinct_observations"] == 12
    assert report["empty_index_distinguished"] and report["corrupt_evidence_rejected"]
    assert report["same_page_resumed"] and report["changed_page_restarted"]
    assert report["index_failure_reconciled"]
    assert report["index_available_after_cache_fallback"]
    assert (
        report["delayed_overwrite_prevented"]
        and report["unaffected_second_window_written"]
    )
    assert report["first_page_replacement_detected"]
    assert report["stale_continuation_rejected"]
    assert report["original_receipts_preserved"]
