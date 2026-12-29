"""The two release CLIs must stop before installing packages, building images or publishing."""
import subprocess
import sys

import pytest

from data_gateway.release_manifest import require_checked_code, verify_build
from scripts import build_container_package as container, prepare_integration_release as integration


@pytest.mark.parametrize("kind", ["integration", "container"])
def test_failed_gate_reaches_neither_installer_nor_docker(kind, monkeypatch, tmp_path):
    target = tmp_path / "release"
    seen = []

    def fail(cmd, **kwargs):
        assert cmd == ["make", "--no-print-directory", "check-gateway-release"]
        assert "MAKEFLAGS" not in kwargs["env"] and kwargs["check"]
        seen.append(cmd)
        raise subprocess.CalledProcessError(2, cmd)

    monkeypatch.setenv("MAKEFLAGS", "-n")
    monkeypatch.setattr(subprocess, "run", fail)
    cli = integration if kind == "integration" else container
    args = ["--offline-only", str(target)] if kind == "integration" else ["--output-dir", str(target)]
    monkeypatch.setattr(sys, "argv", ["build", *args])
    with pytest.raises(subprocess.CalledProcessError):
        cli.main()
    assert len(seen) == 1 and not target.exists()


def test_verified_files_must_cover_unchanged_code(tmp_path, monkeypatch):
    source = tmp_path / "code.py"
    source.write_text("initial")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: None)
    hashes = verify_build(tmp_path, lambda: [source])
    require_checked_code(hashes, {"files_sha256": hashes})
    with pytest.raises(ValueError, match="differs"):
        require_checked_code(hashes, {"files_sha256": {**hashes, "other.py": "new"}})
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: source.write_text("changed"))
    with pytest.raises(ValueError, match="changed"):
        verify_build(tmp_path, lambda: [source])


def test_real_make_failure_propagates_even_under_preview_flags(tmp_path, monkeypatch):
    target = tmp_path / "Makefile"
    target.write_text("check-gateway-release:\n\t@exit 13\n")
    monkeypatch.setenv("MAKEFLAGS", "-n -i")
    with pytest.raises(subprocess.CalledProcessError):
        verify_build(tmp_path, lambda: [target])


@pytest.mark.parametrize("name", ["Makefile", "tools/gateway_verification/Guard.tla", "tests/test_guard.py"])
def test_gate_rejects_changes_to_verifier_even_if_packaged_code_is_identical(tmp_path, monkeypatch, name):
    source = tmp_path / "code.py"
    source.write_text("stable")
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("old")
    monkeypatch.setattr(subprocess, "run", lambda *args, **kwargs: path.write_text("new"))
    with pytest.raises(ValueError, match="changed"):
        verify_build(tmp_path, lambda: [source])


def test_resolve_lean_prefers_explicit_then_pinned_over_path_proxy(tmp_path):
    from tools.gateway_verification.check import resolve_lean

    pinned = tmp_path / "lean-4.36.0"
    which = lambda _name: "/usr/local/bin/elan-lean"
    assert resolve_lean({"LEAN4": "/custom/lean"}, pinned=pinned, which=which) == "/custom/lean"
    assert resolve_lean({}, pinned=pinned, which=which) == "/usr/local/bin/elan-lean"
    assert resolve_lean({}, pinned=pinned, which=lambda _name: None) == str(pinned)
    pinned.write_text("")
    assert resolve_lean({}, pinned=pinned, which=which) == str(pinned)
