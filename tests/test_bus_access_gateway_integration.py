"""End-to-end gateway MCP chain, admission blocking, delegation scope/revocation, and real process lifecycle drill."""

from __future__ import annotations

import asyncio
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import urllib.request

import pytest

ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = ROOT / "services/national-bus-access"
DESCRIPTOR_PATH = SERVICE_DIR / "descriptors/acline-dev-measure-synthetic-v1.json"
FIXTURES_DIR = SERVICE_DIR / "fixtures/acline-dev-measure-synthetic-v1"
MATRIX_PATH = SERVICE_DIR / "compatibility-matrix.json"

sys.path.insert(0, str(SERVICE_DIR / "python-client/src"))
sys.path.insert(0, str(ROOT / "src"))

from data_gateway.bus_access_binding import BusAccessBinding, bus_access_bound
from data_gateway.provider_access import ProviderGrant, access_scope
from data_gateway.server import create_server
from data_gateway.service import Gateway
from sgai_bus_access import BusAccessClient, OperationDescriptor


def _canonical_sha256(obj: dict) -> str:
    return hashlib.sha256(
        json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


@pytest.fixture(scope="module")
def built_release(tmp_path_factory):
    out = tmp_path_factory.mktemp("p10-e2e-release")
    subprocess.run(
        [sys.executable, str(ROOT / "scripts/build_bus_access_release.py"), "--output", str(out)],
        check=True,
        capture_output=True,
        text=True,
    )
    return out


def _register_akg_tool(
    tmp_path: Path,
    monkeypatch,
    *,
    tool_name: str,
    binding: BusAccessBinding,
    tool_connections: dict,
    handler_override=None,
    unsafe: bool = False,
):
    module = sys.modules[__name__]
    service_token = tool_connections.get("national-bus-access", {}).get("service_token", "")

    if handler_override is None:

        @bus_access_bound(binding)
        async def akg_adapter(bus_access, sg_dev_id: str, start_time_ms: int, end_time_ms: int):
            grant = bus_access.issue_delegation(
                window_start_ms=start_time_ms,
                window_end_ms=end_time_ms,
                allowed_objects=[sg_dev_id],
            )
            descriptor = OperationDescriptor.from_file(grant.descriptor_path)
            client = BusAccessClient.remote(
                grant.service_url,
                grant.service_token,
                descriptor,
                max_response_bytes=grant.max_response_bytes,
            )
            resp = client.invoke(
                call_id=f"call-{grant.delegation_id}",
                parent_execution_id=grant.parent_execution_id,
                delegation_token=grant.delegation_token,
                remaining_deadline_ms=grant.remaining_deadline_ms,
                params={
                    "sg_dev_id": sg_dev_id,
                    "meas_type": "11012001",
                    "data_source_id": "DS_SYN_01",
                    "start_time_ms": start_time_ms,
                    "end_time_ms": end_time_ms,
                    "data_type": 0,
                    "interval": 1,
                    "time_space": 5,
                },
            )
            first_row = resp.payload.as_host().entries[2].value.as_host().entries[0].value.as_host()[0]
            val_decimal = next(e.value.as_host() for e in first_row.entries if e.key.as_host() == "value")
            assert val_decimal == Decimal("12.3400")
            return {
                "status": "ok",
                "data": {
                    "sg_dev_id": sg_dev_id,
                    "completeness": resp.completeness,
                    "first_decimal_str": str(val_decimal),
                    "source_calls": resp.usage["source_calls"],
                },
            }

        fn = akg_adapter
    else:
        fn = handler_override

    monkeypatch.setattr(module, tool_name, fn, raising=False)
    monkeypatch.setenv("DATA_GATEWAY_STATE_DIR", str(tmp_path / "gw-state"))

    manifest = {
        "contract_version": 1,
        "id": "akg_bus_tools",
        "title": "AKG Bus Tools",
        "description": "AKG synthetic bus-access adapter",
        "provider": "akg",
        "version": "0.2.0",
        "metadata": {"provider_id": "akg"},
        "tools": [
            {
                "name": tool_name,
                "description": "AKG synthetic acline measure adapter",
                "input_schema": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["sg_dev_id", "start_time_ms", "end_time_ms"],
                    "properties": {
                        "sg_dev_id": {"type": "string"},
                        "start_time_ms": {"type": "integer"},
                        "end_time_ms": {"type": "integer"},
                    },
                },
                "output_schema": {"type": "object"},
                "annotations": {
                    "readOnlyHint": True,
                    "destructiveHint": False,
                    "openWorldHint": unsafe,
                },
                "environment_required": False,
                "execution": {"kind": "local", "target": f"{__name__}:{tool_name}"},
            }
        ],
    }
    ts_path = tmp_path / f"{tool_name}.json"
    ts_path.write_text(json.dumps(manifest), encoding="utf-8")
    cfg_path = tmp_path / f"gateway-{tool_name}.json"
    cfg_path.write_text(
        json.dumps(
            {
                "toolset_sources": [str(ts_path)],
                "tool_connections": tool_connections,
                "limits": {"cache_path": None},
            }
        ),
        encoding="utf-8",
    )
    return create_server(Gateway.from_file(cfg_path))


def test_gateway_phase1_mcp_chain_and_scope_and_revocation(built_release, tmp_path, monkeypatch):
    desc = json.loads(DESCRIPTOR_PATH.read_text("utf-8"))
    service_token = "svc-e2e-token-123456"
    admin_token = "adm-e2e-token-123456"
    delegation_secret = "del-e2e-secret-key-123456"
    state_dir = tmp_path / "svc-state"

    deploy_res = subprocess.run(
        [
            sys.executable, str(ROOT / "scripts/bus_access_lifecycle.py"),
            "deploy",
            "--bundle", str(built_release),
            "--state", str(state_dir),
            "--mode", "mock",
            "--service-token", service_token,
            "--admin-token", admin_token,
            "--delegation-secret", delegation_secret,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    deployed = json.loads(deploy_res.stdout)
    base_url = f"http://127.0.0.1:{deployed['port']}"

    try:
        binding = BusAccessBinding(
            operation_id=desc["operation_id"],
            operation_revision=desc["revision"],
            descriptor_sha256=desc["descriptor_sha256"],
            program_sha256="a" * 64,
            tool_revision="0.2.0",
            allowed_objects=("001234567890",),
            allowed_metrics=("11012001",),
            allowed_data_sources=("DS_SYN_01",),
            max_calls=2,
        )
        connections = {
            "national-bus-access": {
                "url": base_url,
                "descriptor_path": str(DESCRIPTOR_PATH),
                "compatibility_matrix_path": str(MATRIX_PATH),
                "service_token": service_token,
                "delegation_secret": delegation_secret,
            }
        }
        server = _register_akg_tool(
            tmp_path, monkeypatch, tool_name="akg_acline_measure", binding=binding, tool_connections=connections
        )
        receipt = server.toolset_runtime.read_admission
        assert receipt["source_accessed"] is False
        assert receipt["tools"]["akg_acline_measure"]["status"] == "admitted"
        assert "akg_acline_measure" in server.toolset_runtime.published

        async def call_mcp(srv, arguments):
            from mcp.shared.memory import create_connected_server_and_client_session

            async with create_connected_server_and_client_session(srv) as client:
                names = {t.name for t in (await client.list_tools()).tools}
                assert "akg_acline_measure" in names
                return await client.call_tool("akg_acline_measure", arguments)

        result = asyncio.run(
            call_mcp(
                server,
                {
                    "sg_dev_id": "001234567890",
                    "start_time_ms": 1751328000000,
                    "end_time_ms": 1751328900000,
                },
            )
        )
        assert not result.isError, result.content
        body = result.structuredContent
        assert body["status"] == "ok"
        assert body["data"]["first_decimal_str"] == "12.3400"
        assert body["data"]["completeness"] == "complete"
        assert body["data"]["source_calls"] == 1
        prov = body["provenance"]["bus_access_delegation"]
        assert prov["operation_id"] == desc["operation_id"]
        assert prov["descriptor_sha256"] == desc["descriptor_sha256"]
        assert prov["program_sha256"] == "a" * 64
        assert len(prov["delegations"]) == 1

        raw_text = json.dumps(body, ensure_ascii=False)
        assert service_token not in raw_text
        assert delegation_secret not in raw_text
        assert "delegation_token" not in raw_text

        stats_req = urllib.request.Request(
            f"{base_url}/v1/mock/stats",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        with urllib.request.urlopen(stats_req, timeout=5) as resp:
            stats = json.loads(resp.read().decode("utf-8"))
        assert stats["source_call_count"] == 1

        # Scope narrowing rejection (attempting unauthorized object stops with 0 extra source calls)
        out_of_scope = asyncio.run(
            call_mcp(
                server,
                {
                    "sg_dev_id": "000000000001",
                    "start_time_ms": 1751328000000,
                    "end_time_ms": 1751328900000,
                },
            )
        )
        assert out_of_scope.structuredContent["status"] != "ok"
        assert out_of_scope.structuredContent["gaps"][0]["reason"] == "bus_access_scope_exceeded"
        with urllib.request.urlopen(stats_req, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["source_call_count"] == 1

        # Mid-flight grant revocation blocks delivery with zero source calls
        valid_flag = [True]

        @bus_access_bound(binding)
        async def revoking_handler(bus_access, sg_dev_id: str, start_time_ms: int, end_time_ms: int):
            valid_flag[0] = False
            bus_access.issue_delegation(window_start_ms=start_time_ms, window_end_ms=end_time_ms)
            return {"status": "ok"}

        rev_dir = tmp_path / "rev-gw"
        rev_dir.mkdir()
        rev_srv = _register_akg_tool(
            rev_dir,
            monkeypatch,
            tool_name="akg_acline_revoke",
            binding=binding,
            tool_connections=connections,
            handler_override=revoking_handler,
        )

        async def call_revoked():
            from mcp.shared.memory import create_connected_server_and_client_session

            with access_scope(ProviderGrant(frozenset({"akg"})), validate=lambda: valid_flag[0]):
                async with create_connected_server_and_client_session(rev_srv) as client:
                    return await client.call_tool(
                        "akg_acline_revoke",
                        {
                            "sg_dev_id": "001234567890",
                            "start_time_ms": 1751328000000,
                            "end_time_ms": 1751328900000,
                        },
                    )

        rev_res = asyncio.run(call_revoked())
        assert rev_res.structuredContent["status"] != "ok"
        assert rev_res.structuredContent["gaps"][0]["reason"] == "authorization_view_changed"
        with urllib.request.urlopen(stats_req, timeout=5) as resp:
            assert json.loads(resp.read().decode("utf-8"))["source_call_count"] == 1
    finally:
        subprocess.run(
            [sys.executable, str(ROOT / "scripts/bus_access_lifecycle.py"), "stop", "--state", str(state_dir)],
            check=True,
            capture_output=True,
        )


def test_gateway_admission_blocks_unconfigured_mismatch_and_incompatible(tmp_path, monkeypatch):
    desc = json.loads(DESCRIPTOR_PATH.read_text("utf-8"))
    base_binding = BusAccessBinding(
        operation_id=desc["operation_id"],
        operation_revision=desc["revision"],
        descriptor_sha256=desc["descriptor_sha256"],
        program_sha256="a" * 64,
        tool_revision="0.2.0",
        allowed_objects=("001234567890",),
        allowed_metrics=("11012001",),
        allowed_data_sources=("DS_SYN_01",),
    )

    # 1. Missing connection config -> held & invoking returns executed=False
    d1 = tmp_path / "case1"
    d1.mkdir()
    s1 = _register_akg_tool(d1, monkeypatch, tool_name="akg_unconf", binding=base_binding, tool_connections={})
    assert s1.toolset_runtime.read_admission["tools"]["akg_unconf"]["status"] == "held"
    assert s1.toolset_runtime.read_admission["tools"]["akg_unconf"]["reason"] == "bus_access_not_configured"
    assert "akg_unconf" not in s1.toolset_runtime.published

    async def call_held():
        from mcp.shared.memory import create_connected_server_and_client_session

        async with create_connected_server_and_client_session(s1) as client:
            return await client.call_tool(
                "akg_unconf",
                {"sg_dev_id": "001234567890", "start_time_ms": 1, "end_time_ms": 2},
            )

    held_res = asyncio.run(call_held())
    assert held_res.structuredContent["data"]["executed"] is False
    assert held_res.structuredContent["gaps"][0]["reason"] == "bus_access_not_configured"

    # 2. Descriptor SHA mismatch -> held
    d2 = tmp_path / "case2"
    d2.mkdir()
    bad_desc_binding = BusAccessBinding(
        operation_id=desc["operation_id"],
        operation_revision=desc["revision"],
        descriptor_sha256="f" * 64,
        program_sha256="a" * 64,
        tool_revision="0.2.0",
        allowed_objects=("001234567890",),
        allowed_metrics=("11012001",),
        allowed_data_sources=("DS_SYN_01",),
    )
    conn_ok = {
        "national-bus-access": {
            "url": "http://127.0.0.1:19999",
            "descriptor_path": str(DESCRIPTOR_PATH),
            "compatibility_matrix_path": str(MATRIX_PATH),
            "service_token": "tok-12345678",
            "delegation_secret": "del-secret-key-123456",
        }
    }
    s2 = _register_akg_tool(d2, monkeypatch, tool_name="akg_mismatch", binding=bad_desc_binding, tool_connections=conn_ok)
    assert s2.toolset_runtime.read_admission["tools"]["akg_mismatch"]["reason"] == "bus_access_descriptor_mismatch"
    assert "akg_mismatch" not in s2.toolset_runtime.published

    # 3. Incompatible compatibility matrix SDK -> held
    d3 = tmp_path / "case3"
    d3.mkdir()
    bad_sdk_binding = BusAccessBinding(
        operation_id=desc["operation_id"],
        operation_revision=desc["revision"],
        descriptor_sha256=desc["descriptor_sha256"],
        program_sha256="a" * 64,
        tool_revision="0.2.0",
        allowed_objects=("001234567890",),
        allowed_metrics=("11012001",),
        allowed_data_sources=("DS_SYN_01",),
        sdk_version="site-sdk-9.9",
    )
    s3 = _register_akg_tool(d3, monkeypatch, tool_name="akg_incompat", binding=bad_sdk_binding, tool_connections=conn_ok)
    assert s3.toolset_runtime.read_admission["tools"]["akg_incompat"]["reason"] == "bus_access_incompatible_bundle"

    # 4. Changing program_sha256 changes tool_contract_revision in progressive_discovery
    d4 = tmp_path / "case4"
    d4.mkdir()
    s4a = _register_akg_tool(d4, monkeypatch, tool_name="akg_rev", binding=base_binding, tool_connections=conn_ok)
    rev_a = next(
        e["tool_contract_revision"]
        for e in s4a._tool_manager.dispatch_snapshot().entries.values()
        if e["name"] == "akg_rev"
    )
    binding_b = BusAccessBinding(
        operation_id=desc["operation_id"],
        operation_revision=desc["revision"],
        descriptor_sha256=desc["descriptor_sha256"],
        program_sha256="b" * 64,
        tool_revision="0.2.1",
        allowed_objects=("001234567890",),
        allowed_metrics=("11012001",),
        allowed_data_sources=("DS_SYN_01",),
    )
    d4b = tmp_path / "case4b"
    d4b.mkdir()
    s4b = _register_akg_tool(d4b, monkeypatch, tool_name="akg_rev", binding=binding_b, tool_connections=conn_ok)
    rev_b = next(
        e["tool_contract_revision"]
        for e in s4b._tool_manager.dispatch_snapshot().entries.values()
        if e["name"] == "akg_rev"
    )
    assert rev_a != rev_b


def test_real_process_deploy_incompatible_upgrade_freeze_and_rollback(built_release, tmp_path):
    state_dir = tmp_path / "managed-svc"
    service_token = "svc-lifecycle-token"
    admin_token = "adm-lifecycle-token"
    delegation_secret = "del-lifecycle-secret-1234"
    lifecycle = [sys.executable, str(ROOT / "scripts/bus_access_lifecycle.py")]

    # 1. Deploy approved v0.2.0
    dep = subprocess.run(
        [
            *lifecycle, "deploy",
            "--bundle", str(built_release),
            "--state", str(state_dir),
            "--mode", "mock",
            "--service-token", service_token,
            "--admin-token", admin_token,
            "--delegation-secret", delegation_secret,
        ],
        check=True,
        capture_output=True,
        text=True,
    )
    dep_state = json.loads(dep.stdout)
    assert dep_state["status"] == "deployed"
    orig_pid = dep_state["pid"]

    try:
        # Live remote call works against v0.2.0
        desc = OperationDescriptor.from_file(DESCRIPTOR_PATH)
        fix = json.loads((FIXTURES_DIR / "success-measure.json").read_text("utf-8"))
        from data_gateway.bus_access_delegation import DelegationScope, issue_delegation_token

        tok = issue_delegation_token(
            delegation_secret,
            DelegationScope(
                delegation_id="del-life-1",
                parent_execution_id="par-life-1",
                user_id="op",
                tool_id="akg.acline_loss",
                tool_revision="0.2.0",
                program_sha256="a" * 64,
                operation_id=desc.operation_id,
                operation_revision=desc.revision,
                descriptor_sha256=desc.descriptor_sha256,
                allowed_objects=(fix["params"]["sg_dev_id"],),
                allowed_metrics=(fix["params"]["meas_type"],),
                allowed_data_sources=(fix["params"]["data_source_id"],),
                window_start_ms=fix["params"]["start_time_ms"],
                window_end_ms=fix["params"]["end_time_ms"],
                deadline_epoch_ms=int(time.time() * 1000) + 60_000,
                max_calls=5,
            ),
        )
        client = BusAccessClient.remote(f"http://127.0.0.1:{dep_state['port']}", service_token, desc)
        assert client.invoke(
            call_id="life-1",
            parent_execution_id="par-life-1",
            delegation_token=tok,
            remaining_deadline_ms=5000,
            params=fix["params"],
        ).completeness == "complete"

        # 2. Prepare unapproved candidate v0.3.0 bundle -> upgrade MUST freeze tools & refuse silent downgrade
        cand_dir = tmp_path / "candidate-v0.3.0"
        shutil.copytree(built_release, cand_dir)
        cand_desc_path = cand_dir / "descriptors/acline-dev-measure-synthetic-v1.json"
        cand_desc = json.loads(cand_desc_path.read_text("utf-8"))
        cand_desc["revision"] = "0.3.0-unverified"
        cand_desc.pop("descriptor_sha256", None)
        cand_desc["descriptor_sha256"] = _canonical_sha256(cand_desc)
        cand_desc_path.write_text(json.dumps(cand_desc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        manifest_path = cand_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text("utf-8"))
        manifest["bundle_id"] = "bus-access-p10-v0.3.0"
        manifest["operation_revision"] = "0.3.0-unverified"
        h = hashlib.sha256(cand_desc_path.read_bytes()).hexdigest()
        manifest["files"]["descriptors/acline-dev-measure-synthetic-v1.json"]["sha256"] = h
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

        upg = subprocess.run(
            [
                *lifecycle, "upgrade",
                "--bundle", str(cand_dir),
                "--state", str(state_dir),
                "--matrix", str(built_release / "compatibility-matrix.json"),
                "--affected-tools", "akg.acline_loss",
                "--sdk-version", "site-sdk-9.9",
            ],
            capture_output=True,
            text=True,
        )
        assert upg.returncode == 2
        upg_out = json.loads(upg.stdout)
        assert upg_out["ok"] is False
        assert upg_out["status"] == "frozen_incompatible"
        assert upg_out["frozen_tools"] == ["akg.acline_loss"]
        assert upg_out["pid"] == orig_pid

        # 3. Verified rollback to approved v0.2.0 clears freeze and restores live service
        rb = subprocess.run(
            [
                *lifecycle, "rollback",
                "--state", str(state_dir),
                "--bundle", str(built_release),
                "--matrix", str(built_release / "compatibility-matrix.json"),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        rb_state = json.loads(rb.stdout)
        assert rb_state["status"] == "rolled_back"
        assert rb_state["frozen_tools"] == []
        assert rb_state["active_bundle_id"] == "bus-access-p10-v0.2.0"

        client_rb = BusAccessClient.remote(f"http://127.0.0.1:{rb_state['port']}", service_token, desc)
        assert client_rb.fetch_capabilities()["descriptor_sha256"] == desc.descriptor_sha256
        assert client_rb.invoke(
            call_id="life-rb",
            parent_execution_id="par-life-1",
            delegation_token=tok,
            remaining_deadline_ms=5000,
            params=fix["params"],
        ).completeness == "complete"
    finally:
        subprocess.run([*lifecycle, "stop", "--state", str(state_dir)], check=True, capture_output=True)
        st = json.loads(
            subprocess.run([*lifecycle, "status", "--state", str(state_dir)], check=True, capture_output=True, text=True).stdout
        )
        assert st["alive"] is False
