"""Fail closed at the field CLI boundary without exporting partial observations."""

from decimal import Decimal, InvalidOperation
import json
import math


class InvalidReceipt(ValueError):
    pass


class SourceDescriptionUnavailable(ValueError):
    pass


def read_receipt(path, *, exact_decimals=False):
    """Reject ambiguous JSON before resolving any service."""

    try:
        raw = path.read_bytes()
    except OSError:
        raise InvalidReceipt() from None
    return parse_receipt(raw, exact_decimals=exact_decimals)


def parse_receipt(raw, *, exact_decimals=False):
    """Parse the same bytes used to check a result citation."""

    def unique(items):
        result = dict(items)
        if len(result) != len(items):
            raise InvalidReceipt()
        return result

    def finite(text):
        number = float(text)
        if not math.isfinite(number):
            raise InvalidReceipt()
        return Decimal(text) if exact_decimals else number

    def invalid(_):
        raise InvalidReceipt()

    try:
        value = json.loads(
            raw.decode("utf-8"),
            object_pairs_hook=unique,
            parse_constant=invalid,
            parse_float=finite,
        )
        if not isinstance(value, dict):
            raise InvalidReceipt()
        return value
    except (OSError, ValueError, RecursionError, InvalidOperation):
        raise InvalidReceipt() from None


_REDISCOVER = "Discard partial evidence and review a fresh authorized catalog and source baseline."
_CONNECTION = "Check the approved gateway connection and service availability. Do not replay this call."
_ACTIONS = {
    "gateway_connection_config_invalid": "Check the connection file, permissions and approved endpoint.",
    "gateway_authentication_failed": "Check the credential and its gateway authorization before starting a new check.",
    "gateway_endpoint_rejected": "Verify the approved gateway endpoint and host configuration.",
    "gateway_timeout": _CONNECTION,
    "gateway_transport_failed": _CONNECTION,
    "gateway_connection_failed": _CONNECTION,
    "gateway_call_failed_no_retry": _CONNECTION,
    "gateway_result_body_unavailable": "Check the original call outcome before any further operation.",
    "gateway_catalog_invalid": _REDISCOVER,
    "gateway_catalog_unavailable": _REDISCOVER,
    "gateway_publication_changed": _REDISCOVER,
    "contract_publication_unavailable": _REDISCOVER,
    "gateway_tool_not_admitted": _REDISCOVER,
    "gateway_arguments_invalid": "Review the current input contract and required source constraints before submitting a corrected request.",
    "gateway_output_invalid": "Check the current output contract and service response before rediscovery.",
    "source_description_unavailable": "Check service availability and authorization for source descriptions.",
    "invalid_receipt": "Review the input receipt file and regenerate it if incomplete or ambiguous.",
    "field_check_failed": _REDISCOVER,
}


def failure_receipt(command, error):
    from capstone_agent.data_gateway_mcp import GatewayError

    reason = "field_check_failed"
    if isinstance(error, InvalidReceipt):
        reason = "invalid_receipt"
    elif isinstance(error, SourceDescriptionUnavailable):
        reason = "source_description_unavailable"
    elif isinstance(error, GatewayError) and str(error) in _ACTIONS:
        reason = str(error)
    report = dict(
        scope="field_check_stopped",
        command=command,
        stop_reason=reason,
        next_action=_ACTIONS[reason],
        automatic_retry_allowed=False,
        business_data_verified=False,
        production_verified=False,
    )
    if (
        isinstance(error, GatewayError)
        and getattr(error, "result_unknown", False) is True
    ):
        report["result_unknown"] = True
    return report
