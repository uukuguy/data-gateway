"""Client and server checks for interrupted network artifact reads."""

import base64
import hashlib
import json
import time

import pytest

from data_gateway.network_models import NetworkModels
from data_gateway.source_errors import SourceError
from scripts.check_capstone_artifacts import append_chunk, finish


@pytest.fixture
def bundle(tmp_path):
    service = NetworkModels(None, tmp_path / "models", tmp_path / "unused")
    payload = b"abcdefgh"
    ref = "a" * 64
    meta = dict(
        artifact_ref=ref,
        bytes=len(payload),
        sha256=hashlib.sha256(payload).hexdigest(),
        expires_at=time.time() + 60,
    )
    path = service.root / (ref + ".artifact.json")
    path.write_text(json.dumps(meta))
    archive = service.root / (ref + ".zip")
    archive.write_bytes(payload)
    try:
        yield service, meta, path, archive
    finally:
        service.close()


@pytest.mark.parametrize(
    "fault", ["truncate", "extend", "ref", "digest", "size", "broken_json"]
)
def test_reject_unusable_manifest_or_length_before_resuming(bundle, fault):
    service, meta, path, archive = bundle
    ref = meta["artifact_ref"]
    first = service.read(ref, 0, 4)
    assert first["next_offset"] == 4
    if fault == "truncate":
        archive.write_bytes(archive.read_bytes()[:4])
    elif fault == "extend":
        archive.write_bytes(archive.read_bytes() + b"x")
    elif fault == "broken_json":
        path.write_text("{")
    else:
        fields = {
            "ref": dict(artifact_ref="b" * 64),
            "digest": dict(sha256=""),
            "size": dict(bytes=8.0),
        }
        path.write_text(json.dumps(dict(meta, **fields[fault])))
    for operation in (lambda: service.read(ref, 4, 4), lambda: service.artifact(ref)):
        with pytest.raises(SourceError) as caught:
            operation()
        assert caught.value.reason == "model_artifact_invalid"


@pytest.mark.parametrize(
    "field,bad",
    [
        ("artifact_ref", "b" * 64),
        ("offset", 2),
        ("total_bytes", 7),
        ("bytes", 1),
        ("next_offset", 4),
        ("sha256", "b" * 64),
    ],
)
def test_mixed_chunk_never_advances_buffer(bundle, field, bad):
    service, meta, _, _ = bundle
    buf = bytearray(b"abcd")
    tail = service.read(meta["artifact_ref"], 4, 4)
    tail[field] = bad
    with pytest.raises(AssertionError):
        append_chunk(buf, meta, tail)
    assert buf == b"abcd"


def test_final_digest_required_even_if_chunk_length_matches(bundle):
    service, meta, _, _ = bundle
    part = service.read(meta["artifact_ref"])
    part["base64"] = base64.b64encode(b"aaaaaaaa").decode()
    buffer = bytearray()
    append_chunk(buffer, meta, part)
    with pytest.raises(AssertionError):
        finish(buffer, meta)


def test_no_cross_directory_pairing(bundle):
    service, meta, _, archive = bundle
    sibling = service.root.parent / "alternate"
    sibling.mkdir()
    archive.rename(sibling / archive.name)
    with pytest.raises(SourceError, match="inconsistent"):
        service.read(meta["artifact_ref"])


def test_short_read_after_size_check_cannot_repeat_offset(bundle, monkeypatch):
    service, meta, _, archive = bundle
    package = service._package

    def truncate_after_check(ref):
        result = package(ref)
        archive.write_bytes(b"abcd")
        return result

    monkeypatch.setattr(service, "_package", truncate_after_check)
    with pytest.raises(SourceError, match="inconsistent"):
        service.read(meta["artifact_ref"], 4, 4)


def test_eof_is_only_empty_chunk(bundle):
    service, meta, _, _ = bundle
    chunk = service.read(meta["artifact_ref"], meta["bytes"])
    assert chunk["bytes"] == 0 and chunk["next_offset"] is None


@pytest.mark.parametrize("fault", ["overwrite", "replace", "digest"])
def test_same_size_change_cannot_reuse_verified_hash(bundle, fault):
    import os

    service, meta, path, archive = bundle
    ref = meta["artifact_ref"]
    assert service.read(ref, 0, 4)["next_offset"] == 4
    saved = archive.stat()
    if fault == "digest":
        path.write_text(json.dumps(dict(meta, sha256="0" * 64)))
    else:
        target = archive if fault == "overwrite" else archive.with_suffix(".tmp")
        target.write_bytes(b"Xbcdefgh")
        os.utime(target, ns=(saved.st_atime_ns, saved.st_mtime_ns))
        if fault == "replace":
            target.replace(archive)
    for operation in (lambda: service.read(ref, 4, 4), lambda: service.artifact(ref)):
        with pytest.raises(SourceError) as caught:
            operation()
        assert caught.value.reason == "model_artifact_invalid"


def test_hash_once_for_unchanged_manifest_and_chunks(bundle, monkeypatch):
    service, meta, _, archive = bundle
    ref = meta["artifact_ref"]
    calls = []
    original = hashlib.file_digest

    def counted(file, algorithm):
        calls.append(algorithm)
        return original(file, algorithm)

    monkeypatch.setattr(hashlib, "file_digest", counted)
    assert service.artifact(ref) == meta
    for i in range(8):
        service.read(ref, i, 1)
    assert calls == ["sha256"]
    replacement = archive.with_suffix(".tmp")
    replacement.write_bytes(archive.read_bytes())
    replacement.replace(archive)
    assert service.artifact(ref) == meta
    assert calls == ["sha256", "sha256"]


def test_file_replaced_during_verification_is_not_served(bundle, monkeypatch):
    service, meta, _, archive = bundle
    original = hashlib.file_digest

    def swap(file, algorithm):
        result = original(file, algorithm)
        replacement = archive.with_suffix(".tmp")
        replacement.write_bytes(b"Xbcdefgh")
        replacement.replace(archive)
        return result

    monkeypatch.setattr(hashlib, "file_digest", swap)
    with pytest.raises(SourceError, match="inconsistent"):
        service.read(meta["artifact_ref"])


def test_replacement_does_not_evict_unrelated_history(bundle):
    service, meta, _, archive = bundle
    other_ref = "b" * 64
    other = service.root / (other_ref + ".zip")
    other.write_bytes(archive.read_bytes())
    other.with_suffix(".artifact.json").write_text(
        json.dumps(dict(meta, artifact_ref=other_ref))
    )
    service.max_bytes = meta["bytes"] * 2
    service.artifact(meta["artifact_ref"])
    service._prune(meta["bytes"], replacing=archive)
    assert service.artifact(other_ref)["artifact_ref"] == other_ref
    assert archive.exists()


def test_expiry_during_digest_prevents_publication(bundle, monkeypatch):
    service, meta, _, _ = bundle
    original = hashlib.file_digest

    def slow_digest(file, algorithm):
        result = original(file, algorithm)
        monkeypatch.setattr(time, "time", lambda: meta["expires_at"])
        return result

    monkeypatch.setattr(hashlib, "file_digest", slow_digest)
    with pytest.raises(SourceError, match="expired") as error:
        service.read(meta["artifact_ref"])
    assert error.value.reason == "model_artifact_expired"
    assert not service._verified_archives


@pytest.mark.parametrize("offset", [0, 4, 8, 99])
def test_same_reference_rebuild_rejects_old_digest_before_read(
    bundle, offset, monkeypatch
):
    service, meta, path, archive = bundle
    ref, original = meta["artifact_ref"], meta["sha256"]
    assert service.read(ref, 0, 4, expected_sha256=original)["next_offset"] == 4
    replacement = b"12345678"
    digest = hashlib.sha256(replacement).hexdigest()
    archive.write_bytes(replacement)
    path.write_text(json.dumps(dict(meta, sha256=digest)))
    with monkeypatch.context() as patch:
        patch.setattr(
            hashlib,
            "file_digest",
            lambda *args: pytest.fail("stale request scanned ZIP"),
        )
        with pytest.raises(SourceError) as caught:
            service.read(ref, offset, 4, expected_sha256=original)
    assert caught.value.reason == "model_artifact_changed"
    assert digest not in str(caught.value)
    part = service.read(ref, 4, 4, expected_sha256=digest)
    assert base64.b64decode(part["base64"]) == replacement[4:]
    assert service.read(ref, 4, 4) == part


@pytest.mark.parametrize("pin", ["", "x" * 64, "a" * 63, "A" * 64, "a" * 65, True, 0])
def test_invalid_digest_never_disables_pin(bundle, pin):
    service, meta, _, _ = bundle
    with pytest.raises(ValueError, match="expected_sha256"):
        service.read(meta["artifact_ref"], expected_sha256=pin)


def test_manifest_pin_is_discoverable_and_optional(tmp_path):
    from data_gateway.progressive_discovery import Snapshot
    from data_gateway.registered_contracts import RegisteredContracts
    from data_gateway.toolset_management import ToolsetManagement
    from scripts.check_capstone_artifacts import JOB, META, READ, fixture

    gateway = fixture(tmp_path)
    try:
        manager = ToolsetManagement(gateway, tmp_path / "state")
        service = RegisteredContracts(manager.runtime, [])
        snap = Snapshot(service, {"instance_id": "fixture"}, "test")
        entries = {e["name"]: e for e in snap.entries.values()}
        for name in (META, READ, JOB):
            row = entries[name]
            purpose = row["capability"]["semantics"]["purpose"]
            assert purpose == snap.bodies[row["tool_key"]]["complete"]["description"]
            if name == JOB:
                assert "历史成功不保证包仍可下载" in purpose
            else:
                assert "model_artifact_expired" in purpose
                assert "model_artifact_unavailable" in purpose
        entry = entries[READ]
        sections = snap.bodies[entry["tool_key"]]
        complete = sections["complete"]
        schema = complete["input_schema"]
        assert "expected_sha256" in schema["properties"]
        assert "expected_sha256" not in schema.get("required", [])
        candidates = complete["input_bindings"]["expected_sha256"]["candidates"]
        assert any(c["tool"] == META and c["output_path"] == "data.sha256" for c in candidates)
        hint = complete["usage"]["resume"]
        assert "model_artifact_changed" in hint and "expected_sha256" in hint
        assert hint in entry["capability"]["semantics"]["purpose"]
        classic = service.describe(tool_name=READ, section="usage", expected_revision=service.revision)
        assert classic["usage"] == sections["usage"]["usage"] == complete["usage"]
    finally:
        gateway.network_models.close()


@pytest.mark.parametrize("operation", ["artifact", "read"])
@pytest.mark.parametrize("missing", ["manifest", "archive", "both", "expired"])
def test_package_lifetime_errors_are_actionable(bundle, operation, missing):
    service, meta, path, archive = bundle
    ref = meta["artifact_ref"]
    service.artifact(ref)
    if missing == "expired":
        path.write_text(json.dumps(dict(meta, expires_at=0)))
        reason = "model_artifact_expired"
    else:
        if missing in ("manifest", "both"):
            path.unlink()
        if missing in ("archive", "both"):
            archive.unlink()
        reason = "model_artifact_unavailable"
    with pytest.raises(SourceError) as error:
        getattr(service, operation)(ref)
    assert error.value.reason == reason
    assert "rebuild" in str(error.value) and str(path.parent) not in str(error.value)


@pytest.mark.parametrize("missing", ["manifest", "archive"])
def test_eviction_during_digest_returns_no_chunk(bundle, monkeypatch, missing):
    service, meta, path, archive = bundle
    original = hashlib.file_digest

    def evict(file, algorithm):
        result = original(file, algorithm)
        (archive if missing == "archive" else path).unlink()
        return result

    monkeypatch.setattr(hashlib, "file_digest", evict)
    with pytest.raises(SourceError) as error:
        service.read(meta["artifact_ref"], offset=4)
    assert error.value.reason == "model_artifact_unavailable"
    assert not service._verified_archives
