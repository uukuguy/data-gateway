"""Audit two local native MCP providers through Capstone. Emit counts, never rows."""

import argparse
import asyncio
from contextlib import contextmanager, nullcontext
import json
import re
from pathlib import Path
from uuid import uuid4

from scripts.capstone_sqlite_evidence import watch_copy

CATALOG = "epri-catalog"
QUERY = "epri-query"
COUNTS = {CATALOG: 11, QUERY: 5}
TABLE = "SG_DATACENTER.SG_CON_PWRGRID_B"


def check_origin(packet, source, instance, *, environment):
    p = packet["provenance"]
    if (p.get("source_instance"), p.get("service_instance")) != (source, instance):
        raise ValueError("native MCP identity changed")
    if p.get("data_environment") != environment:
        raise ValueError("native MCP environment changed or missing")
    if p["driver"] != "sqlite" or p["transaction_snapshot_verified"] is not False:
        raise ValueError("unexpected source evidence")


class NativeCallAudit:
    """Correlate overlapping calls with the independently registered native targets."""

    def __init__(self, dispatch, bindings):
        from capstone_agent.gateway_diagnostics import attempt_diagnostics

        self.context = attempt_diagnostics(uuid4().hex)
        self.dispatch = dispatch
        self.bindings = dict(bindings)
        self.calls = []
        self.completed_before = {}

    async def call(self, key, arguments, catalog):
        tool = catalog["tools"][key]
        published = tool["name"]
        provider = tool["progressive"]["provider_id"]
        native = self.bindings.get((provider, published))
        if not native:
            raise ValueError("Unreviewed native binding")
        call_id = uuid4().hex
        self.completed_before[call_id] = len(self.calls)
        reply = await self.dispatch(
            key,
            arguments,
            catalog,
            diagnostics=dict(self.context, client_call_id=call_id),
        )
        packet = reply["structuredContent"]
        if reply.get("isError") or packet.get("status") not in ("ok", "error"):
            raise ValueError("Missing native business outcome")
        reason = (packet.get("error") or {}).get("reason")
        if bool(reason) != (packet["status"] == "error"):
            raise ValueError("Contradictory native business outcome")
        self.calls.append((call_id, provider, published, native, reason))
        return reply

    def verify_file(self, path):
        from scripts.agent_execution_audit import run_events

        return verify_routes(
            run_events(path, self.context["run_id"]),
            self.context,
            self.calls,
            completed_before=self.completed_before,
        )


def verify_routes(rows, context, calls, *, completed_before=None):
    """Check each request in log order, preserving known client dependencies."""
    batches = {}
    positions = {}
    count = 0
    for row in rows:
        if row.get("run_id") != context["run_id"] or row.get("stage") not in (
            None,
            "tool.execute",
            "upstream.mcp",
        ):
            continue
        client = row.get("client_call_id")
        if not isinstance(client, str) or not client:
            raise ValueError("missing client call identity")
        batches.setdefault(client, []).append(row)
        positions.setdefault(client, []).append(count)
        count += 1
    clients = {call[0] for call in calls}
    if not all(clients) or len(clients) != len(calls):
        raise ValueError("missing or repeated client call identity")
    if (
        not calls
        or batches.keys() != clients
        or any(len(batch) != 6 for batch in batches.values())
    ):
        raise ValueError("incomplete or extra dispatch")
    if completed_before is not None and completed_before.keys() != clients:
        raise ValueError("unfinished client dispatch")
    spans = set()
    requests = set()
    # Receipts arrive in completion order. A call starting after n completed
    # replies must follow every one of those n terminal events in the log.
    last_finish = [-1]
    for i, (client_id, provider, published, native, reason) in enumerate(calls):
        prior = i if completed_before is None else completed_before[client_id]
        indices = positions[client_id]
        if (
            type(prior) is not int
            or not 0 <= prior <= i
            or indices[0] <= last_finish[prior]
        ):
            raise ValueError("gateway events violate client call order")
        last_finish.append(max(last_finish[-1], indices[-1]))
        batch = batches[client_id]
        ids = [r.get("span_id") for r in batch[:3]]
        request = batch[0].get("request_id")
        if (
            not request
            or request in requests
            or not all(ids)
            or len(set(ids) - spans) != 3
        ):
            raise ValueError("missing or repeated diagnostic identity")
        requests.add(request)
        spans.update(ids)
        for j, row in enumerate(batch):
            level = min(j, 5 - j)
            expected = dict(
                context,
                client_call_id=client_id,
                tool=published,
                request_id=request,
                chain_scope="task_correlated",
                span_id=ids[level],
                stage=(None, "tool.execute", "upstream.mcp")[level],
                event="started" if j < 3 else "finished",
            )
            if level:
                expected["parent_span_id"] = ids[level - 1]
            if j == 3:
                expected.update(native_tool=native, status="ok")
            if j == 4:
                expected["provider_id"] = provider
            if j >= 4:
                expected.update(status="error" if reason else "ok", error_code=reason)
            for field, value in expected.items():
                if row.get(field) != value:
                    raise ValueError(
                        f"call {i + 1}, event {j + 1}: gateway mismatch in {field}"
                    )
    return dict(
        matched_calls=len(calls),
        matched_events=count,
        business_rejections=sum(bool(call[-1]) for call in calls),
    )


def local_services(state, copy, source, load):
    registry = load(state / "mcp-services/mcp_services.json")
    instances = {}
    for name, port in (("catalog", 18021), ("query", 18023)):
        key = "epri-" + name
        entry = registry[key]
        assert entry["enabled"] and entry["url"] == f"http://127.0.0.1:{port}/mcp"
        config = load(state.parent / "independent-mcp" / name / "config.json")
        assert config["driver"] == "sqlite" and config["source_id"] == source
        for part in ("data", "metadata"):
            assert Path(config[part + "_path"]).resolve() == copy / (part + ".sqlite")
        instances[key] = config["instance_id"]
    assert all(instances.values()) and len(set(instances.values())) == 2
    return instances


async def business_check(call, source, grid, name):
    found = await call(CATALOG, "find_business_objects", object_type="grid", name=name)
    assert found["next_offset"] is None and found["auto_selected"] is False
    (candidate,) = found["objects"]
    ref = candidate["object_ref"]
    assert ref == dict(source_instance=source, object_type="grid", object_id=grid)
    await call(
        CATALOG,
        "get_business_object",
        object_ref=dict(ref, source_instance="foreign-fixture"),
        reject="invalid_request",
    )
    detail = await call(CATALOG, "get_business_object", object_ref=ref)
    obj = detail["object"]
    assert obj["object_ref"] == ref and obj["name"] == candidate["name"] == name
    table = obj["source_evidence"]["table"]
    assert table == TABLE and obj["source_evidence"]["key"] == {"ID": grid}
    for provider in COUNTS:
        schema = await call(provider, "describe_data_table", table=table)
        assert schema["table_ref"] == table
        assert {"ID", "NAME", "PARENT_ID"} <= {c["name"] for c in schema["columns"]}
        if provider == CATALOG:
            assert schema["physical_schema_verified"] is True
    request = dict(
        table=table,
        columns=["t.ID", "t.NAME"],
        filters=[dict(field="t.ID", op="eq", value=ref["object_id"])],
        limit=1,
    )
    plan = await call(QUERY, "prepare_data_query", request=request)
    assert plan["query_executed"] is False and plan["execution_allowed"] is True
    assert plan["query_ref"] and plan["scan_risk"] != "high"
    await call(
        QUERY,
        "execute_data_query",
        request=dict(request, limit=2),
        expected_query_ref=plan["query_ref"],
        reject="invalid_request",
    )
    result = await call(
        QUERY,
        "execute_data_query",
        request=request,
        expected_query_ref=plan["query_ref"],
    )
    assert result["query_executed"] is True and result["query_ref"] == plan["query_ref"]
    assert result["whole_result_returned"] is True and result["truncated"] is False
    assert result["returned_rows"] == 1 and result["rows"] == [
        {"t.ID": grid, "t.NAME": name}
    ]


@contextmanager
def plant_index_guard(directory):
    """Only one local plant acceptance run may refresh these shared observations."""
    import fcntl

    with (directory / ".capstone-plant-index.lock").open("a") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise RuntimeError(
                "Plant coverage audit already running. Retry after it finishes."
            ) from None
        yield


async def evaluate(
    *,
    regions=False,
    equipment=False,
    generator_metrics=False,
    plants=False,
    windings=False,
):
    from scripts.check_capstone_regions import COPY, STATE, binding

    original = binding()
    guard = plant_index_guard(STATE.parent) if plants else nullcontext()
    with guard, watch_copy(original[1], COPY) as evidence:
        return await _evaluate(
            original, evidence, regions, equipment, generator_metrics, plants, windings
        )


async def _evaluate(
    original, evidence, regions, equipment, generator_metrics, plants, windings
):
    from capstone_agent.gateway_diagnostics import attempt_diagnostics
    from scripts.check_capstone_regions import (
        ROOT,
        STATE,
        COPY,
        POLICY,
        DataGatewayMcp,
        load,
        binding,
        readonly,
    )
    from scripts.agent_execution_audit import run_events

    path = ROOT / "runtime/connections/local-integration.json"
    assert load(path)["url"] == "http://127.0.0.1:18001/mcp"
    source = original[1]
    instances = local_services(STATE, COPY, source, load)
    name = "北京电网"
    with readonly("metadata.sqlite") as meta, readonly("data.sqlite") as db:
        ((table,),) = meta.execute(
            "SELECT physical_name FROM _dg_tables WHERE source_schema='SG_DATACENTER' AND source_table='SG_CON_PWRGRID_B' AND storage='data'"
        ).fetchall()
        assert re.fullmatch("t_[0-9a-f]+", table)
        if not regions:
            ((grid,),) = db.execute(
                f"SELECT ID FROM {table} WHERE NAME=?", (name,)
            ).fetchall()
    client = DataGatewayMcp(path, POLICY)
    catalog = await client.prepare()
    assert catalog["instance"]["instance_id"] == "3db5bb96-2c27-4d97-8584-346bc4a18656"
    context = attempt_diagnostics(uuid4().hex)
    calls = []

    async def call(provider, native, reject=None, **args):
        evidence.check()
        if native != "describe_service":
            from scripts.check_capstone_catalog import fingerprint

            args["expected_data_environment"] = "historical_copy"
            args["expected_source_sha256"] = fingerprint(source)
            args["expected_service_sha256"] = fingerprint(instances[provider])
        tool = provider + "__" + native
        (key,) = [k for k, v in catalog["tools"].items() if v["name"] == tool]
        call_id = uuid4().hex
        reply = await client.call(
            key, args, catalog, diagnostics=dict(context, client_call_id=call_id)
        )
        assert not reply.get("isError"), (tool, "MCP call failed", len(calls) + 1)
        packet = reply["structuredContent"]
        evidence.check()
        check_origin(packet, source, instances[provider], environment="historical_copy")
        if reject:
            # Verify the guard without exporting upstream error messages.
            if (provider, native) == (QUERY, "execute_data_query"):
                scope = packet["error"]["scope"]
                assert scope["path"] == "/expected_query_ref"
                assert scope["next_action"] == "prepare_again"
            else:
                expected_message = {
                    (
                        CATALOG,
                        "get_business_object",
                    ): "Object reference belongs to another source instance",
                    (
                        CATALOG,
                        "get_region_members",
                    ): "Scope reference differs; restart paging against the current definition and source",
                }[provider, native]
                assert packet["error"]["message"] == expected_message
            assert packet["status"] == "error" and not packet["data"]
            assert packet["error"]["reason"] == reject
            if reject == "invalid_request":
                assert packet["error"]["scope"]["executed"] is False
        else:
            assert packet["status"] == "ok" and packet["error"] is None
            if native not in {
                "describe_service",
                "discover_region_scopes",
                "resolve_region_scope",
            }:
                evidence.observe(packet["data"])
        calls.append((call_id, provider, tool, native, reject))
        return packet["data"]

    entries = {catalog["tools"][key]["name"] for key in catalog["entry_tools"]}
    for provider, count in COUNTS.items():
        assert provider + "__describe_service" in entries
        description = await call(provider, "describe_service")
        assert (
            description["service_instance"] == instances[provider]
            and description["source_instance"] == source
        )
        assert description["data_environment"] == "historical_copy"
        assert description["environment_basis"] == "service_configuration"
        assert (
            description["coverage_verified"]
            is description["freshness_verified"]
            is False
        )
        assert description["read_only_api"] is True and description["raw_sql"] is False
        published = [
            v["name"]
            for v in catalog["tools"].values()
            if v["progressive"]["provider_id"] == provider
        ]
        assert len(published) == count and set(published) == {
            provider + "__" + t for t in description["tools"]
        }
    extra = {}
    if equipment or generator_metrics or plants or windings:
        from scripts.check_capstone_regions import verified_inventory
        from scripts.capstone_equipment_evidence import check_equipment

        receipt, grids, units = await verified_inventory(original, evidence)
        assert receipt["snapshot"] == original[2]
        with readonly("metadata.sqlite") as meta, readonly("data.sqlite") as db:
            if windings:
                from scripts.capstone_bucket_evidence import check_series_revision
                from scripts.capstone_winding_evidence import check_windings

                gateway_calls = []

                async def winding_gateway(
                    tool, *, partial=None, return_packet=False, **args
                ):
                    evidence.check()
                    reply = await client.call("data_gateway_" + tool, args, catalog)
                    evidence.check()
                    packet = reply["structuredContent"]
                    assert not reply.get("isError")
                    assert packet["status"] == ("partial" if partial else "ok")
                    assert [g["reason"] for g in packet.get("gaps") or []] == (
                        [partial] if partial else []
                    )
                    assert packet["provenance"]["source_instance"] == source
                    assert packet["provenance"]["database_driver"] == "sqlite"
                    gateway_calls.append(tool)
                    if tool == "query_object_series":
                        check_series_revision(tool, args, packet)
                    return packet if return_packet else packet["data"]

                extra["windings"] = await check_windings(
                    call, winding_gateway, source, grid, grids, meta, db
                )
                extra["winding_gateway_calls"] = len(gateway_calls)
            elif plants:
                from scripts.capstone_plant_coverage import check_plants
                from scripts.capstone_bucket_evidence import check_series_revision

                gateway_calls = []
                coverage_revisions = set()
                revision_checks = []
                series_checks = []
                discovery_checks = []

                async def plant_gateway(
                    tool,
                    partial=None,
                    unavailable=None,
                    reject=None,
                    return_packet=False,
                    **args,
                ):
                    evidence.check()
                    reply = await client.call("data_gateway_" + tool, args, catalog)
                    evidence.check()
                    packet = reply["structuredContent"]
                    if reject:
                        assert packet["status"] == "error" and not packet["data"]
                        assert packet["gaps"][0]["reason"] == reject
                        assert packet["provenance"]["source_instance"] == source
                        gateway_calls.append(tool)
                        return None
                    expected = (
                        "unavailable" if unavailable else "partial" if partial else "ok"
                    )
                    assert packet["status"] == expected, (
                        tool,
                        packet["status"],
                        expected,
                    )
                    if partial or unavailable:
                        assert packet["gaps"][0]["reason"] == (partial or unavailable)
                    if unavailable:
                        inner = (
                            packet["data"][0]["result"]
                            if args.get("statistics")
                            else packet
                        )
                        assert inner["status"] == "unavailable" and not inner["data"]
                        assert inner["gaps"][0]["reason"] == unavailable
                        quality = inner["calculation"]
                        assert quality["valid_points"] == 0
                        assert quality["received_points"] == (
                            quality["expected_points"]
                            if unavailable == "no_valid_samples"
                            else 0
                        )
                    else:
                        assert not reply.get("isError")
                    if tool in {
                        "list_object_metrics",
                        "discover_metric_sources",
                        "get_metric_availability",
                    }:
                        data = packet["data"]
                        if tool == "list_object_metrics":
                            revision = data["definition_revision"]
                            assert (
                                args.get("expected_definition_revision", revision)
                                == revision
                            )
                            for metric in data["metrics"]:
                                for option in metric["query_options"]:
                                    assert option["metric_ref"]["revision"] == revision
                        else:
                            revision = data["source_revision"]
                            assert args["metric_ref"]["revision"] == revision
                        assert revision and isinstance(revision, str)
                        coverage_revisions.add(revision)
                        assert len(coverage_revisions) == 1
                        discovery_checks.append(tool)
                    if tool in {
                        "get_metric_coverage_report",
                        "list_metric_coverage_index",
                    }:
                        data = packet["data"]
                        revision = data["source_revision"]
                        assert revision and isinstance(revision, str)
                        coverage_revisions.add(revision)
                        assert len(coverage_revisions) == 1
                        for item in data[
                            "items"
                            if tool == "get_metric_coverage_report"
                            else "entries"
                        ]:
                            if item["metric_ref"]["revision"] != revision:
                                child = item["result"]
                                assert tool == "get_metric_coverage_report"
                                assert child["status"] == "error"
                                assert (
                                    child["gaps"][0]["reason"]
                                    == "metric_revision_changed"
                                )
                                assert (
                                    not item["cache_hit"] and not item["index_written"]
                                )
                        revision_checks.append(tool)
                    if tool in {
                        "query_object_series",
                        "query_database_series",
                        "align_object_metrics",
                    }:
                        coverage_revisions.add(
                            check_series_revision(tool, args, packet)
                        )
                        assert len(coverage_revisions) == 1
                        series_checks.append(tool)
                    origins = (
                        [s["provenance"] for s in packet["data"]["series"]]
                        if tool == "align_object_metrics"
                        else [packet["provenance"]]
                    )
                    assert origins
                    for origin in origins:
                        assert origin["source_instance"] == source
                        assert origin["database_driver"] == "sqlite"
                    gateway_calls.append(tool)
                    return packet if return_packet else packet["data"]

                extra["plant_coverage"] = await check_plants(
                    call, plant_gateway, source, grids, units, meta, db
                )
                assert set(revision_checks) == {
                    "get_metric_coverage_report",
                    "list_metric_coverage_index",
                }
                assert set(series_checks) == {
                    "query_object_series",
                    "query_database_series",
                    "align_object_metrics",
                }
                assert set(discovery_checks) == {
                    "list_object_metrics",
                    "discover_metric_sources",
                    "get_metric_availability",
                }
                extra["discovery_revision_checks"] = len(discovery_checks)
                extra["definition_pagination_verified"] = True
                extra["series_revision_checks"] = len(series_checks)
                extra["coverage_revision_checks"] = len(revision_checks)
                extra["plant_gateway_calls"] = len(gateway_calls)
            elif generator_metrics:
                from scripts.capstone_generator_metrics import check_definitions

                async def gateway(**args):
                    evidence.check()
                    reply = await client.call(
                        "data_gateway_list_object_metrics", args, catalog
                    )
                    evidence.check()
                    packet = reply["structuredContent"]
                    assert not reply.get("isError") and packet["status"] == "ok"
                    assert packet["provenance"]["source_instance"] == source
                    assert packet["provenance"]["database_driver"] == "sqlite"
                    return packet["data"]

                extra["generator_metrics"] = await check_definitions(
                    call, gateway, source, grid, units, meta, db
                )
            else:
                extra["equipment"] = await check_equipment(
                    call, source, grid, grids, units, meta, db
                )
        extra["inventory_calls"] = len(receipt["calls"])
    elif regions:
        from scripts.capstone_region_evidence import check_region

        with readonly("data.sqlite") as db:
            extra["region"] = await check_region(call, source, TABLE, db, table)
    else:
        await business_check(call, source, grid, name)
        extra.update(
            object_identity_verified=True,
            source_mismatch_rejected=True,
            changed_request_rejected=True,
            rows_verified=1,
        )
    assert binding() == original and instances == local_services(
        STATE, COPY, source, load
    )
    audit = verify_routes(
        run_events(STATE / "diagnostics/calls.jsonl", context["run_id"]), context, calls
    )
    return dict(
        scope="local_sqlite_copy",
        data_environment="historical_copy",
        snapshot=original[2],
        production_verified=False,
        model_called=False,
        tools=COUNTS,
        execution=audit,
        shared_transaction_verified=False,
        **extra,
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions for acceptance")
    parser = argparse.ArgumentParser()
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--windings",
        action="store_true",
        help="Verify winding ownership paths and annual availability",
    )
    group.add_argument(
        "--plants",
        action="store_true",
        help="Verify plant sources and missing partitions",
    )
    group.add_argument(
        "--generator-metrics",
        action="store_true",
        help="Check generator identity and metric bindings",
    )
    group.add_argument(
        "--equipment",
        action="store_true",
        help="Verify generator to station to grid relationships",
    )
    group.add_argument(
        "--regions",
        action="store_true",
        help="Compare paged directory members and grouped structured queries",
    )
    print(json.dumps(asyncio.run(evaluate(**vars(parser.parse_args()))), indent=2))
