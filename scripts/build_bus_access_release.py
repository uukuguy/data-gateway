#!/usr/bin/env python3
"""Build versioned P10 bus-access release artifacts and optionally run isolated verification."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
SERVICE_DIR = ROOT / "services/national-bus-access"
DEFAULT_OUT = ROOT / "runtime/releases/bus-access-p10-v0.2.0"
VERSION = "0.2.0"


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def build_release(output_dir: Path) -> dict:
    if output_dir.exists():
        shutil.rmtree(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir = output_dir / "artifacts"
    artifacts_dir.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="bus-access-build-") as tmp:
        tmp_path = Path(tmp)
        client_classes = tmp_path / "client-classes"
        service_classes = tmp_path / "service-classes"
        client_classes.mkdir()
        service_classes.mkdir()

        client_sources = sorted(
            str(p) for p in (SERVICE_DIR / "java/client/src/com/sgai/busaccess").glob("*.java")
        )
        service_sources = sorted(
            str(p) for p in (SERVICE_DIR / "java/service/src/com/sgai/busaccess/service").glob("*.java")
        )

        subprocess.run(
            ["javac", "--release", "8", "-encoding", "UTF-8", "-d", str(client_classes), *client_sources],
            check=True,
        )
        subprocess.run(
            [
                "javac",
                "--release",
                "8",
                "-encoding",
                "UTF-8",
                "-cp",
                str(client_classes),
                "-d",
                str(service_classes),
                *service_sources,
            ],
            check=True,
        )

        client_jar = artifacts_dir / f"bus-access-client-{VERSION}.jar"
        subprocess.run(
            ["jar", "--create", "--file", str(client_jar), "-C", str(client_classes), "."],
            check=True,
        )

        # Service JAR bundles service + client classes so it starts standalone with zero extra JARs in mock mode.
        service_bundle = tmp_path / "service-bundle"
        shutil.copytree(client_classes, service_bundle)
        shutil.copytree(service_classes, service_bundle, dirs_exist_ok=True)
        service_jar = artifacts_dir / f"bus-access-service-{VERSION}.jar"
        subprocess.run(
            [
                "jar",
                "--create",
                "--file",
                str(service_jar),
                "--main-class",
                "com.sgai.busaccess.service.BusAccessServer",
                "-C",
                str(service_bundle),
                ".",
            ],
            check=True,
        )

    subprocess.run(
        [
            "uv",
            "build",
            "--offline",
            "--wheel",
            str(SERVICE_DIR / "python-client"),
            "--out-dir",
            str(artifacts_dir),
        ],
        check=True,
    )
    (artifacts_dir / ".gitignore").unlink(missing_ok=True)

    shutil.copytree(SERVICE_DIR / "descriptors", output_dir / "descriptors")
    shutil.copytree(SERVICE_DIR / "fixtures", output_dir / "fixtures")
    shutil.copy2(SERVICE_DIR / "compatibility-matrix.json", output_dir / "compatibility-matrix.json")

    install_doc = output_dir / "INSTALL-AND-VERIFY.md"
    install_doc.write_text(
        """# SGAI National Bus Access Client & Mock Release (v0.2.0)

## 1. Python Client (Zero JDK, Zero Gateway Source)

```sh
python3 -m venv /tmp/akg-py-env
/tmp/akg-py-env/bin/pip install --no-deps --no-index artifacts/sgai_bus_access_client-0.2.0-py3-none-any.whl
/tmp/akg-py-env/bin/sgai-bus-access-verify \\
  --mode replay \\
  --descriptor descriptors/acline-dev-measure-synthetic-v1.json \\
  --fixture fixtures/acline-dev-measure-synthetic-v1/success-measure.json \\
  --replay-store fixtures/acline-dev-measure-synthetic-v1/replay-store.json
```

## 2. Java Client (JDK 8+, Zero Vendor/Gateway JAR)

```sh
java -cp artifacts/bus-access-client-0.2.0.jar com.sgai.busaccess.VerifyCli \\
  --mode replay \\
  --descriptor descriptors/acline-dev-measure-synthetic-v1.json \\
  --fixture fixtures/acline-dev-measure-synthetic-v1/success-measure.json \\
  --replay-store fixtures/acline-dev-measure-synthetic-v1/replay-store.json
```

## 3. Isolated Mock Service (Remote Verification)

```sh
java -jar artifacts/bus-access-service-0.2.0.jar \\
  --bind 127.0.0.1 --port 0 --port-file /tmp/bus-access.port \\
  --mode mock \\
  --descriptor descriptors/acline-dev-measure-synthetic-v1.json \\
  --fixtures fixtures/acline-dev-measure-synthetic-v1 \\
  --service-token <SERVICE_TOKEN> \\
  --admin-token <ADMIN_TOKEN> \\
  --delegation-secret <DELEGATION_SECRET>
```

## 4. Managed Lifecycle (Gateway Repository)

```sh
.venv/bin/python scripts/bus_access_lifecycle.py deploy --bundle . --state /tmp/bus-access-state --mode mock --service-token <SERVICE_TOKEN> --admin-token <ADMIN_TOKEN> --delegation-secret <DELEGATION_SECRET>
.venv/bin/python scripts/bus_access_lifecycle.py upgrade --bundle <CANDIDATE_DIR> --state /tmp/bus-access-state --matrix compatibility-matrix.json --affected-tools akg.acline_loss
.venv/bin/python scripts/bus_access_lifecycle.py rollback --state /tmp/bus-access-state --bundle . --matrix compatibility-matrix.json
.venv/bin/python scripts/bus_access_lifecycle.py stop --state /tmp/bus-access-state
```
""",
        encoding="utf-8",
    )

    files_manifest = {}
    for path in sorted(output_dir.rglob("*")):
        if path.is_file() and path.name != "manifest.json":
            rel = path.relative_to(output_dir).as_posix()
            files_manifest[rel] = {
                "size_bytes": path.stat().st_size,
                "sha256": _sha256_file(path),
            }

    manifest = {
        "bundle_id": f"bus-access-p10-v{VERSION}",
        "version": VERSION,
        "operation_id": "national_bus.acline_dev_measure.read",
        "operation_revision": "0.2.0-synthetic.1",
        "maturity": "synthetic",
        "files": files_manifest,
    }
    (output_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return manifest


def verify_isolated(output_dir: Path) -> dict:
    sys.path.insert(0, str(ROOT / "src"))
    from data_gateway.bus_access_delegation import DelegationScope, issue_delegation_token

    descriptor_rel = "descriptors/acline-dev-measure-synthetic-v1.json"
    descriptor_obj = json.loads((output_dir / descriptor_rel).read_text(encoding="utf-8"))
    wheel_path = next((output_dir / "artifacts").glob("sgai_bus_access_client-*.whl"))
    client_jar = output_dir / "artifacts" / f"bus-access-client-{VERSION}.jar"
    service_jar = output_dir / "artifacts" / f"bus-access-service-{VERSION}.jar"

    service_token = "svc-isolated-token-20261214"
    admin_token = "adm-isolated-token-20261214"
    delegation_secret = "del-isolated-secret-key-20261214"

    success_fix = json.loads((output_dir / "fixtures/acline-dev-measure-synthetic-v1/success-measure.json").read_text("utf-8"))
    error_fix = json.loads((output_dir / "fixtures/acline-dev-measure-synthetic-v1/source-exception.json").read_text("utf-8"))

    now_ms = int(time.time() * 1000)

    def sign(case_id: str, params: dict, parent_id: str) -> str:
        return issue_delegation_token(
            delegation_secret,
            DelegationScope(
                delegation_id=f"del-{case_id}",
                parent_execution_id=parent_id,
                user_id="akg-verifier",
                tool_id="verify-tool",
                tool_revision="0.2.0",
                program_sha256="0" * 64,
                operation_id=descriptor_obj["operation_id"],
                operation_revision=descriptor_obj["revision"],
                descriptor_sha256=descriptor_obj["descriptor_sha256"],
                allowed_objects=(params["sg_dev_id"],),
                allowed_metrics=(params["meas_type"],),
                allowed_data_sources=(params["data_source_id"],),
                window_start_ms=params["start_time_ms"],
                window_end_ms=params["end_time_ms"],
                deadline_epoch_ms=now_ms + 60_000,
                max_calls=10,
            ),
        )

    with tempfile.TemporaryDirectory(prefix="p10-isolated-") as iso_tmp:
        iso = Path(iso_tmp)
        port_file = iso / "server.port"
        audit_log = iso / "audit.jsonl"
        proc = subprocess.Popen(
            [
                "java",
                "-jar",
                str(service_jar),
                "--bind",
                "127.0.0.1",
                "--port",
                "0",
                "--port-file",
                str(port_file),
                "--mode",
                "mock",
                "--descriptor",
                str(output_dir / descriptor_rel),
                "--fixtures",
                str(output_dir / "fixtures/acline-dev-measure-synthetic-v1"),
                "--service-token",
                service_token,
                "--admin-token",
                admin_token,
                "--delegation-secret",
                delegation_secret,
                "--audit-log",
                str(audit_log),
            ],
            cwd=str(iso),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        try:
            deadline = time.time() + 10.0
            while not port_file.exists():
                if proc.poll() is not None:
                    raise RuntimeError(f"Mock server exited early: {proc.stderr.read()}")
                if time.time() > deadline:
                    raise TimeoutError("Timed out waiting for BusAccessServer port")
                time.sleep(0.05)
            port = int(port_file.read_text(encoding="utf-8").strip())
            base_url = f"http://127.0.0.1:{port}"

            # 1. Isolated Python environment outside repo
            py_dir = iso / "py-isolated"
            py_dir.mkdir()
            shutil.copy2(wheel_path, py_dir / wheel_path.name)
            shutil.copytree(output_dir / "descriptors", py_dir / "descriptors")
            shutil.copytree(output_dir / "fixtures", py_dir / "fixtures")
            venv_dir = py_dir / "venv"
            subprocess.run(["uv", "venv", "--python", sys.executable, str(venv_dir)], check=True, cwd=str(py_dir))
            subprocess.run(
                ["uv", "pip", "install", "--offline", "--no-deps", "--python", str(venv_dir / "bin/python"), str(py_dir / wheel_path.name)],
                check=True,
                cwd=str(py_dir),
            )
            py_verify = str(venv_dir / "bin/sgai-bus-access-verify")
            # Replay success + error
            for fix_name in ("success-measure.json", "source-exception.json"):
                subprocess.run(
                    [
                        py_verify,
                        "--mode", "replay",
                        "--descriptor", "descriptors/acline-dev-measure-synthetic-v1.json",
                        "--fixture", f"fixtures/acline-dev-measure-synthetic-v1/{fix_name}",
                        "--replay-store", "fixtures/acline-dev-measure-synthetic-v1/replay-store.json",
                    ],
                    check=True,
                    cwd=str(py_dir),
                    capture_output=True,
                    text=True,
                )
            # Remote success + error
            for label, fix_name, fix_obj in (
                ("py-success", "success-measure.json", success_fix),
                ("py-error", "source-exception.json", error_fix),
            ):
                parent_id = f"parent-{label}"
                subprocess.run(
                    [
                        py_verify,
                        "--mode", "remote",
                        "--url", base_url,
                        "--token", service_token,
                        "--parent-execution-id", parent_id,
                        "--delegation", sign(label, fix_obj["params"], parent_id),
                        "--descriptor", "descriptors/acline-dev-measure-synthetic-v1.json",
                        "--fixture", f"fixtures/acline-dev-measure-synthetic-v1/{fix_name}",
                    ],
                    check=True,
                    cwd=str(py_dir),
                    capture_output=True,
                    text=True,
                )

            # 2. Isolated Java environment outside repo (ONLY client JAR, descriptor, fixtures)
            java_dir = iso / "java-isolated"
            java_dir.mkdir()
            shutil.copy2(client_jar, java_dir / client_jar.name)
            shutil.copytree(output_dir / "descriptors", java_dir / "descriptors")
            shutil.copytree(output_dir / "fixtures", java_dir / "fixtures")
            for fix_name in ("success-measure.json", "source-exception.json"):
                subprocess.run(
                    [
                        "java", "-cp", client_jar.name, "com.sgai.busaccess.VerifyCli",
                        "--mode", "replay",
                        "--descriptor", "descriptors/acline-dev-measure-synthetic-v1.json",
                        "--fixture", f"fixtures/acline-dev-measure-synthetic-v1/{fix_name}",
                        "--replay-store", "fixtures/acline-dev-measure-synthetic-v1/replay-store.json",
                    ],
                    check=True,
                    cwd=str(java_dir),
                    capture_output=True,
                    text=True,
                )
            for label, fix_name, fix_obj in (
                ("java-success", "success-measure.json", success_fix),
                ("java-error", "source-exception.json", error_fix),
            ):
                parent_id = f"parent-{label}"
                subprocess.run(
                    [
                        "java", "-cp", client_jar.name, "com.sgai.busaccess.VerifyCli",
                        "--mode", "remote",
                        "--url", base_url,
                        "--token", service_token,
                        "--parent-execution-id", parent_id,
                        "--delegation", sign(label, fix_obj["params"], parent_id),
                        "--descriptor", "descriptors/acline-dev-measure-synthetic-v1.json",
                        "--fixture", f"fixtures/acline-dev-measure-synthetic-v1/{fix_name}",
                    ],
                    check=True,
                    cwd=str(java_dir),
                    capture_output=True,
                    text=True,
                )

            # 3. Verify mock stats recorded exactly 4 remote calls (0 from replay)
            req = urllib.request.Request(
                f"{base_url}/v1/mock/stats",
                headers={"Authorization": f"Bearer {admin_token}"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                stats = json.loads(resp.read().decode("utf-8"))
            if stats["source_call_count"] != 4:
                raise AssertionError(f"Expected 4 remote source calls, got {stats['source_call_count']}")
            return stats
        finally:
            proc.terminate()
            proc.wait(timeout=5)


def main() -> int:
    parser = argparse.ArgumentParser(description="Build and optionally verify P10 bus-access release bundle")
    parser.add_argument("--output", default=str(DEFAULT_OUT))
    parser.add_argument("--verify-isolated", action="store_true")
    args = parser.parse_args()

    out = Path(args.output)
    manifest = build_release(out)
    result = {"manifest": manifest}
    if args.verify_isolated:
        stats = verify_isolated(out)
        result["isolated_verification"] = {
            "passed": True,
            "source_call_count": stats["source_call_count"],
        }
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
