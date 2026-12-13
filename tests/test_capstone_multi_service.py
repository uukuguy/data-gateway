"""Verify routing at the HTTP MCP boundary with identical upstream tool names."""

import asyncio
from contextlib import closing
from functools import wraps
import sqlite3

import pytest


@pytest.mark.parametrize("cache_seconds", ["0", "120"])
def test_same_source_query_routing(monkeypatch, cache_seconds):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_catalog.server")
    QueryService = pytest.importorskip("epri_query.server").QueryService
    from scripts.check_capstone_catalog import fingerprint
    from scripts.check_capstone_native_grants import authorize, run
    from scripts.check_capstone_pair import check
    from scripts.check_capstone_schema import discover, receipt
    from scripts.check_capstone_sources import check_sources

    monkeypatch.setenv("DATA_GATEWAY_UPSTREAM_CATALOG_CACHE_SECONDS", cache_seconds)
    events = []

    def traced(name):
        original = getattr(QueryService, name)

        @wraps(original)
        def invoke(self, *args, **kwargs):
            events.append((self.settings.instance_id, name))
            return original(self, *args, **kwargs)

        return invoke

    for name in QueryService.tools:
        monkeypatch.setattr(QueryService, name, traced(name))

    async def verify(root, token, client, path, gate, reads):
        with closing(sqlite3.connect(path)) as db, db:
            db.execute(
                "CREATE TABLE SG_CON_PWRGRID_B(ID TEXT, NAME TEXT, PARENT_ID TEXT, amount INTEGER)"
            )
        baseline = await check_sources(client, "synthetic")
        events.clear()
        instances = ("fixture-query", "fixture-secondary")
        report = await check(client, baseline, "synthetic", expected_driver="sqlite")
        assert report["stop_reason"] == "no_unique_pair"
        assert report["candidate_services"]["query"] == sorted(
            map(fingerprint, instances)
        )
        assert not events

        async def selected(instance):
            return await discover(
                client,
                baseline,
                "synthetic",
                None,
                None,
                "sqlite",
                "stations",
                from_pair=True,
                pair_services=(fingerprint("fixture-catalog"), fingerprint(instance)),
            )

        for instance in instances:
            status, schema = await selected(instance)
            assert status == "ok"
            assert schema["evidence_binding"]["service_sha256"] == fingerprint(instance)
            assert events == [
                (instance, method)
                for method in (
                    "describe_service",
                    "search_data_catalog",
                    "describe_data_table",
                )
            ]
            events.clear()

        async def numeric(**options):
            return await discover(
                client,
                baseline,
                "synthetic",
                None,
                None,
                "sqlite",
                from_pair=True,
                exact_table="main.SG_CON_PWRGRID_B",
                numeric_field="amount",
                **options,
            )

        def pair_for(instance):
            return fingerprint("fixture-catalog"), fingerprint(instance)

        reviewed = receipt(*await numeric(pair_services=pair_for(instances[1])))
        assert reviewed["stop_reason"] is None
        events.clear()
        assert await numeric(
            preflight="max",
            schema_receipt=reviewed,
            pair_services=pair_for(instances[0]),
        ) == ("schema_receipt_mismatch", None)
        assert not events
        status, planned = await numeric(preflight="max", schema_receipt=reviewed)
        assert status == "ok"
        assert planned["evidence_binding"]["schema_receipt_sha256"] == fingerprint(
            reviewed
        )
        assert {instance for instance, _ in events} == {instances[1]}
        assert events[-1][1] == "prepare_data_query" and not reads
        events.clear()

        directory = await check(
            client,
            baseline,
            "synthetic",
            expected_driver="sqlite",
            list_objects=True,
            pair_services=(fingerprint("fixture-catalog"), fingerprint(instances[1])),
        )
        (kind,) = directory["object_types"]
        events.clear()

        async def resume():
            return await discover(
                client,
                baseline,
                "synthetic",
                None,
                None,
                "sqlite",
                from_pair=True,
                object_type=kind["object_type"],
                directory_receipt=directory,
            )

        status, schema = await resume()
        assert status == "ok"
        binding = schema["evidence_binding"]
        assert binding["service_sha256"] == fingerprint(instances[1])
        assert binding["directory_receipt_sha256"] == fingerprint(directory)
        assert {instance for instance, _ in events} == {instances[1]}
        events.clear()

        authorize(root, token, ["epri-query", "epri-catalog"], [])
        status, schema = await selected(instances[1])
        assert status in ("access_view_mismatch", "contracts_mismatch")
        assert schema is None and not events and not reads
        assert await resume() == (status, None)
        assert await numeric(preflight="max", schema_receipt=reviewed) == (status, None)
        assert not events and not reads
        return {}

    asyncio.run(
        run(
            shared_check=verify,
            with_catalog=True,
            second_query_source="synthetic",
            extra_query_tables=("main.stations",),
        )
    )


def test_different_declared_sources_require_review_before_dispatch():
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_catalog.server")
    pytest.importorskip("epri_query.server")
    from unittest.mock import AsyncMock, patch
    from scripts.check_capstone_catalog import fingerprint
    from scripts.check_capstone_native_grants import run
    from scripts.check_capstone_pair import check
    from scripts.check_capstone_sources import check_sources

    async def verify(root, token, client, path, gate, reads):
        baseline = await check_sources(client, "synthetic")
        assert baseline["distinct_source_ids"] == 2
        with patch.object(type(client), "call", new_callable=AsyncMock) as dispatch:
            report = await check(
                client, baseline, "synthetic", expected_driver="sqlite"
            )
            assert report["stop_reason"] == "source_selection_required"
            choices = {row["source_sha256"]: row for row in report["candidate_sources"]}
            assert choices[fingerprint("synthetic")]["pair_count"] == 1
            assert choices[fingerprint("isolated")]["pair_count"] == 0
            rejected = await check(
                client, baseline, "synthetic", fingerprint("isolated")
            )
            assert rejected["stop_reason"] == "no_unique_pair"
            dispatch.assert_not_called()

        approved = await check(
            client,
            baseline,
            "synthetic",
            fingerprint("synthetic"),
            expected_driver="sqlite",
        )
        assert approved["pair_found"] and approved["stop_reason"] is None
        assert not reads
        return {}

    asyncio.run(
        run(shared_check=verify, with_catalog=True, second_query_source="isolated")
    )


@pytest.mark.parametrize("strict", [True, False])
def test_stale_published_guard_policy_stops_before_dispatch(monkeypatch, strict):
    """Change the effective instance policy while keeping the published schema."""
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_catalog.server")
    QueryService = pytest.importorskip("epri_query.server").QueryService
    from unittest.mock import patch
    from scripts.check_capstone_catalog import fingerprint
    from scripts.check_capstone_native_grants import run
    from scripts.check_capstone_navigation import count_keys
    from scripts.check_capstone_pair import check
    from scripts.check_capstone_schema import discover
    from scripts.check_capstone_sources import check_sources

    instances = []
    original = QueryService.__init__

    def capture(self, config):
        original(self, config)
        instances.append(self)

    monkeypatch.setattr(QueryService, "__init__", capture)

    async def verify(root, token, client, path, gate, reads):
        (instance,) = instances
        before = await check_sources(client, "synthetic")
        assert (await check(client, before, "synthetic"))["pair_found"]
        instance.settings.require_read_constraints = not strict
        changed = await check_sources(client, "synthetic", before)
        assert changed["stop_reason"] == "read_constraint_policy_changed"
        baseline = await check_sources(client, "synthetic")
        assert baseline["stop_reason"] is None
        source = fingerprint("synthetic")
        service = fingerprint("fixture-query")
        reason = "read_constraint_contract_mismatch"
        with patch.object(client, "call") as dispatch:
            result = await check(client, baseline, "synthetic")
            assert result["stop_reason"] == reason and not result["pair_found"]
            assert "next_action" in result
            assert await discover(
                client, baseline, "synthetic", source, service, "sqlite", "stations"
            ) == (reason, None)
            assert await count_keys(
                client,
                "synthetic",
                baseline=baseline,
                source_sha256=source,
                service_sha256=service,
            ) == (reason, None)
            dispatch.assert_not_called()
        assert not reads
        return {}

    asyncio.run(
        run(shared_check=verify, with_catalog=True, require_read_constraints=strict)
    )
