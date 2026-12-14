"""Pure-stdlib Python client for SGAI National Bus Access Service (P10 v0.2)."""

from .client import BusAccessClient, BusAccessResponse
from .descriptor import OperationDescriptor
from .errors import BusAccessError
from .typed_value import (
    FloatBits,
    NonFinite,
    TypedMapEntries,
    TypedMapEntry,
    TypedValue,
    UnrecoverableValue,
)

__all__ = [
    "BusAccessClient",
    "BusAccessError",
    "BusAccessResponse",
    "FloatBits",
    "NonFinite",
    "OperationDescriptor",
    "TypedMapEntries",
    "TypedMapEntry",
    "TypedValue",
    "UnrecoverableValue",
]
