"""Optional end-to-end check against the published historical grid archives."""

import asyncio
import json
import os
from pathlib import Path

import pytest


@pytest.mark.parametrize(
    "target, flag, url",
    [
        (
            "local-integration",
            "DATA_GATEWAY_CHECK_LOCAL_CAPSTONE",
            "http://127.0.0.1:18001/mcp",
        ),
        (
            "sanqu-trial-18007",
            "DATA_GATEWAY_CHECK_TRIAL_CAPSTONE",
            "http://192.168.72.66:18007/mcp",
        ),
    ],
)
def test_published_topologies_through_capstone(
    tmp_path, target, flag, url, monkeypatch
):
    if os.environ.get(flag) != "1":
        pytest.skip("requires a configured private gateway and Capstone packages")
    from capstone_agent.gateway_connections import GatewayConnectionRegistry
    from scripts.check_national_capstone import check

    runtime = Path("runtime")
    raw = json.loads((runtime / "connections" / (target + ".json")).read_text())
    if raw["url"] != url:
        pytest.fail("Unexpected gateway address")
    if target == "sanqu-trial-18007":
        from data_gateway.client import connect

        monkeypatch.setenv(
            "DATA_GATEWAY_TOKEN", raw["headers"]["Authorization"].split(" ", 1)[1]
        )

        async def identify():
            async with connect(None, url) as session:
                profile = await session.read_resource("gateway://instance-profile/v1")
                assert (
                    json.loads(profile.contents[0].text)["instance_id"]
                    == raw["expected_instance_id"]
                )

        asyncio.run(identify())
    connection = dict(transport="streamable-http", url=url, headers=raw["headers"])
    cases = json.loads(
        (runtime / "national-grid-cases/observations/catalog.json").read_text()
    )["cases"]
    assert cases and len({row["case_id"] for row in cases}) == len(cases)
    manifest = dict(
        schema="capstone-data-gateway/2",
        resource_id="data-gateway",
        namespace="data_gateway_",
        admission="trusted-service-safe-effects",
    )

    async def verify(client, catalog):
        names = {v["name"]: k for k, v in catalog["tools"].items()}

        async def invoke(name, arguments):
            value = await client.call(names[name], arguments, catalog)
            if value.get("isError"):
                pytest.fail(f"{name} returned a tool error")
            packet = value["structuredContent"]
            assert packet["status"] in ("ok", "partial")
            assert packet["provenance"]["source_requests"] == 0
            return packet

        listing = (await invoke("list_national_grid_cases", {}))["data"]
        provinces = [r for r in cases if r.get("level") == "省级"]
        assert provinces and {r["case_id"] for r in listing["mounted_provinces"]} == {
            r["case_id"] for r in provinces
        }
        if os.environ.get("DATA_GATEWAY_CHECK_CASE_PRODUCTS") == "1":
            from types import SimpleNamespace
            from capstone_agent.grid_case_catalog import case_page
            from scripts.check_national_products import verify as verify_products

            for kind, count in (("branch", 18), ("section", 36)):
                page = await case_page(
                    SimpleNamespace(client=client, catalog=catalog),
                    dict(kind=kind, page=1),
                )
                assert not page["more"] and len(page["cases"]) == count
            await verify_products(invoke)
        for row in provinces if target == "sanqu-trial-18007" else cases:
            opened = (await invoke("get_national_grid_case", {"grid": row["name"]}))[
                "data"
            ]
            assert row["case_id"] == opened["case_id"]
            assert row["sha256"] == opened["observations"]["sha256"]
            await check(invoke, opened)

    registry = GatewayConnectionRegistry(
        tmp_path,
        manifest,
        seeds=[dict(id="local", label="Local", connection=connection)],
    )
    try:
        registry.select("local")
        _, access = registry.access_for("local")
        asyncio.run(verify(access.client, access.publication()["catalog"]))
    finally:
        registry.close()
