"""Build a deterministic metadata-only CLI. Never traverse the workspace for inputs."""

import hashlib
from io import BytesIO
from pathlib import Path
from zipfile import ZIP_DEFLATED, ZipFile, ZipInfo

ROOT = Path(__file__).resolve().parents[1]
FILES = {
    "__main__.py": "scripts/capstone_field.py",
    "data_gateway/agent_environment.py": "src/data_gateway/agent_environment.py",
    "data_gateway/agent_query.py": "src/data_gateway/agent_query.py",
    "data_gateway/evidence_revision.py": "src/data_gateway/evidence_revision.py",
    "data_gateway/capability_summary.py": "src/data_gateway/capability_summary.py",
    "grid_database/database/declared_types.py": "providers/grid-database/src/grid_database/database/declared_types.py",
    **{
        f"scripts/{name}.py": f"scripts/{name}.py"
        for name in (
            "capstone_compare",
            "capstone_task_compare",
            "capstone_task_display",
            "capstone_task_trace",
            "capstone_field_errors",
            "capstone_field_terms",
            "capstone_metadata",
            "capstone_query_plan",
            "capstone_role_routes",
            "check_capstone_catalog",
            "check_capstone_sources",
            "check_capstone_pair",
            "check_capstone_schema",
        )
    },
}


def build(output):
    files = {name: (ROOT / src).read_bytes() for name, src in FILES.items()}
    for package in (
        "scripts",
        "data_gateway",
        "grid_database",
        "grid_database/database",
    ):
        files[package + "/__init__.py"] = b""
    buffer = BytesIO()
    with ZipFile(buffer, "w") as archive:
        for path, body in sorted(files.items()):
            compile(body, path, "exec")
            archive.writestr(ZipInfo(path), body, compress_type=ZIP_DEFLATED)
    payload = buffer.getvalue()
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(payload)
    digest = hashlib.sha256(payload).hexdigest()
    output.with_suffix(".pyz.sha256").write_text(f"{digest}  {output.name}\n")
    return digest


if __name__ == "__main__":
    target = ROOT / "dist" / "data-gateway-check.pyz"
    print(build(target), target)
