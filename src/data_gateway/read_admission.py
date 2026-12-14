"""Evaluate trusted local read and bus-access adapters against a candidate publication, without I/O."""

from .bus_access_binding import (
    bus_access_admission_failure,
    bus_access_binding,
    is_bus_access_bound,
    valid_bus_access_tool,
)
from .controlled_read import (
    dependency_failure,
    is_composed,
    read_bindings,
    valid_parent,
)
from .progressive_discovery import Snapshot, fingerprint
from .registered_contracts import RegisteredContracts


def _bus_access_receipt(runtime, name, entries):
    parent = runtime.tools[name]
    binding = bus_access_binding(parent)
    reason = None if valid_bus_access_tool(parent) else "invalid_composition"
    if reason is None:
        reason = bus_access_admission_failure(binding, runtime)
    return {
        "registration_id": parent.registration_id,
        "registration_version": runtime.registrations[parent.registration_id].version,
        "provider_id": (parent.provider_metadata or {}).get("provider_id"),
        "parent_revision": entries[name]["tool_contract_revision"],
        "status": "held" if reason else "admitted",
        "reason": reason,
        "bus_access": {
            "operation_id": binding.operation_id,
            "operation_revision": binding.operation_revision,
            "descriptor_sha256": binding.descriptor_sha256,
            "program_sha256": binding.program_sha256,
            "tool_revision": binding.tool_revision,
            "service_key": binding.service_key,
        },
    }


def _receipt(runtime, name, entries):
    if is_bus_access_bound(runtime.tools[name]):
        return _bus_access_receipt(runtime, name, entries)
    parent = runtime.tools[name]
    reason = None if valid_parent(parent) else "invalid_composition"
    dependencies = []
    for alias, binding in sorted(read_bindings(parent).items()):
        entry = entries.get(binding.name)
        if binding.name not in runtime.published:
            failure = "source_not_published"
        else:
            failure = dependency_failure(binding, runtime.tools[binding.name], entry)
        reason = reason or failure
        dependencies.append(
            {
                "alias": alias,
                "name": binding.name,
                "expected_provider_id": binding.provider_id,
                "expected_revision": binding.revision,
                "actual_provider_id": entry["provider_id"] if entry else None,
                "actual_revision": entry["tool_contract_revision"] if entry else None,
                "reason": failure,
            }
        )
    return {
        "registration_id": parent.registration_id,
        "registration_version": runtime.registrations[parent.registration_id].version,
        "provider_id": (parent.provider_metadata or {}).get("provider_id"),
        "parent_revision": entries[name]["tool_contract_revision"],
        "status": "held" if reason else "admitted",
        "reason": reason,
        "dependencies": dependencies,
    }


def admit_reads(runtime):
    """Keep policy intact. Only remove incompatible tools from this runtime generation."""
    pending = {
        name
        for name in runtime.published
        if is_composed(runtime.tools[name]) or is_bus_access_bound(runtime.tools[name])
    }
    if not pending:
        return {}
    receipts = {}
    while pending:
        # Removing a tool can change a remaining tool's visible input candidates.
        snapshot = Snapshot(RegisteredContracts(runtime, []), {}, "instance")
        entries = {row["name"]: row for row in snapshot.entries.values()}
        held = set()
        for name in sorted(pending):
            receipt = _receipt(runtime, name, entries)
            receipts[name] = receipt
            if receipt["status"] == "held":
                held.add(name)
        if not held:
            break
        runtime.published.difference_update(held)
        pending.difference_update(held)
    return {
        "schema": "controlled-read-admission/1",
        "source_accessed": False,
        "tools": receipts,
        "revision": fingerprint(receipts),
    }
