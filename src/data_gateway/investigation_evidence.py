"""Allowlisted offline evidence for an authorized investigation receipt."""
import os
from typing import Literal

from .contracts import StrictModel
from .investigation import BASE, ErrorResponse, ReadRequest
from .investigation_logs import _record, _read_events

VERSION = "gateway-investigation-evidence/1"
CAPABILITY = "data-gateway/investigation-evidence"
DECLARATION = {"version": VERSION, "contract_path": BASE + "/evidence-contract"}
Status = Literal["ok", "partial", "unavailable", "error", "failed", "cancelled", "unknown"]

_STAGES = {
    "gateway.call": ("gateway", "dispatch"),
    "tool.execute": ("gateway", "execute"),
    "database.read": ("database", "read"),
    "provider.execute": ("provider", "execute"),
    "source.read": ("source", "read"),
    "cache.read": ("cache", "read"),
    "execution.budget": ("execution", "budget"),
    "platform.execution": ("execution", "budget"),
    "platform.child": ("gateway", "execute"),
    "platform.lookup": ("gateway", "read"),
}
_ERRORS = {
    "source_instance_mismatch": "source_unavailable", "service_instance_mismatch": "source_unavailable",
    "data_environment_mismatch": "source_unavailable", "data_environment_unknown": "source_unavailable",
    "read_constraints_required": "input_validation",
    "query_ref_required": "input_validation",
    "field_context_changed": "source_unavailable",
    "query_ref_mismatch": "input_validation",
    "query_rows_discarded_source_changed": "source_unavailable",
    "query_rows_discarded_schema_unverified": "source_unavailable",
    "schema_unavailable": "source_unavailable", "schema_recheck_failed": "source_unavailable",
    "source_revision_mismatch": "source_unavailable", "source_revision_unavailable": "source_unavailable",
    "source_changed": "source_unavailable", "region_source_changed": "source_unavailable",
    "region_scope_changed": "input_validation",
    "query_timeout": "timeout", "source_timeout": "timeout",
    "authorization_view_changed": "access_denied",
    "authorization_denied": "access_denied", "invalid_arguments": "input_validation",
    "source_not_connected": "source_unavailable", "binding_unavailable": "source_unavailable",
}


class Anomaly(StrictModel):
    component: Literal["gateway", "provider", "database", "source", "cache", "execution"]
    stage_category: Literal["dispatch", "execute", "read", "budget"]
    observed_status: Literal["partial", "unavailable", "error", "failed", "cancelled"]
    error_category: Literal["timeout", "access_denied", "input_validation", "source_unavailable", "unknown"]


class Evidence(StrictModel):
    contract_version: Literal["gateway-investigation-evidence/1"] = VERSION
    evidence_status: Literal["retained", "missing", "unknown"]
    observed_status: Status
    truncated: bool
    first_confirmed_anomaly: Anomaly | None


def export_approved():
    return os.getenv("DATA_GATEWAY_INVESTIGATION_EVIDENCE_EXPORT") == "allow_sanitized"


def _event(row, instant):
    record = _record(row, instant)
    if record is None:
        return None
    projected = {"record_ref": record["record_ref"], "time": record["time"], "anomaly": None}
    stage = _STAGES.get(row.get("stage"))
    status = row.get("status")
    if stage and row["event"] == "finished" and status in {"unavailable", "error", "failed", "cancelled"}:
        projected["anomaly"] = Anomaly(component=stage[0], stage_category=stage[1],
            observed_status=status, error_category=_ERRORS.get(row.get("error_code"), "unknown"))
    return projected


def project_evidence(path, receipt):
    request_id = receipt["request_id"]
    records, truncated = [], False
    if request_id:
        try:
            records, truncated = _read_events(path, request_id, max_bytes=4_000_000,
                                              max_events=2000, project=_event)
        except OSError:
            truncated = True
    anomaly = None if truncated else next((event["anomaly"] for event in records if event["anomaly"]), None)
    evidence_status = "retained" if records else "unknown" if truncated or not request_id else "missing"
    return Evidence(evidence_status=evidence_status, observed_status=receipt["observed_status"] or "unknown",
                    truncated=truncated, first_confirmed_anomaly=anomaly).model_dump()


def evidence_contract():
    return {
        "contract_version": VERSION, "capability": CAPABILITY,
        "operations": {"contract": {"method": "GET", "path": DECLARATION["contract_path"]},
                       "read": {"method": "POST", "path": BASE + "/evidence"}},
        "schemas": {model.__name__: model.model_json_schema() for model in (ReadRequest, Evidence, ErrorResponse)},
        "export": {"deployment_policy": "allow_sanitized" if export_approved() else "undeclared",
                   "allowed": list(Evidence.model_fields),
                   "unlisted": "onsite_only", "correlation": "capstone_generated_bundle_entry"},
        "limits": {"max_events": 2000, "max_bytes_per_file": 4_000_000, "max_rotation_files": 6},
    }
