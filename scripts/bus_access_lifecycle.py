#!/usr/bin/env python3
"""Managed process lifecycle (deploy, upgrade with freeze, rollback, status, stop) for BusAccessServer."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

from data_gateway.atomic_files import atomic_write_json, atomic_write_text
from data_gateway.bus_access_delegation import (
    load_compatibility_matrix,
    select_rollback_bundle,
    verify_bundle_compatibility,
)


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _verify_bundle_manifest(bundle_dir: Path) -> dict:
    manifest_path = bundle_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError(f"Missing manifest.json in {bundle_dir}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for rel, meta in (manifest.get("files") or {}).items():
        target = bundle_dir / rel
        if not target.is_file():
            raise ValueError(f"Missing manifest artifact: {rel}")
        actual = _sha256_file(target)
        if actual != meta["sha256"]:
            raise ValueError(f"Checksum mismatch for {rel}: expected={meta['sha256']} actual={actual}")
    return manifest


def _bundle_candidate_spec(bundle_dir: Path, manifest: dict, sdk_version: str, affected_tools: list[str]) -> dict:
    desc_files = sorted((bundle_dir / "descriptors").glob("*.json"))
    desc = None
    for p in desc_files:
        if not p.name.endswith(".schema.json"):
            desc = json.loads(p.read_text(encoding="utf-8"))
            break
    if desc is None:
        raise ValueError(f"No operation descriptor found in {bundle_dir / 'descriptors'}")
    version = manifest.get("version", "0.0.0")
    return {
        "operation_id": desc["operation_id"],
        "operation_revision": desc["revision"],
        "descriptor_sha256": desc["descriptor_sha256"],
        "client_python_version": manifest.get("client_python_version", version),
        "client_java_version": manifest.get("client_java_version", version),
        "service_java_version": manifest.get("service_java_version", version),
        "sdk_version": sdk_version,
        "affected_tools": affected_tools,
        "_descriptor": desc,
    }


def _pid_alive(pid: int | None) -> bool:
    if not pid or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _stop_pid(pid: int | None) -> None:
    if not _pid_alive(pid):
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return
    deadline = time.time() + 5.0
    while time.time() < deadline:
        if not _pid_alive(pid):
            return
        time.sleep(0.05)
    try:
        os.kill(pid, signal.SIGKILL)
    except OSError:
        pass


def _swap_current_symlink(state_dir: Path, bundle_dir: Path) -> None:
    link = state_dir / "current"
    tmp_link = state_dir / f".current.{os.getpid()}.tmp"
    if tmp_link.exists() or tmp_link.is_symlink():
        tmp_link.unlink()
    tmp_link.symlink_to(bundle_dir.resolve())
    os.replace(tmp_link, link)


def _start_process(
    *,
    bundle_dir: Path,
    state_dir: Path,
    mode: str,
    bind: str,
    port: int,
    service_token: str,
    admin_token: str,
    delegation_secret: str,
    policy_file: str | None,
    max_concurrency: int,
    expected_desc_sha: str,
) -> tuple[int, int]:
    service_jars = sorted((bundle_dir / "artifacts").glob("bus-access-service-*.jar"))
    if not service_jars:
        raise ValueError(f"Missing bus-access-service JAR in {bundle_dir / 'artifacts'}")
    desc_path = next(p for p in sorted((bundle_dir / "descriptors").glob("*.json")) if not p.name.endswith(".schema.json"))

    port_file = state_dir / "server.port"
    port_file.unlink(missing_ok=True)
    log_path = state_dir / "server.log"
    svc_tok_file = state_dir / ".service-token"
    adm_tok_file = state_dir / ".admin-token"
    del_sec_file = state_dir / ".delegation-secret"
    atomic_write_text(svc_tok_file, service_token, mode=0o600)
    atomic_write_text(adm_tok_file, admin_token, mode=0o600)
    atomic_write_text(del_sec_file, delegation_secret, mode=0o600)

    cmd = [
        "java",
        "-jar",
        str(service_jars[0]),
        "--bind", bind,
        "--port", str(port),
        "--port-file", str(port_file),
        "--mode", mode,
        "--descriptor", str(desc_path),
        "--fixtures", str(bundle_dir / "fixtures/acline-dev-measure-synthetic-v1"),
        "--service-token-file", str(svc_tok_file),
        "--admin-token-file", str(adm_tok_file),
        "--delegation-secret-file", str(del_sec_file),
        "--revocation-file", str(state_dir / "revocations.json"),
        "--audit-log", str(state_dir / "audit.jsonl"),
        "--max-concurrency", str(max_concurrency),
    ]
    if policy_file:
        cmd.extend(["--policy-file", policy_file])

    with log_path.open("ab") as log_handle:
        proc = subprocess.Popen(
            cmd,
            cwd=str(state_dir),
            stdout=log_handle,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    deadline = time.time() + 10.0
    while not port_file.exists():
        if proc.poll() is not None:
            raise RuntimeError(f"BusAccessServer exited during startup (code {proc.returncode})")
        if time.time() > deadline:
            _stop_pid(proc.pid)
            raise TimeoutError("Timed out waiting for BusAccessServer port")
        time.sleep(0.05)

    bound_port = int(port_file.read_text(encoding="utf-8").strip())
    base_url = f"http://{bind}:{bound_port}"
    with urllib.request.urlopen(f"{base_url}/v1/health", timeout=5) as resp:
        health = json.loads(resp.read().decode("utf-8"))
        if health.get("status") != "ready" or health.get("descriptor_sha256") != expected_desc_sha:
            _stop_pid(proc.pid)
            raise RuntimeError(f"Health check mismatch: {health}")
    cap_req = urllib.request.Request(f"{base_url}/v1/capabilities", headers={"Authorization": f"Bearer {service_token}"})
    with urllib.request.urlopen(cap_req, timeout=5) as resp:
        caps = json.loads(resp.read().decode("utf-8"))
        if caps.get("descriptor_sha256") != expected_desc_sha:
            _stop_pid(proc.pid)
            raise RuntimeError(f"Capabilities check mismatch: {caps}")
    return proc.pid, bound_port


def _read_state(state_dir: Path) -> dict:
    p = state_dir / "state.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def _write_state(state_dir: Path, state: dict) -> None:
    atomic_write_json(state_dir / "state.json", state, mode=0o600, indent=2, trailing_newline=True, sync_parent=True)


def cmd_deploy(args) -> int:
    bundle_dir = Path(args.bundle).resolve()
    state_dir = Path(args.state).resolve()
    state_dir.mkdir(parents=True, exist_ok=True)
    manifest = _verify_bundle_manifest(bundle_dir)
    matrix_path = Path(args.matrix) if args.matrix else (bundle_dir / "compatibility-matrix.json")
    matrix = load_compatibility_matrix(matrix_path)
    spec = _bundle_candidate_spec(bundle_dir, manifest, args.sdk_version, [])
    check = verify_bundle_compatibility(matrix, spec)
    if not check.ok:
        print(json.dumps({"ok": False, "status": check.status, "reason": check.reason}, ensure_ascii=False))
        return 2

    prior = _read_state(state_dir)
    _stop_pid(prior.get("pid"))
    _swap_current_symlink(state_dir, bundle_dir)
    pid, bound_port = _start_process(
        bundle_dir=bundle_dir,
        state_dir=state_dir,
        mode=args.mode,
        bind=args.bind,
        port=args.port,
        service_token=args.service_token,
        admin_token=args.admin_token,
        delegation_secret=args.delegation_secret,
        policy_file=args.policy_file,
        max_concurrency=args.max_concurrency,
        expected_desc_sha=spec["descriptor_sha256"],
    )
    state = {
        "active_bundle_id": check.bundle_id,
        "active_bundle_dir": str(bundle_dir),
        "previous_bundle_id": prior.get("active_bundle_id"),
        "previous_bundle_dir": prior.get("active_bundle_dir"),
        "descriptor_sha256": spec["descriptor_sha256"],
        "operation_id": spec["operation_id"],
        "operation_revision": spec["operation_revision"],
        "mode": args.mode,
        "bind": args.bind,
        "port": bound_port,
        "pid": pid,
        "frozen_tools": [],
        "sdk_version": args.sdk_version,
        "policy_file": args.policy_file,
        "max_concurrency": args.max_concurrency,
    }
    _write_state(state_dir, state)
    print(json.dumps({"ok": True, "status": "deployed", **state}, ensure_ascii=False))
    return 0


def cmd_upgrade(args) -> int:
    state_dir = Path(args.state).resolve()
    candidate_dir = Path(args.bundle).resolve()
    state = _read_state(state_dir)
    if not state:
        raise ValueError("No active deployment state found; run deploy first")

    affected = [t.strip() for t in (args.affected_tools or "").split(",") if t.strip()]
    manifest = _verify_bundle_manifest(candidate_dir)
    matrix = load_compatibility_matrix(Path(args.matrix))
    spec = _bundle_candidate_spec(candidate_dir, manifest, args.sdk_version, affected)
    check = verify_bundle_compatibility(matrix, spec)
    if not check.ok:
        state["frozen_tools"] = sorted(set(state.get("frozen_tools", [])) | set(check.frozen_tools))
        state["last_rejected_upgrade"] = {
            "candidate_bundle_id": manifest.get("bundle_id"),
            "candidate_dir": str(candidate_dir),
            "operation_revision": spec["operation_revision"],
            "sdk_version": args.sdk_version,
            "reason": check.reason,
        }
        _write_state(state_dir, state)
        print(
            json.dumps(
                {
                    "ok": False,
                    "status": check.status,
                    "frozen_tools": state["frozen_tools"],
                    "active_bundle_id": state.get("active_bundle_id"),
                    "pid": state.get("pid"),
                    "port": state.get("port"),
                    "reason": check.reason,
                },
                ensure_ascii=False,
            )
        )
        return 2

    service_token = (state_dir / ".service-token").read_text(encoding="utf-8")
    admin_token = (state_dir / ".admin-token").read_text(encoding="utf-8")
    delegation_secret = (state_dir / ".delegation-secret").read_text(encoding="utf-8")
    _stop_pid(state.get("pid"))
    _swap_current_symlink(state_dir, candidate_dir)
    pid, bound_port = _start_process(
        bundle_dir=candidate_dir,
        state_dir=state_dir,
        mode=state.get("mode", "mock"),
        bind=state.get("bind", "127.0.0.1"),
        port=args.port if args.port is not None else 0,
        service_token=service_token,
        admin_token=admin_token,
        delegation_secret=delegation_secret,
        policy_file=state.get("policy_file"),
        max_concurrency=int(state.get("max_concurrency", 4)),
        expected_desc_sha=spec["descriptor_sha256"],
    )
    new_state = {
        **state,
        "previous_bundle_id": state.get("active_bundle_id"),
        "previous_bundle_dir": state.get("active_bundle_dir"),
        "active_bundle_id": check.bundle_id,
        "active_bundle_dir": str(candidate_dir),
        "descriptor_sha256": spec["descriptor_sha256"],
        "operation_id": spec["operation_id"],
        "operation_revision": spec["operation_revision"],
        "port": bound_port,
        "pid": pid,
        "frozen_tools": [],
        "sdk_version": args.sdk_version,
    }
    _write_state(state_dir, new_state)
    print(json.dumps({"ok": True, "status": "upgraded", **new_state}, ensure_ascii=False))
    return 0


def cmd_rollback(args) -> int:
    state_dir = Path(args.state).resolve()
    bundle_dir = Path(args.bundle).resolve()
    state = _read_state(state_dir)
    if not state:
        raise ValueError("No deployment state found")
    manifest = _verify_bundle_manifest(bundle_dir)
    matrix = load_compatibility_matrix(Path(args.matrix))
    spec = _bundle_candidate_spec(bundle_dir, manifest, args.sdk_version, [])
    selected = select_rollback_bundle(
        matrix,
        operation_id=spec["operation_id"],
        target_bundle_id=manifest.get("bundle_id"),
    )
    if selected.get("descriptor_sha256") != spec["descriptor_sha256"]:
        raise ValueError("Rollback bundle descriptor_sha256 does not match approved compatibility matrix")

    service_token = (state_dir / ".service-token").read_text(encoding="utf-8")
    admin_token = (state_dir / ".admin-token").read_text(encoding="utf-8")
    delegation_secret = (state_dir / ".delegation-secret").read_text(encoding="utf-8")
    _stop_pid(state.get("pid"))
    _swap_current_symlink(state_dir, bundle_dir)
    pid, bound_port = _start_process(
        bundle_dir=bundle_dir,
        state_dir=state_dir,
        mode=state.get("mode", "mock"),
        bind=state.get("bind", "127.0.0.1"),
        port=args.port if args.port is not None else 0,
        service_token=service_token,
        admin_token=admin_token,
        delegation_secret=delegation_secret,
        policy_file=state.get("policy_file"),
        max_concurrency=int(state.get("max_concurrency", 4)),
        expected_desc_sha=spec["descriptor_sha256"],
    )
    new_state = {
        **state,
        "active_bundle_id": selected["bundle_id"],
        "active_bundle_dir": str(bundle_dir),
        "descriptor_sha256": spec["descriptor_sha256"],
        "operation_id": spec["operation_id"],
        "operation_revision": spec["operation_revision"],
        "port": bound_port,
        "pid": pid,
        "frozen_tools": [],
        "sdk_version": args.sdk_version,
    }
    _write_state(state_dir, new_state)
    print(json.dumps({"ok": True, "status": "rolled_back", **new_state}, ensure_ascii=False))
    return 0


def cmd_status(args) -> int:
    state_dir = Path(args.state).resolve()
    state = _read_state(state_dir)
    alive = _pid_alive(state.get("pid"))
    print(json.dumps({"ok": True, "alive": alive, **state}, ensure_ascii=False))
    return 0


def cmd_stop(args) -> int:
    state_dir = Path(args.state).resolve()
    state = _read_state(state_dir)
    _stop_pid(state.get("pid"))
    if state:
        state["pid"] = None
        _write_state(state_dir, state)
    print(json.dumps({"ok": True, "status": "stopped"}, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Manage BusAccessServer deployment, upgrade freeze, and rollback")
    sub = parser.add_subparsers(dest="command", required=True)

    p_dep = sub.add_parser("deploy")
    p_dep.add_argument("--bundle", required=True)
    p_dep.add_argument("--state", required=True)
    p_dep.add_argument("--matrix")
    p_dep.add_argument("--mode", choices=("mock", "sdk"), default="mock")
    p_dep.add_argument("--bind", default="127.0.0.1")
    p_dep.add_argument("--port", type=int, default=0)
    p_dep.add_argument("--service-token", required=True)
    p_dep.add_argument("--admin-token", required=True)
    p_dep.add_argument("--delegation-secret", required=True)
    p_dep.add_argument("--policy-file")
    p_dep.add_argument("--max-concurrency", type=int, default=4)
    p_dep.add_argument("--sdk-version", default="synthetic_only")

    p_upg = sub.add_parser("upgrade")
    p_upg.add_argument("--bundle", required=True)
    p_upg.add_argument("--state", required=True)
    p_upg.add_argument("--matrix", required=True)
    p_upg.add_argument("--affected-tools", default="")
    p_upg.add_argument("--sdk-version", default="synthetic_only")
    p_upg.add_argument("--port", type=int)

    p_rb = sub.add_parser("rollback")
    p_rb.add_argument("--state", required=True)
    p_rb.add_argument("--bundle", required=True)
    p_rb.add_argument("--matrix", required=True)
    p_rb.add_argument("--sdk-version", default="synthetic_only")
    p_rb.add_argument("--port", type=int)

    p_st = sub.add_parser("status")
    p_st.add_argument("--state", required=True)

    p_sp = sub.add_parser("stop")
    p_sp.add_argument("--state", required=True)

    args = parser.parse_args()
    handlers = {
        "deploy": cmd_deploy,
        "upgrade": cmd_upgrade,
        "rollback": cmd_rollback,
        "status": cmd_status,
        "stop": cmd_stop,
    }
    return handlers[args.command](args)


if __name__ == "__main__":
    raise SystemExit(main())
