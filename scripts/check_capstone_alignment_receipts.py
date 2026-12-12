"""Recover two registered alignment calls without treating receipts as samples."""

import argparse
import asyncio
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
from secrets import token_hex
import sqlite3
from tempfile import TemporaryDirectory

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from scripts.capstone_alignment_evidence import check_bins
from scripts.capstone_alignment_gaps import seed_gaps, verify_gaps
from scripts.capstone_bucket_evidence import MINUTE, check_series_revision
from scripts.capstone_plant_daily import ZONE, reason
from scripts.capstone_plant_lookback import compare_stretch
from scripts.capstone_year_boundary import check_raw_points
from scripts.check_capstone_coverage_grants import PROVIDER, invoke, tool_key
from scripts.check_capstone_months import serve
from scripts.check_capstone_native_grants import write_grants
from scripts.check_capstone_observations import discover_metric, fixture
from scripts.check_capstone_segment_receipts import OWNER, SESSION, discard_response

TOOL = "align_object_metrics"
RAW = "query_object_series"
START = datetime(2025, 2, 1, tzinfo=ZONE)
SOURCES = ("a", "b")


def arguments(ref, index, sources=SOURCES):
    return dict(
        queries=[dict(metric_ref=ref, source_id=k) for k in sources],
        start_time=(START + index * 4 * MINUTE).isoformat(),
        end_time=(START + (index + 1) * 4 * MINUTE).isoformat(),
        bin_seconds=60,
    )


def validate_plan(ref, plan):
    """Bind both windows to the requested order, identities and one revision."""
    if [args for args, _ in plan] != [arguments(ref, i) for i in range(2)]:
        raise ValueError("Alignment plan changed")
    ids = [request for _, request in plan]
    if not all(ids) or len(set(ids)) != 2:
        raise ValueError("Missing or repeated execution")


def seed(db):
    with db:
        db.execute("DELETE FROM H_2025")
        for source, values in zip(
            SOURCES,
            ([0, 0, 1, None, 0, 1, 1, 2], [1, 1, 0, 2, 1, 0, 0, 2]),
            strict=True,
        ):
            db.executemany(
                "INSERT INTO H_2025 VALUES('01','P',?,?,?)",
                [
                    (source, str(START.replace(tzinfo=None) + i * MINUTE), v)
                    for i, v in enumerate(values)
                ],
            )


def swap_right(db, path):
    before = path.stat()
    with db:
        changed = db.execute(
            "UPDATE H_2025 SET V=1-V WHERE CREATE_TIME>=? AND V IN (0,1)",
            (str(START.replace(tzinfo=None) + 4 * MINUTE),),
        )
        assert changed.rowcount == 6
    assert path.stat().st_mtime_ns == before.st_mtime_ns
    assert path.with_suffix(".sqlite-wal").stat().st_size > 0


def validate_segments(ref, segments):
    """Check all returned identities before starting any raw recheck."""
    plan = []
    for args, packet in segments:
        if packet.get("status") not in ("ok", "partial") or not packet.get("data"):
            raise ValueError("Alignment body required")
        plan.append((args, packet["provenance"]["request_id"]))
    validate_plan(ref, plan)
    for args, packet in segments:
        check_series_revision(TOOL, args, packet)
        data = packet["data"]
        assert data["bin_seconds"] == args["bin_seconds"]
        for item in data["series"]:
            assert item["bins"][0]["start_time"] == args["start_time"]
            assert item["bins"][-1]["end_time"] == args["end_time"]


def whole_arguments(ref):
    return dict(arguments(ref, 0), end_time=arguments(ref, 1)["end_time"])


async def alignment_rules(client, catalog, key):
    tool = catalog["tools"][key]
    sections = (await client.exact_contracts([key], catalog))[key]["usage"]
    assert not any(
        path.startswith(("usage", "capability_summary"))
        for path in sections["truncated_fields"]
    )
    rules = sections["usage"]["split_alignment"]
    assert rules["rule"] in tool["description"]
    assert "source_read_error" in rules["empty_common"]
    semantics = tool["progressive"]["capability"]["semantics"]
    assert rules["rule"] in semantics["composition_constraints"]
    return rules


def check_example(example, segments, whole):
    """Compare the compact contract example with the same prefix of the real calls."""
    first, second = [packet["data"]["common_coverage"] for _, packet in segments]
    assert example["previous_total_bins"] == first["total_bins"]
    assert example["previous_complete_bin_indices"] == first["complete_bin_indices"]
    size = example["next_total_bins"]
    assert 0 < size <= second["total_bins"]
    assert example["next_complete_bin_indices"] == [
        i for i in second["complete_bin_indices"] if i < size
    ]
    full = whole["data"]["common_coverage"]
    assert example["merged_complete_bin_indices"] == [
        i for i in full["complete_bin_indices"] if i < first["total_bins"] + size
    ]


def verify_whole(ref, segments, packet):
    """Bin indices start at zero in each response, including the second segment."""
    validate_segments(ref, segments)
    check_series_revision(TOOL, whole_arguments(ref), packet)
    assert packet["status"] == "partial"
    data = packet["data"]
    assert data["bin_seconds"] == 60
    offset = 0
    complete = []
    for _, part in segments:
        coverage = part["data"]["common_coverage"]
        assert coverage["total_bins"] == 4
        complete.extend(offset + i for i in coverage["complete_bin_indices"])
        offset += coverage["total_bins"]
    assert data["common_coverage"]["total_bins"] == offset
    assert data["common_coverage"]["complete_bin_indices"] == complete
    for index, item in enumerate(data["series"]):
        assert item["bins"] == [
            row for _, part in segments for row in part["data"]["series"][index]["bins"]
        ]


async def verify_pair(client, catalog, db, ref, segments):
    validate_segments(ref, segments)
    streams = [[], []]
    common = 0
    for args, packet in segments:
        start = datetime.fromisoformat(args["start_time"])
        samples = []
        for dest, query in zip(streams, args["queries"], strict=True):
            source = query["source_id"]
            raw_args = dict(
                **query, start_time=args["start_time"], end_time=args["end_time"]
            )
            raw = (await client.call(tool_key(catalog, RAW), raw_args, catalog))[
                "structuredContent"
            ]
            check_series_revision(RAW, raw_args, raw)
            rows = db.execute(
                "SELECT CREATE_TIME,V FROM H_2025 WHERE ID='01' AND MEAS_TYPE='P' AND DATASOURCE_ID=? AND CREATE_TIME>=? AND CREATE_TIME<? ORDER BY CREATE_TIME",
                (
                    source,
                    str(start.replace(tzinfo=None)),
                    str(start.replace(tzinfo=None) + 4 * MINUTE),
                ),
            ).fetchall()
            assert [datetime.fromisoformat(t) for t, _ in rows] == [
                start.replace(tzinfo=None) + i * MINUTE for i in range(4)
            ]
            values = [v for _, v in rows]
            assert raw["status"] == ("partial" if reason(values) else "ok")
            assert raw["provenance"]["source_id"] == source
            check_raw_points(raw["data"], start, source, values, "MW")
            samples.append(values)
            dest.extend(values)
        reasons = [reason(v) for v in samples]
        assert packet["status"] == ("partial" if any(reasons) else "ok")
        common += check_bins(
            packet["data"], args["queries"], samples, reasons, size=4, start=start
        )
    report = compare_stretch(*streams)
    assert report["coverage"]["valid_valid"] == common == 7
    return report["comparisons"]


async def exercise(root, adapter, gateway, db, patch):
    from capstone_agent.gateway_diagnostics import (
        attempt_diagnostics,
        response_diagnostics,
    )
    from capstone_agent.gateway_investigation import SessionCallJournal

    server = create_server(gateway)
    token = token_hex(24)
    write_grants(
        root, {token: dict(providers=[PROVIDER], investigation_subject="reader")}
    )
    runtime = server.toolset_runtime
    original = runtime.call
    dispatched = []

    async def record(name, *args, **kwargs):
        if name in (TOOL, RAW):
            dispatched.append(name)
        return await original(name, *args, **kwargs)

    patch.setattr(runtime, "call", record)
    app = BearerMiddleware(server.streamable_http_app(), token_hex(24))
    async with serve(root, app, adapter) as make:
        client = make("reader.json", token)
        catalog = await client.prepare()
        ref = await discover_metric(
            lambda tool, **kw: invoke(client, catalog, tool, **kw)
        )
        key = tool_key(catalog, TOOL)
        rules = await alignment_rules(client, catalog, key)
        owner = dict(
            **OWNER,
            instance_id=catalog["instance"]["instance_id"],
            idempotency_key="bind",
        )
        path = root / "journal.sqlite"
        journal = SessionCallJournal(path)
        requests = set()

        def reserve(operation, args):
            label, created = journal.reserve(
                **SESSION,
                operation=operation,
                binding=scope,
                tool=key,
                arguments=args,
                client_call_id=token_hex(12),
            )
            assert created
            return label

        async def send(args, label):
            return await access.call_registered(
                client,
                key,
                args,
                catalog,
                scope=scope,
                diagnostics=dict(
                    attempt_diagnostics(SESSION["attempt_id"]), client_call_id=label
                ),
            )

        async def read(label, request, status):
            receipt = await access.invoke("read", dict(**scope, client_call_id=label))
            assert receipt == await access.invoke(
                "read", dict(**scope, request_id=request)
            )
            assert (
                receipt["client_call_id"] == label and receipt["request_id"] == request
            )
            assert receipt["tool"] == TOOL and receipt["state"] == "observed"
            assert receipt["instance_id"] == owner["instance_id"]
            assert (
                receipt["tool_contract_revision"]
                == catalog["tools"][key]["progressive"]["tool_contract_revision"]
            )
            assert (
                receipt["observed_status"] == status and not receipt["automatic_retry"]
            )
            assert (
                not {"data", "result", "arguments", "series", "bins"} & receipt.keys()
            )
            return receipt

        async def submit(operation, args):
            label = reserve(operation, args)
            response = (await send(args, label))["business_response"]
            packet = response["structuredContent"]
            request = response_diagnostics(response)["request_id"]
            assert request not in requests
            requests.add(request)
            await read(label, request, packet["status"])
            return args, packet

        lost = []
        async with client.investigation_access() as access:
            binding = await access.invoke("bind", owner)
            scope = dict(**OWNER, binding_handle=binding["binding_handle"])
            for index in range(2):
                args = arguments(ref, index)
                label = reserve(f"lost-{index}", args)
                response = await discard_response(
                    client, access, send, args, label, read_unavailable=bool(index)
                )
                request = response_diagnostics(response)["request_id"]
                status = response["structuredContent"]["status"]
                assert status == ("ok" if index else "partial")
                assert request not in requests
                requests.add(request)
                lost.append((label, request, status))
                del response

        client = make("reopened.json", token)
        catalog = await client.prepare()
        assert key == tool_key(catalog, TOOL)
        assert rules == await alignment_rules(client, catalog, key)
        journal = SessionCallJournal(path)
        async with client.investigation_access() as access:
            assert (await access.invoke("bind", owner))["binding_handle"] == scope[
                "binding_handle"
            ]
            for index, (label, request, status) in enumerate(lost):
                args = arguments(ref, index)
                lookup = dict(**SESSION, operation=f"lost-{index}", tool=key)
                assert journal.lookup(**lookup, arguments=args) == (scope, label)
                recovered = await read(label, request, status)
                with pytest.raises(ValueError, match="Alignment body required"):
                    validate_segments(ref, [(args, recovered)])
                duplicate = await send(args, label)
                assert (
                    set(duplicate) == {"receipt"}
                    and duplicate["receipt"]["request_id"] == request
                )
                reversed_args = arguments(ref, index, SOURCES[::-1])
                with pytest.raises(
                    adapter.GatewayError, match="^investigation_request_invalid$"
                ):
                    journal.lookup(**lookup, arguments=reversed_args)
                conflict = await send(reversed_args, label)
                assert (
                    conflict["business_response"]["structuredContent"]["error"]["code"]
                    == "call_conflict"
                )
            assert dispatched == [TOOL] * 2

            old = [await submit(f"retry-{i}", arguments(ref, i)) for i in range(2)]
            before = await verify_pair(client, catalog, db, ref, old)
            _, whole = await submit("whole-original", whole_arguments(ref))
            verify_whole(ref, old, whole)
            check_example(rules["example"], old, whole)
            assert (before["anchor_zero_only"], before["peer_zero_only"]) == (3, 3)
            reverse = await submit("reverse", arguments(ref, 1, SOURCES[::-1]))
            assert reverse[1]["status"] == "ok"
            check_series_revision(TOOL, *reverse)
            assert (
                reverse[1]["data"]["common_coverage"]
                == old[1][1]["data"]["common_coverage"]
            )
            with pytest.raises(ValueError, match="Alignment plan changed"):
                await verify_pair(client, catalog, db, ref, [old[0], reverse])

            # An ordered request envelope cannot legitimize a reversed reply.
            with pytest.raises(AssertionError):
                validate_segments(ref, [old[0], (old[1][0], reverse[1])])

            swap_right(db, root / "source.sqlite")
            for i in range(2):
                _, failed = await submit(f"stale-{i}", arguments(ref, i))
                assert failed["status"] == "error" and not failed.get("data")
                assert failed["gaps"][0]["reason"] == "metric_revision_changed"
            fresh = await discover_metric(
                lambda tool, **kw: invoke(client, catalog, tool, **kw)
            )
            assert (
                fresh["revision"] != ref["revision"]
                and dict(fresh, revision=ref["revision"]) == ref
            )
            new = [await submit(f"new-{i}", arguments(fresh, i)) for i in range(2)]
            with pytest.raises(ValueError, match="Alignment plan changed"):
                await verify_pair(client, catalog, db, fresh, [old[0], new[1]])
            with pytest.raises(AssertionError):
                validate_segments(fresh, [(new[0][0], old[0][1]), new[1]])
            after = await verify_pair(client, catalog, db, fresh, new)
            _, current = await submit("whole-current", whole_arguments(fresh))
            verify_whole(fresh, new, current)
            check_example(rules["example"], new, current)
            assert (
                whole["data"]["common_coverage"] == current["data"]["common_coverage"]
            )
            assert (after["anchor_zero_only"], after["peer_zero_only"]) == (4, 2)
            for saved in lost:
                await read(*saved)
            assert (
                len(requests) == dispatched.count(TOOL) == 11
                and dispatched.count(RAW) == 8
            )
            report = dict(
                scope="synthetic_minute_alignment",
                model_called=False,
                client_response_losses=2,
                receipts_reopened=2,
                body_recovered=False,
                duplicate_dispatches=0,
                source_order_conflicts=2,
                reversed_segment_rejected_by_driver=True,
                mislabeled_bodies_rejected=2,
                mixed_revision_rejected_by_driver=True,
                stale_revision_rejections=2,
                alignment_dispatches=len(requests),
                whole_windows_verified=2,
                split_rules_verified_after_reconnect=True,
                contract_example_verified_on_both_revisions=True,
                raw_rechecks=dispatched.count(RAW),
                common_minutes_per_revision=7,
                before=before,
                after=after,
            )

            async def lose(args):
                label = reserve("lost-middle", args)
                lost_reply = await discard_response(
                    client, access, send, args, label, read_unavailable=True
                )
                request = response_diagnostics(lost_reply)["request_id"]
                assert request not in requests
                requests.add(request)
                receipt = await read(label, request, "partial")
                duplicate = await send(args, label)
                assert set(duplicate) == {"receipt"}
                assert duplicate["receipt"]["request_id"] == request
                return receipt

            async def raw(args):
                reply = await client.call(tool_key(catalog, RAW), args, catalog)
                return reply["structuredContent"]

            seed_gaps(db)
            gap_ref = await discover_metric(
                lambda tool, **kw: invoke(client, catalog, tool, **kw)
            )
            assert gap_ref["revision"] != fresh["revision"]
            cases = await verify_gaps(db, gap_ref, submit, raw, lose)
            calls = dispatched.count(TOOL) - report["alignment_dispatches"]
            raw_calls = dispatched.count(RAW) - report["raw_rechecks"]
            assert calls == 4 * len(cases) + 2 and raw_calls == 2 * len(cases)
            assert len(requests) == dispatched.count(TOOL)
            report["three_segments"] = dict(
                cases=cases,
                bin_counts=[3, 5, 4],
                alignment_dispatches=calls,
                raw_rechecks=raw_calls,
                middle_receipt_recovered=True,
                source_error_rejected=True,
                verified_zeros_after_recheck=5,
                explicit_rechecks_verified=True,
            )
            return report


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
        gateway = fixture(root, sample_seconds=60)
        with closing(sqlite3.connect(root / "source.sqlite")) as db:
            seed(db)
            assert db.execute("PRAGMA journal_mode=WAL").fetchone()[0] == "wal"
            db.execute("PRAGMA wal_autocheckpoint=0")
            return await exercise(root, data_gateway_mcp, gateway, db, patch)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
