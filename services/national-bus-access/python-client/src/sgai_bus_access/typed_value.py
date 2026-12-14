"""Lossless typed-value wire codec matching Java TypedValue 1:1."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import Enum
import json
import math
import re
import struct
from typing import Any

from .errors import BusAccessError

_INT_RE = re.compile(r"^-?(?:0|[1-9][0-9]*)\Z")
_DECIMAL_RE = re.compile(r"^-?(?:0|[0-9]+)(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?\Z")
_HEX8_RE = re.compile(r"^[0-9a-f]{8}\Z")
_HEX16_RE = re.compile(r"^[0-9a-f]{16}\Z")


class RawJsonNumber:
    """Preserves exact JSON numeric lexeme without float/int coercion."""

    __slots__ = ("raw",)

    def __init__(self, raw: str) -> None:
        self.raw = raw

    def as_int(self) -> int:
        if "." in self.raw or "e" in self.raw or "E" in self.raw:
            raise ValueError(f"Expected integer JSON number, got: {self.raw}")
        return int(self.raw)


def _reject_constant(token: str) -> Any:
    raise BusAccessError(
        "unsupported_type",
        "unsupported_typed_value",
        f"Bare JSON constant {token!r} is forbidden",
    )


def loads_strict_json(text: str) -> Any:
    """Parse JSON while keeping all numeric literals as RawJsonNumber and rejecting NaN/Infinity."""
    try:
        return json.loads(
            text,
            parse_float=RawJsonNumber,
            parse_int=RawJsonNumber,
            parse_constant=_reject_constant,
        )
    except BusAccessError:
        raise
    except (ValueError, TypeError) as exc:
        raise BusAccessError("execution_unknown", "malformed_json", str(exc)) from exc


def unwrap_envelope_numbers(obj: Any) -> Any:
    """Convert RawJsonNumber to int/str only for outer non-payload envelope metadata."""
    if isinstance(obj, RawJsonNumber):
        if "." not in obj.raw and "e" not in obj.raw and "E" not in obj.raw:
            return int(obj.raw)
        return obj.raw
    if isinstance(obj, list):
        return [unwrap_envelope_numbers(x) for x in obj]
    if isinstance(obj, dict):
        return {k: unwrap_envelope_numbers(v) for k, v in obj.items()}
    return obj


class NonFinite(Enum):
    NAN = "NaN"
    POS_INFINITY = "+Infinity"
    NEG_INFINITY = "-Infinity"


@dataclass(frozen=True)
class FloatBits:
    float_type: str
    bits_hex: str

    def __post_init__(self) -> None:
        if self.float_type == "float32":
            if not _HEX8_RE.fullmatch(self.bits_hex):
                raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid float32 bits_hex: {self.bits_hex}")
            bits = int(self.bits_hex, 16)
            if (bits & 0x7F800000) == 0x7F800000:
                raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Non-finite bits in float32 tag: {self.bits_hex}")
        elif self.float_type == "float64":
            if not _HEX16_RE.fullmatch(self.bits_hex):
                raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid float64 bits_hex: {self.bits_hex}")
            bits = int(self.bits_hex, 16)
            if (bits & 0x7FF0000000000000) == 0x7FF0000000000000:
                raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Non-finite bits in float64 tag: {self.bits_hex}")
        else:
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid float_type: {self.float_type}")

    def as_float(self) -> float:
        raw = bytes.fromhex(self.bits_hex)
        if self.float_type == "float32":
            return struct.unpack(">f", raw)[0]
        return struct.unpack(">d", raw)[0]

    def is_negative_zero(self) -> bool:
        return self.bits_hex in ("80000000", "8000000000000000")


@dataclass(frozen=True)
class TypedMapEntry:
    key: TypedValue
    value: TypedValue


@dataclass(frozen=True)
class TypedMapEntries:
    entries: tuple[TypedMapEntry, ...]


@dataclass(frozen=True)
class UnrecoverableValue:
    source_type: str
    reason: str


@dataclass(frozen=True)
class TypedValue:
    kind: str
    raw: Any
    extra_type: str | None = None

    @classmethod
    def of_null(cls) -> TypedValue:
        return cls("null", None)

    @classmethod
    def of_string(cls, value: str) -> TypedValue:
        return cls("string", value)

    @classmethod
    def of_bool(cls, value: bool) -> TypedValue:
        return cls("boolean", value)

    @classmethod
    def of_array(cls, items: list[TypedValue] | tuple[TypedValue, ...]) -> TypedValue:
        return cls("array", tuple(items))

    @classmethod
    def of_int64(cls, value: int) -> TypedValue:
        if not isinstance(value, int) or isinstance(value, bool):
            raise BusAccessError("unsupported_type", "unsupported_typed_value", "int64 requires integer")
        if value < -(1 << 63) or value > (1 << 63) - 1:
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"int64 out of range: {value}")
        return cls("int64", value)

    @classmethod
    def of_bigint(cls, value: int) -> TypedValue:
        if not isinstance(value, int) or isinstance(value, bool):
            raise BusAccessError("unsupported_type", "unsupported_typed_value", "bigint requires integer")
        return cls("bigint", value)

    @classmethod
    def of_decimal_text(cls, value: str) -> TypedValue:
        if not isinstance(value, str) or not _DECIMAL_RE.fullmatch(value):
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid decimal text: {value!r}")
        try:
            Decimal(value)
        except InvalidOperation as exc:
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid decimal: {value!r}") from exc
        return cls("decimal", value)

    @classmethod
    def of_float32(cls, value: float) -> TypedValue:
        if not math.isfinite(value):
            if math.isnan(value):
                return cls("non_finite", NonFinite.NAN, "float32")
            return cls("non_finite", NonFinite.POS_INFINITY if value > 0 else NonFinite.NEG_INFINITY, "float32")
        bits_hex = struct.pack(">f", value).hex()
        return cls("float32", FloatBits("float32", bits_hex))

    @classmethod
    def of_float64(cls, value: float) -> TypedValue:
        if not math.isfinite(value):
            if math.isnan(value):
                return cls("non_finite", NonFinite.NAN, "float64")
            return cls("non_finite", NonFinite.POS_INFINITY if value > 0 else NonFinite.NEG_INFINITY, "float64")
        bits_hex = struct.pack(">d", value).hex()
        return cls("float64", FloatBits("float64", bits_hex))

    @classmethod
    def of_float_bits(cls, bits: FloatBits) -> TypedValue:
        return cls(bits.float_type, bits)

    @classmethod
    def of_non_finite(cls, value: NonFinite, float_type: str) -> TypedValue:
        if float_type not in ("float32", "float64"):
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid float_type: {float_type}")
        return cls("non_finite", value, float_type)

    @classmethod
    def of_map_entries(cls, entries: list[TypedMapEntry] | tuple[TypedMapEntry, ...]) -> TypedValue:
        return cls("typed_map_entries", tuple(entries))

    @classmethod
    def of_unrecoverable(cls, source_type: str, reason: str) -> TypedValue:
        return cls("unrecoverable", UnrecoverableValue(source_type, reason))

    def as_host(self) -> Any:
        if self.kind == "null":
            return None
        if self.kind in ("string", "boolean", "int64", "bigint", "float32", "float64", "non_finite", "unrecoverable"):
            return self.raw
        if self.kind == "decimal":
            return Decimal(self.raw)
        if self.kind == "array":
            return [item.as_host() for item in self.raw]
        if self.kind == "typed_map_entries":
            return TypedMapEntries(self.raw)
        raise AssertionError(f"Unhandled kind: {self.kind}")

    def to_wire(self) -> Any:
        if self.kind == "null":
            return None
        if self.kind in ("string", "boolean"):
            return self.raw
        if self.kind == "array":
            return [item.to_wire() for item in self.raw]
        if self.kind in ("int64", "bigint"):
            return {"type": self.kind, "value": str(self.raw)}
        if self.kind == "decimal":
            return {"type": "decimal", "value": self.raw}
        if self.kind in ("float32", "float64"):
            return {"type": self.raw.float_type, "bits_hex": self.raw.bits_hex}
        if self.kind == "non_finite":
            return {"type": "non_finite", "value": self.raw.value, "float_type": self.extra_type}
        if self.kind == "typed_map_entries":
            return {
                "type": "typed_map_entries",
                "entries": [{"key": e.key.to_wire(), "value": e.value.to_wire()} for e in self.raw],
            }
        if self.kind == "unrecoverable":
            return {
                "type": "unrecoverable",
                "source_type": self.raw.source_type,
                "reason": self.raw.reason,
            }
        raise AssertionError(f"Unhandled kind: {self.kind}")

    @classmethod
    def from_wire(cls, obj: Any) -> TypedValue:
        if obj is None:
            return cls.of_null()
        if isinstance(obj, bool):
            return cls.of_bool(obj)
        if isinstance(obj, str):
            return cls.of_string(obj)
        if isinstance(obj, (RawJsonNumber, int, float)):
            raise BusAccessError(
                "unsupported_type",
                "unsupported_typed_value",
                f"Bare JSON number is forbidden in typed payload: {obj!r}",
            )
        if isinstance(obj, list):
            return cls.of_array([cls.from_wire(item) for item in obj])
        if isinstance(obj, dict):
            tag = obj.get("type")
            if not isinstance(tag, str):
                raise BusAccessError(
                    "unsupported_type",
                    "unsupported_typed_value",
                    "Untagged JSON object in typed payload",
                )
            if tag == "int64":
                val = _require_str(obj, "value", tag)
                if not _INT_RE.fullmatch(val):
                    raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid int64: {val!r}")
                return cls.of_int64(int(val))
            if tag == "bigint":
                val = _require_str(obj, "value", tag)
                if not _INT_RE.fullmatch(val):
                    raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid bigint: {val!r}")
                return cls.of_bigint(int(val))
            if tag == "decimal":
                return cls.of_decimal_text(_require_str(obj, "value", tag))
            if tag in ("float32", "float64"):
                return cls.of_float_bits(FloatBits(tag, _require_str(obj, "bits_hex", tag)))
            if tag == "non_finite":
                val = _require_str(obj, "value", tag)
                ft = _require_str(obj, "float_type", tag)
                try:
                    nf = NonFinite(val)
                except ValueError as exc:
                    raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Invalid non_finite value: {val!r}") from exc
                return cls.of_non_finite(nf, ft)
            if tag == "typed_map_entries":
                entries_raw = obj.get("entries")
                if not isinstance(entries_raw, list):
                    raise BusAccessError("unsupported_type", "unsupported_typed_value", "typed_map_entries requires entries list")
                parsed: list[TypedMapEntry] = []
                for item in entries_raw:
                    if not isinstance(item, dict) or "key" not in item or "value" not in item:
                        raise BusAccessError("unsupported_type", "unsupported_typed_value", "typed_map_entries item requires key and value")
                    parsed.append(TypedMapEntry(cls.from_wire(item["key"]), cls.from_wire(item["value"])))
                return cls.of_map_entries(parsed)
            if tag == "unrecoverable":
                return cls.of_unrecoverable(
                    _require_str(obj, "source_type", tag),
                    _require_str(obj, "reason", tag),
                )
            raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Unsupported typed tag: {tag!r}")
        raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Unsupported type: {type(obj).__name__}")


def _require_str(obj: dict[str, Any], field: str, tag: str) -> str:
    val = obj.get(field)
    if not isinstance(val, str):
        raise BusAccessError("unsupported_type", "unsupported_typed_value", f"Tag {tag!r} requires string field {field!r}")
    return val
