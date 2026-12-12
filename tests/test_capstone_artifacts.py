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
