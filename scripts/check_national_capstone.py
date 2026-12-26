"""Verify a gateway topology with the unmodified Capstone broker and simulator in a temporary workspace."""

import argparse
import asyncio
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import tempfile


async def check(invoke, opened):
    from capstone_agent.gateway_model_artifact import (
        GatewayModelArtifactBroker,
        install_binding,
    )
    from grid_simulator.capabilities import CapabilityRegistry
    from grid_simulator.engine import Pandapower340Engine
    from grid_simulator.models import ContextStore, ModelRegistry
    from grid_simulator.operations import OperationServices, dispatch
    from grid_simulator.protocol import GridCapabilityRequest
    from grid_simulator.workspace import SimulatorWorkspace
    from pandapower.topology import create_nxgraph

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        install_binding(root, "national-check", "import-check")
        grant = await GatewayModelArtifactBroker(invoke).stage(
            opened["artifact_ref"],
            root,
            "national-check",
            "import-check",
            allow_demo=False,
            expires_at=(datetime.now(timezone.utc) + timedelta(minutes=10)).isoformat(),
        )
        assert grant["bundle_sha256"] == opened["bundle"]["sha256"]
        engine = Pandapower340Engine()
        request = GridCapabilityRequest(
            request_id="import-check",
            capability="model.artifact.import",
            arguments={"input_ref": grant["input_ref"]},
        )
        response = dispatch(
            request, root, OperationServices(engine, CapabilityRegistry.load_packaged())
        )
        if not response.ok:
            raise RuntimeError(response.error)
        result = response.result
        branch = opened.get("analysis") in ("experimental_ac_power_flow", "station_equivalent_ac_replay")
        assert result["demo_only"] is False and result["power_flow_ready"] is branch
        assert (
            result["real_power_flow_ready"] is False
            and result["model_revision"] == opened["topology"]["sha256"]
        )
        store = ContextStore(SimulatorWorkspace(root), ModelRegistry(engine))
        net = store.load_network(result["context_ref"])
        assert len(net.bus) == opened["buses"] and len(net.line) == opened["lines"]
        assert (
            len(net.line)
            == create_nxgraph(net, calc_branch_impedances=False).number_of_edges()
        )
        assert (
            net.gateway_quality["observation_sha256"]
            == opened["observations"]["sha256"]
        )
        if branch:
            run = dispatch(
                GridCapabilityRequest(
                    request_id="solve-check",
                    capability="analysis.powerflow.ac.run",
                    arguments={"context_ref": result["context_ref"]},
                ),
                root,
                OperationServices(engine, CapabilityRegistry.load_packaged()),
            )
            if not run.ok:
                raise RuntimeError(run.error)
            return run.result
        assert all(
            net.line[k].isna().all()
            for k in ("r_ohm_per_km", "x_ohm_per_km", "length_km")
        )
        print(
            "Capstone topology imported",
            len(net.bus),
            len(net.line),
            grant["bundle_bytes"],
            flush=True,
        )


async def main(connection, grids):
    from data_gateway.client import connect

    config = json.loads(connection.read_text())
    scheme, token = config["headers"]["Authorization"].split(" ", 1)
    if scheme != "Bearer" or not token:
        raise ValueError("Expected a private bearer connection")
    os.environ["DATA_GATEWAY_TOKEN"] = token
    async with connect(None, config["url"]) as session:

        async def invoke(tool, arguments):
            result = (await session.call_tool(tool, arguments)).structuredContent
            if not result or result["status"] not in {"ok", "partial"}:
                raise RuntimeError(tool, (result or {}).get("gaps"))
            assert result["provenance"]["source_requests"] == 0
            return result

        names = {t.name for t in (await session.list_tools()).tools}
        assert {
            "get_national_grid_case",
            "get_network_model_artifact",
            "read_network_model_artifact",
        } <= names
        for grid in grids:
            opened = (await invoke("get_national_grid_case", {"grid": grid}))["data"]
            await check(invoke, opened)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("grids", nargs="+")
    parser.add_argument(
        "--connection",
        type=Path,
        default=Path("runtime/connections/local-integration.json"),
    )
    args = parser.parse_args()
    asyncio.run(main(args.connection, args.grids))
