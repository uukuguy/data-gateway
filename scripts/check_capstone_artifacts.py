"""Resume a topology ZIP with Capstone over isolated HTTP and changing grants."""

import argparse
import asyncio
import base64
from contextlib import closing
from datetime import datetime, timezone, timedelta
import hashlib
import io
import json
import os
from pathlib import Path
from secrets import token_hex
import sqlite3
from tempfile import TemporaryDirectory
from zipfile import ZipFile

import pytest

from data_gateway.http_middleware import BearerMiddleware
from data_gateway.server import create_server
from data_gateway.service import Gateway
from scripts.check_capstone_coverage_grants import (
    PROVIDER,
    binding,
    check_denial,
    tool_key,
)
from scripts.check_capstone_months import serve
from scripts.check_capstone_native_grants import write_grants

ROOT = Path(__file__).resolve().parents[1]
JOB = "get_network_model_job"
META = "get_network_model_artifact"
READ = "read_network_model_artifact"
BUILD = "build_network_model"
SIZE = 4096


def fixture(root):
    path = root / "source.sqlite"
    with closing(sqlite3.connect(path)) as db, db:
        db.executescript((ROOT / "tests/fixtures/two_station_grid.sql").read_text())
    config = root / "config/gateway.database.sqlite.json"
    config.parent.mkdir()
    config.write_text(
        json.dumps(
            dict(
                data_backend="database",
                database=dict(
                    driver="sqlite",
                    schemas=["main"],
                    source_id="fixture",
                    data_path=str(path),
                    metadata_path=str(path),
                ),
                network_models=dict(
                    schema_name="main",
                    cache_path="models",
                    rules_path=str(ROOT / "config/business/model-selection.json"),
                ),
            )
        )
    )
    return Gateway.from_file(config)


async def call(client, catalog, name, **args):
    reply = await client.call(tool_key(catalog, name), args, catalog)
    assert not reply.get("isError")
    packet = reply["structuredContent"]
    if name == META:
        assert (
            packet["status"] == "partial"
            and packet["gaps"][0]["reason"] == "model_not_calculation_ready"
        )
        assert not packet["data"]["quality"]["power_flow_ready"]
    else:
        assert packet["status"] == "ok", (
            name,
            packet["status"],
            [g["reason"] for g in packet["gaps"]],
        )
    return packet["data"]


async def build(client, catalog, refresh=False):
    job = await call(
        client,
        catalog,
        BUILD,
        scope_id="north",
        target_format="pandapower",
        purpose="topology",
        refresh_source=refresh,
    )
    ref = job["job_ref"]
    async with asyncio.timeout(90):
        while job["state"] in ("queued", "running"):
            await asyncio.sleep(job["poll_after_seconds"])
            job = await call(client, catalog, JOB, job_ref=ref)
    assert job["job_ref"] == ref and job["state"] == "succeeded"
    meta = await call(client, catalog, META, artifact_ref=job["artifact_ref"])
    assert meta["artifact_ref"] == job["artifact_ref"]
    assert (
        meta["transport"]["tool"] == READ
        and meta["transport"]["max_chunk_bytes"] >= SIZE
    )
    return job, meta


def append_chunk(buffer, meta, chunk):
    assert chunk["artifact_ref"] == meta["artifact_ref"]
    assert chunk["total_bytes"] == meta["bytes"] and chunk["sha256"] == meta["sha256"]
    assert chunk["offset"] == len(buffer)
    raw = base64.b64decode(chunk["base64"], validate=True)
    assert len(raw) == chunk["bytes"] and 0 < len(raw) <= SIZE
    stop = len(buffer) + len(raw)
    assert stop <= meta["bytes"]
    assert chunk["next_offset"] == (stop if stop < meta["bytes"] else None)
    buffer.extend(raw)


def finish(buffer, meta):
    assert (
        len(buffer) == meta["bytes"]
        and hashlib.sha256(buffer).hexdigest() == meta["sha256"]
    )
    with ZipFile(io.BytesIO(buffer)) as z:
        assert z.testzip() is None and set(meta["files"]) <= set(z.namelist())
        return json.loads(z.read("source-model.json"))


async def download(client, catalog, meta, buffer):
    chunks = 0
    while len(buffer) < meta["bytes"]:
        part = await call(
            client,
            catalog,
            READ,
            artifact_ref=meta["artifact_ref"],
            expected_sha256=meta["sha256"],
            offset=len(buffer),
            length=SIZE,
        )
        append_chunk(buffer, meta, part)
        chunks += 1
    return finish(buffer, meta), chunks


async def stage(client, catalog, meta, workspace, revoke=None, *, corrupt=False):
    from capstone_agent.gateway_model_artifact import (
        GatewayModelArtifactBroker,
        ModelArtifactError,
        install_binding,
    )

    workspace.mkdir(mode=0o700)
    install_binding(workspace, "test-task", "test-attempt")
    received = []

    async def invoke(name, args):
        assert name in (META, READ)
        reply = await client.call(tool_key(catalog, name), args, catalog)
        assert not reply.get("isError")
        if name == READ:
            received.append(args["offset"])
            if corrupt and len(received) == 2:
                data = reply["structuredContent"]["data"]
                raw = bytearray(base64.b64decode(data["base64"], validate=True))
                raw[0] ^= 1
                data["base64"] = base64.b64encode(raw).decode()
            if revoke and len(received) == 1:
                revoke()
        return reply["structuredContent"]

    broker = GatewayModelArtifactBroker(invoke, chunk_bytes=SIZE)
    expiry = (datetime.now(timezone.utc) + timedelta(minutes=5)).isoformat()
    transfer = broker.stage(
        meta["artifact_ref"], workspace, "test-task", "test-attempt", expires_at=expiry
    )
    if revoke or corrupt:
        code = "model_artifact_transfer_failed" if revoke else "model_artifact_invalid"
        with pytest.raises(ModelArtifactError, match=code):
            await transfer
        assert received == ([0] if revoke else list(range(0, meta["bytes"], SIZE)))
        assert not any(p.is_file() for p in (workspace / "inputs").rglob("*"))
        return
    result = await transfer
    assert received == list(range(0, meta["bytes"], SIZE))
    assert (
        result["bundle_sha256"] == meta["sha256"]
        and result["bundle_bytes"] == meta["bytes"]
    )
    assert result["model_revision"] == meta["baseline"]["model_revision"]
    assert result["map_sha256"] == meta["element_map"]["sha256"]
    assert (
        result["status"] == "partial" and result["quality"]["power_flow_ready"] is False
    )
    assert result["input_ref"].startswith("input:sha256:")
    assert result["receipt_ref"].startswith("input-transfer:sha256:")
    return result


def verify_source(model, meta, expected):
    assert model["artifact_ref"] == meta["artifact_ref"]
    assert model["baseline"]["model_revision"] == meta["baseline"]["model_revision"]
    (line,) = model["source_records"]["lines"]
    assert line["ID"] == "l" and str(line["LENGTH"]) == expected


async def check_lifetime(client, view, archive, job, meta):
    manifest = archive.with_suffix(".artifact.json")
    ref = meta["artifact_ref"]
    for reason in ("model_artifact_expired", "model_artifact_unavailable"):
        if reason == "model_artifact_expired":
            stored = json.loads(manifest.read_text())
            stored["expires_at"] = 0
            manifest.write_text(json.dumps(stored))
        else:
            manifest.unlink()
            archive.unlink()
        history = await call(client, view, JOB, job_ref=job["job_ref"])
        assert history["state"] == "succeeded" and history["artifact_ref"] == ref
        for name, extra in (
            (META, {}),
            (READ, dict(offset=SIZE, length=SIZE, expected_sha256=meta["sha256"])),
        ):
            reply = await client.call(
                tool_key(view, name), dict(artifact_ref=ref, **extra), view
            )
            packet = reply["structuredContent"]
            assert packet["status"] == "error" and not packet.get("data")
            assert packet["gaps"][0]["reason"] == reason
            assert str(archive.parent) not in json.dumps(reply)
        job, meta = await build(client, view)
        assert not job["cache_hit"] and meta["artifact_ref"] == ref
        payload, _ = await download(client, view, meta, bytearray())
        verify_source(payload, meta, "19")


async def exercise(root, adapter, gateway, patch):
    token = token_hex(24)

    def grant(allowed):
        write_grants(
            root, {token: dict(providers=[PROVIDER if allowed else "unrelated"])}
        )

    grant(True)
    server = create_server(gateway)
    runtime = server.toolset_runtime
    dispatched = []
    original = runtime.call

    async def record(name, *args, **kwargs):
        dispatched.append(name)
        return await original(name, *args, **kwargs)

    patch.setattr(runtime, "call", record)
    app = BearerMiddleware(server.streamable_http_app(), token_hex(24))
    async with serve(root, app, adapter) as make:
        first = make("first.json", token)
        view = await first.prepare()
        discovery = await call(first, view, "discover_network_models")
        assert any(x["scope_id"] == "north" for x in discovery["scopes"])
        job, meta = await build(first, view)
        buffer = bytearray()
        ref = meta["artifact_ref"]
        part = await call(
            first,
            view,
            READ,
            artifact_ref=ref,
            expected_sha256=meta["sha256"],
            offset=0,
            length=SIZE,
        )
        append_chunk(buffer, meta, part)
        assert part["next_offset"]
        with closing(sqlite3.connect(root / "source.sqlite")) as db, db:
            assert (
                db.execute(
                    "UPDATE SG_DEV_ACLINE_B SET LENGTH='19' WHERE ID='l'"
                ).rowcount
                == 1
            )
        newjob, new = await build(first, view, refresh=True)
        assert newjob["job_ref"] != job["job_ref"] and new["artifact_ref"] != ref
        assert new["baseline"]["model_revision"] != meta["baseline"]["model_revision"]
        assert new["sha256"] != meta["sha256"]
        reader = make("reader.json", token)
        catalog = await reader.prepare()
        assert (await call(reader, catalog, JOB, job_ref=job["job_ref"]))[
            "artifact_ref"
        ] == ref
        assert await call(reader, catalog, META, artifact_ref=ref) == meta
        probes = [
            (JOB, dict(job_ref=job["job_ref"])),
            (META, dict(artifact_ref=ref)),
            (
                READ,
                dict(
                    artifact_ref=ref,
                    expected_sha256=meta["sha256"],
                    offset=len(buffer),
                    length=SIZE,
                ),
            ),
        ]
        async with reader.connect() as connection:
            await stage(
                reader, catalog, meta, root / "interrupted", lambda: grant(False)
            )
            limited = await reader.prepare()
            assert not {JOB, META, READ, BUILD} & {
                x["name"] for x in limited["tools"].values()
            }
            before = len(dispatched)
            for name, args in probes:
                with pytest.raises(
                    adapter.GatewayError, match="^gateway_publication_changed$"
                ):
                    await call(reader, catalog, name, **args)
                for bound in (True, False):
                    denied = await connection.session.call_tool(
                        name,
                        arguments=args,
                        meta=binding(catalog, name) if bound else None,
                    )
                    check_denial(
                        denied, [ref, meta["sha256"], part["base64"]], bound=bound
                    )
            assert len(dispatched) == before
            grant(True)
        restored = await reader.prepare()
        assert await call(reader, restored, META, artifact_ref=ref) == meta
        old_model, tail = await download(reader, restored, meta, buffer)
        new_model, count = await download(reader, restored, new, bytearray())
        verify_source(old_model, meta, "12")
        verify_source(new_model, new, "19")
        old_input = await stage(reader, restored, meta, root / "old")
        new_input = await stage(reader, restored, new, root / "new")
        assert old_input["input_ref"] != new_input["input_ref"]
        assert old_input["receipt_ref"] != new_input["receipt_ref"]
        (archive,) = root.rglob(new["artifact_ref"] + ".zip")
        await stage(reader, restored, new, root / "changed-transfer", corrupt=True)
        previous = new
        stale_checks = 0
        for fault in ("truncated", "same_size"):
            if fault == "truncated":
                with archive.open("r+b") as f:
                    f.truncate(SIZE)
            else:
                saved = archive.stat()
                with archive.open("r+b") as f:
                    first_byte = f.read(1)
                    f.seek(0)
                    f.write(bytes([first_byte[0] ^ 1]))
                os.utime(archive, ns=(saved.st_atime_ns, saved.st_mtime_ns))
                assert archive.stat().st_size == saved.st_size
            for name, extra in [(READ, dict(offset=SIZE, length=SIZE)), (META, {})]:
                reply = await reader.call(
                    tool_key(restored, name),
                    dict(artifact_ref=new["artifact_ref"], **extra),
                    restored,
                )
                packet = reply["structuredContent"]
                assert packet["status"] == "error" and not packet.get("data")
                assert packet["gaps"][0]["reason"] == "model_artifact_invalid"
            rebuilt_job, rebuilt = await build(reader, restored)
            assert (
                rebuilt_job["job_ref"] == newjob["job_ref"]
                and not rebuilt_job["cache_hit"]
            )
            assert rebuilt["artifact_ref"] == new["artifact_ref"]
            assert (
                rebuilt["baseline"]["model_revision"]
                == new["baseline"]["model_revision"]
            )
            if previous["sha256"] != rebuilt["sha256"]:
                stale = await reader.call(
                    tool_key(restored, READ),
                    dict(
                        artifact_ref=previous["artifact_ref"],
                        offset=SIZE,
                        length=SIZE,
                        expected_sha256=previous["sha256"],
                    ),
                    restored,
                )
                packet = stale["structuredContent"]
                assert packet["status"] == "error" and not packet.get("data")
                assert packet["gaps"][0]["reason"] == "model_artifact_changed"
                assert rebuilt["sha256"] not in json.dumps(stale)
                stale_checks += 1
            previous = rebuilt
            replacement, _ = await download(reader, restored, rebuilt, bytearray())
            verify_source(replacement, rebuilt, "19")
        assert stale_checks > 0
        cached, confirmed = await build(reader, restored)
        assert cached["cache_hit"] and confirmed == rebuilt
        await check_lifetime(reader, restored, archive, cached, confirmed)
        return dict(
            scope="synthetic_topology",
            language_model_called=False,
            old_chunks=tail + 1,
            new_chunks=count,
            old_job_resolved_after_reconnect=True,
            source_revision_changed=True,
            historical_bytes_resumed=True,
            archive_hashes_verified=6,
            pinned_downloads_verified=6,
            history_survived_expiry_and_removal=True,
            expired_and_unavailable_rejections=4,
            lifetime_rebuilds_verified=2,
            stale_resume_rejections=stale_checks,
            unpinned_broker_verified=True,
            same_length_corruption_rejected=True,
            rebuilt_cache_hit_verified=True,
            changed_transfer_published=False,
            truncated_archive_rejected=True,
            rebuilt_from_zero=True,
            same_reference_after_rebuild=rebuilt["artifact_ref"] == new["artifact_ref"],
            digest_changed_after_rebuild=rebuilt["sha256"] != new["sha256"],
            denied_tools=[name for name, _ in probes],
            denied_business_dispatches=0,
            interrupted_transfer_published=False,
            capstone_input_receipts_verified=2,
            power_flow_ready=False,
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
        gateway = fixture(root)
        try:
            return await exercise(root, data_gateway_mcp, gateway, patch)
        finally:
            if gateway.network_models:
                gateway.network_models.executor.shutdown(wait=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--capstone-root", type=Path, default=Path("../capstone"))
    args = parser.parse_args()
    if not __debug__:
        parser.error("Enable assertions for acceptance")
    print(json.dumps(asyncio.run(run(args.capstone_root)), indent=2))
