"""Verified operation descriptor matching Java OperationDescriptor 1:1."""

from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import BusAccessError

HARD_MAX_REQUEST_BYTES = 65536
HARD_MAX_RESPONSE_BYTES = 2162688


def canonical_json(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def sha256_canonical_hex(obj: Any) -> str:
    return hashlib.sha256(canonical_json(obj).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class OperationDescriptor:
    raw: dict[str, Any]
    operation_id: str
    revision: str
    maturity: str
    source_service: str
    source_method: str
    wire_suffix: str
    descriptor_sha256: str
    max_request_bytes: int
    max_response_bytes: int
    max_objects: int
    allowed_data_types: frozenset[int]
    allowed_intervals: frozenset[int]
    allowed_time_spaces: frozenset[int]
    complete_signals: tuple[dict[str, Any], ...]
    partial_signals: tuple[dict[str, Any], ...]
    source_code_mappings: dict[str, dict[str, Any]]

    @classmethod
    def from_file(cls, path: str | Path) -> OperationDescriptor:
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> OperationDescriptor:
        if raw.get("schema_version") != "1.0":
            raise ValueError("Unsupported descriptor schema_version")
        if raw.get("read_only") is not True:
            raise ValueError("Descriptor must be read_only=true")
        declared = raw.get("descriptor_sha256")
        if not isinstance(declared, str) or len(declared) != 64:
            raise ValueError("Descriptor missing descriptor_sha256")
        without_digest = dict(raw)
        without_digest.pop("descriptor_sha256", None)
        computed = sha256_canonical_hex(without_digest)
        if declared != computed:
            raise ValueError(f"Descriptor sha256 mismatch: declared={declared} computed={computed}")

        limits = raw["limits"]
        comp = raw["completeness_signals"]
        err_map = raw["error_mappings"]
        return cls(
            raw=raw,
            operation_id=raw["operation_id"],
            revision=raw["revision"],
            maturity=raw["maturity"],
            source_service=raw["source_service"],
            source_method=raw["source_method"],
            wire_suffix=raw["wire_suffix"],
            descriptor_sha256=declared,
            max_request_bytes=min(HARD_MAX_REQUEST_BYTES, int(limits["max_request_bytes"])),
            max_response_bytes=min(HARD_MAX_RESPONSE_BYTES, int(limits["max_response_bytes"])),
            max_objects=int(limits["max_objects"]),
            allowed_data_types=frozenset(int(x) for x in limits["allowed_data_types"]),
            allowed_intervals=frozenset(int(x) for x in limits["allowed_intervals"]),
            allowed_time_spaces=frozenset(int(x) for x in limits["allowed_time_spaces"]),
            complete_signals=tuple(comp["complete_signals"]),
            partial_signals=tuple(comp["partial_signals"]),
            source_code_mappings=dict(err_map["source_codes"]),
        )

    def validate_params(self, params: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(params, dict):
            raise BusAccessError("invalid_argument", "missing_params", "params must be a dict")
        expected = {
            "sg_dev_id",
            "meas_type",
            "data_source_id",
            "start_time_ms",
            "end_time_ms",
            "data_type",
            "interval",
            "time_space",
        }
        extra = set(params) - expected
        if extra:
            raise BusAccessError("invalid_argument", "unexpected_param", f"Unexpected parameter: {sorted(extra)[0]}")

        sg_dev_id = _require_str_param(params, "sg_dev_id", 128)
        meas_type = _require_str_param(params, "meas_type", 128)
        data_source_id = _require_str_param(params, "data_source_id", 128)
        start_ms = _require_int64_param(params, "start_time_ms")
        end_ms = _require_int64_param(params, "end_time_ms")
        if start_ms >= end_ms:
            raise BusAccessError("invalid_argument", "invalid_window", "start_time_ms must be strictly less than end_time_ms")
        data_type = _require_int64_param(params, "data_type")
        interval = _require_int64_param(params, "interval")
        time_space = _require_int64_param(params, "time_space")
        if data_type not in self.allowed_data_types:
            raise BusAccessError("invalid_argument", "disallowed_data_type", f"data_type not allowed: {data_type}")
        if interval not in self.allowed_intervals:
            raise BusAccessError("invalid_argument", "disallowed_interval", f"interval not allowed: {interval}")
        if time_space not in self.allowed_time_spaces:
            raise BusAccessError("invalid_argument", "disallowed_time_space", f"time_space not allowed: {time_space}")
        return {
            "sg_dev_id": sg_dev_id,
            "meas_type": meas_type,
            "data_source_id": data_source_id,
            "start_time_ms": start_ms,
            "end_time_ms": end_ms,
            "data_type": data_type,
            "interval": interval,
            "time_space": time_space,
        }

    def build_wire_request(self, validated_params: dict[str, Any]) -> dict[str, Any]:
        wire_params = {
            "ids": [{"sgDevId": validated_params["sg_dev_id"]}],
            "measType": validated_params["meas_type"],
            "dataSourceId": validated_params["data_source_id"],
            "startTime": validated_params["start_time_ms"],
            "endTime": validated_params["end_time_ms"],
            "dataType": validated_params["data_type"],
            "interval": validated_params["interval"],
            "timeSpace": validated_params["time_space"],
        }
        encoded = json.dumps(wire_params, ensure_ascii=False, separators=(",", ":")) + self.wire_suffix
        return {
            "service": self.source_service,
            "method": self.source_method,
            "params": wire_params,
            "encoded": encoded,
        }

    def replay_key(self, validated_params: dict[str, Any]) -> str:
        return sha256_canonical_hex(
            {
                "operation_id": self.operation_id,
                "operation_revision": self.revision,
                "params": validated_params,
            }
        )

    def evaluate_completeness(self, signals: dict[str, Any] | None) -> tuple[str, str]:
        if not isinstance(signals, dict):
            return ("unknown", "no_completeness_signal")
        matched_complete = None
        for rule in self.complete_signals:
            path = rule["path"]
            if path in signals and signals[path] == rule["equals"] and type(signals[path]) is type(rule["equals"]):
                matched_complete = path
                break
        matched_partial = None
        for rule in self.partial_signals:
            path = rule["path"]
            if path in signals and signals[path] == rule["equals"] and type(signals[path]) is type(rule["equals"]):
                matched_partial = path
                break
        if matched_complete and matched_partial:
            return ("unknown", "conflicting_completeness_signals")
        if matched_partial:
            return ("partial", f"matched_partial_signal:{matched_partial}")
        if matched_complete:
            return ("complete", f"matched_complete_signal:{matched_complete}")
        return ("unknown", "no_completeness_signal")

    def map_source_error(self, source_code: str | None) -> dict[str, Any]:
        if source_code is not None and source_code in self.source_code_mappings:
            return dict(self.source_code_mappings[source_code])
        return {"category": "source_exception", "code": "source_unmapped_error", "retryable": False}


def _require_str_param(params: dict[str, Any], key: str, max_len: int) -> str:
    val = params.get(key)
    if not isinstance(val, str) or not val or len(val) > max_len:
        raise BusAccessError("invalid_argument", f"invalid_{key}", f"{key} must be non-empty string <= {max_len} chars")
    return val


def _require_int64_param(params: dict[str, Any], key: str) -> int:
    val = params.get(key)
    if not isinstance(val, int) or isinstance(val, bool):
        raise BusAccessError("invalid_argument", f"invalid_{key}", f"{key} must be an integer")
    if val < -(1 << 63) or val > (1 << 63) - 1:
        raise BusAccessError("invalid_argument", f"invalid_{key}", f"{key} out of int64 range")
    return val
