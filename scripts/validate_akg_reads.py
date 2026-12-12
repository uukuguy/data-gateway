"""Offline dual-wheel acceptance. No production adapter or business data."""

import argparse
import asyncio
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

CARD = "describe_application_knowledge"
PAGE = "read_fixture_page"
PARENT = "inspect_fixture_pages"
CALLS = []


def read_fixture_page(offset):
    from data_gateway.platform_execution import source_read

    source_read()
    CALLS.append(offset)
    if offset == 1 and MODE == "interrupted":
        raise RuntimeError("synthetic interruption")
    if offset == 1 and MODE == "partial":
        return {
            "status": "partial",
            "data": {"cursor": 1},
            "gaps": [{"reason": "fixture_gap", "message": "Synthetic missing page"}],
        }
    return {
        "status": "ok",
        "data": {"rows": [f"fixture-{offset}"], "cursor": 1 if offset == 0 else None},
    }


def manifest(name, provider, version="1"):
    schema = {"type": "object", "additionalProperties": False}
    if name == PAGE:
        schema.update(
            properties={"offset": {"type": "integer", "enum": [0, 1]}},
            required=["offset"],
        )
    return {
        "contract_version": 1,
        "id": name,
        "title": name,
        "description": name,
        "provider": provider,
        "version": version,
        "metadata": {"provider_id": provider},
        "tools": [
            {
                "name": name,
                "description": f"Synthetic acceptance {version}",
                "input_schema": schema,
                "output_schema": {"type": "object"},
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "openWorldHint": False,
                },
                "environment_required": False,
                "execution": {"kind": "local", "target": "__main__:" + name},
            }
        ],
    }


def build(root, *contracts):
    from akg.provider import registration
    from data_gateway.server import create_server
    from data_gateway.service import Gateway

    os.environ["DATA_GATEWAY_STATE_DIR"] = str(root)
    paths = []
    for contract in [registration(), *contracts]:
        path = root / (contract["id"] + ".json")
        path.write_text(json.dumps(contract))
        paths.append(str(path))
    config = root / "gateway.json"
    config.write_text(
        json.dumps({"toolset_sources": paths, "limits": {"cache_path": None}})
    )
    return create_server(Gateway.from_file(config))


async def probe(root):
    from importlib.metadata import version
    import akg
    import data_gateway
    from akg.knowledge import card
    from data_gateway.contracts import result
    from data_gateway.controlled_read import (
        ReadBinding,
        composed_reads,
        dispatch_composed,
    )
    from data_gateway.platform_execution import Limits
    from data_gateway.progressive_discovery import fingerprint
    from data_gateway.provider_access import ProviderGrant, access_scope
    from mcp.shared.memory import create_connected_server_and_client_session

    for package in (akg, data_gateway):
        assert Path(sys.prefix).resolve() in Path(package.__file__).resolve().parents
    source = manifest(PAGE, "fixture")
    parent = manifest(PARENT, "test_adapter")
    baseline = build(root, source)
    entries = {
        r["name"]: r
        for r in baseline._tool_manager.dispatch_snapshot().entries.values()
    }
    knowledge_revision = card()["revision"]
    observed = []

    def pin(name):
        row = entries[name]
        return ReadBinding(name, row["provider_id"], row["tool_contract_revision"])

    @composed_reads(knowledge=pin(CARD), pages=pin(PAGE))
    async def inspect_pages(read):
        knowledge = await read(
            "knowledge", {"unit": "S07", "expected_revision": knowledge_revision}
        )
        observed.append(fingerprint(knowledge))
        assert knowledge["status"] == "ok" and knowledge["data"]["executable"] is False
        cursor = 0
        rows = []
        for _ in range(2):
            page = await read("pages", {"offset": cursor})
            observed.append(fingerprint(page))
            if page["status"] != "ok":
                return result("partial", page["data"], gaps=page["gaps"])
            rows.extend(page["data"]["rows"])
            cursor = page["data"]["cursor"]
            if cursor is None:
                return result("ok", {"rows": rows})
        raise RuntimeError("unexpected fixture cursor")

    globals()[PARENT] = inspect_pages
    global MODE
    server = build(root, source, parent)
    admission = json.loads((root / "contract-publication.json").read_text())[
        "read_admission"
    ]
    receipt = admission["tools"][PARENT]
    assert receipt["status"] == "admitted" and not CALLS
    assert receipt["registration_version"] == parent["version"]
    assert admission["revision"] == fingerprint(admission["tools"])
    assert receipt["parent_revision"] == next(
        r["tool_contract_revision"]
        for r in server._tool_manager.dispatch_snapshot().entries.values()
        if r["name"] == PARENT
    )
    pins = {r["name"]: r["actual_revision"] for r in receipt["dependencies"]}
    runs = {}
    async with create_connected_server_and_client_session(server) as client:
        assert {CARD, PAGE, PARENT} <= {
            t.name for t in (await client.list_tools()).tools
        }
        for MODE in ("complete", "partial", "interrupted"):
            CALLS.clear()
            observed.clear()
            packet = (await client.call_tool(PARENT, {})).structuredContent
            assert packet is not None, f"Missing structured response for {MODE}"
            assert CALLS == [0, 1]
            if MODE == "interrupted":
                assert (
                    packet["status"] == "partial"
                    and packet["gaps"][0]["reason"] == "source_read_failed"
                )
                assert "rows" not in packet["data"]
            else:
                if MODE == "complete":
                    assert packet["status"] == "ok" and packet["data"]["rows"] == [
                        "fixture-0",
                        "fixture-1",
                    ]
                else:
                    assert (
                        packet["status"] == "partial" and packet["data"]["cursor"] == 1
                    )
                    assert packet["gaps"][0]["reason"] == "fixture_gap"
                steps = packet["provenance"]["controlled_reads"]
                assert [s["response_sha256"] for s in steps] == observed
                assert all(
                    s["tool_contract_revision"] == pins[s["name"]] for s in steps
                )
            request_id = packet["provenance"]["request_id"]
            log = (root / "diagnostics/calls.jsonl").read_text().splitlines()
            events = [json.loads(line) for line in log]
            children = [
                e["child_tool"]
                for e in events
                if e["request_id"] == request_id
                and e.get("stage") == "platform.child"
                and e["event"] == "finished"
            ]
            assert children == [CARD, PAGE, PAGE]
            runs[MODE] = {
                "status": packet["status"],
                "request_id": request_id,
                "children": children,
                "packet_sha256": fingerprint(packet),
                "steps": packet["provenance"].get("controlled_reads", []),
                "gaps": [g["reason"] for g in packet.get("gaps", [])],
            }
    CALLS.clear()
    with access_scope(ProviderGrant(frozenset({"test_adapter", "akg"}))):
        denied = (await server.call_tool(PARENT, {})).structuredContent
        assert denied["status"] == "partial"
        assert denied["gaps"][0]["reason"] == "source_not_authorized" and not CALLS
    budget = (
        await dispatch_composed(
            server._tool_manager,
            server.toolset_runtime,
            PARENT,
            {},
            limits=Limits(children=1),
        )
    ).structuredContent
    assert budget["status"] == "partial"
    assert budget["gaps"][0]["reason"] == "platform_children_exhausted" and not CALLS
    for replacement in (manifest(PAGE, "different"), manifest(PAGE, "fixture", "2")):
        changed = build(root, replacement, parent)
        assert PARENT not in changed.toolset_runtime.published
        assert (
            changed.toolset_runtime.read_admission["tools"][PARENT]["reason"]
            == "source_contract_changed"
        )
        assert (await changed.call_tool(CARD, {"unit": "S07"})).structuredContent[
            "data"
        ]["executable"] is False
    assert not CALLS
    assert build(root, source, parent).toolset_runtime.read_admission == admission
    return {
        "schema": "gateway-akg-acceptance/1",
        "synthetic": True,
        "business_verified": False,
        "gateway": version("data-gateway"),
        "akg": version("application-knowledge-gateway"),
        "knowledge_revision": knowledge_revision,
        "admission": admission,
        "runs": runs,
        "verified": [
            "grant_reduced",
            "budget_exhausted",
            "provider_changed",
            "contract_changed",
            "restored",
        ],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--akg", type=Path)
    parser.add_argument("--probe", action="store_true")
    args = parser.parse_args()
    if not __debug__:
        raise RuntimeError("Checks require assertions")
    if args.probe:
        with tempfile.TemporaryDirectory(prefix="akg-probe-") as state:
            print(json.dumps(asyncio.run(probe(Path(state))), sort_keys=True))
        return
    if not args.akg:
        parser.error("--akg is required")
    gateway = Path(__file__).resolve().parents[1]
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(
            ("DATA_GATEWAY_", "GRID_AGENT_", "MCP_AUTH_", "PYTHON", "UV_PROJECT_")
        )
        and k != "VIRTUAL_ENV"
    }
    env["UV_OFFLINE"] = "1"
    with tempfile.TemporaryDirectory(prefix="gateway-akg-") as tmp:
        root = Path(tmp)

        def run(*args, cwd=root):
            subprocess.run(
                args,
                cwd=cwd,
                check=True,
                env=env,
                timeout=180,
                stdout=subprocess.DEVNULL,
            )

        wheels = []
        for project in (gateway, args.akg.resolve()):
            target = root / project.name
            run("uv", "build", "--offline", "--wheel", "--out-dir", target, project)
            (wheel,) = target.glob("*.whl")
            wheels.append(wheel)
        python = root / "env/bin/python"
        run("uv", "venv", "--python", sys.executable, root / "env")
        run(
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--no-emit-project",
            "--output-file",
            root / "requirements.txt",
            cwd=gateway,
        )
        run("uv", "pip", "sync", "--python", python, root / "requirements.txt")
        run("uv", "pip", "install", "--python", python, "--no-deps", *wheels)
        report = json.loads(
            subprocess.check_output(
                [python, "-I", Path(__file__).resolve(), "--probe"],
                cwd=root,
                env=env,
                timeout=90,
            )
        )
        report["wheels"] = {
            w.name: hashlib.sha256(w.read_bytes()).hexdigest() for w in wheels
        }
        print(json.dumps(report, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()
