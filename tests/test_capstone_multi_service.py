"""Verify routing at the HTTP MCP boundary with identical upstream tool names."""

import asyncio
from functools import wraps

import pytest


@pytest.mark.parametrize("cache_seconds", ["0", "120"])
def test_same_source_query_routing(monkeypatch, cache_seconds):
    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_catalog.server")
    QueryService = pytest.importorskip("epri_query.server").QueryService
    from scripts.check_capstone_catalog import fingerprint
    from scripts.check_capstone_native_grants import authorize, run
    from scripts.check_capstone_pair import check
    from scripts.check_capstone_schema import discover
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

        authorize(root, token, ["epri-query", "epri-catalog"], [])
        status, schema = await selected(instances[1])
        assert status in ("access_view_mismatch", "contracts_mismatch")
        assert schema is None and not events and not reads
        return {}

    asyncio.run(
        run(
            shared_check=verify,
            with_catalog=True,
            second_query=True,
            extra_query_tables=("main.stations",),
        )
    )
