"""Check declared source environments through authorized description tools only."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from data_gateway.capability_summary import SOURCE_DESCRIPTION
from scripts.capstone_field_errors import (
    InvalidReceipt,
    SourceDescriptionUnavailable,
    failure_receipt,
    read_receipt,
)
from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint

REVISION_MODES = ("sqlite-v1", "unavailable")

ENVIRONMENTS = (
    "live_production",
    "historical_copy",
    "historical",
    "synthetic",
    "recorded_sample",
)


def description_keys(catalog):
    selected = {}
    for key, tool in catalog["tools"].items():
        meta = tool["progressive"]
        exploration = meta.get("capability", {}).get("semantics", {}).get("exploration")
        if (
            not isinstance(exploration, dict)
            or exploration.get("role") != SOURCE_DESCRIPTION
        ):
            continue
        provider = meta["provider_id"]
        if not provider or provider in selected or exploration.get("arguments") != {}:
            raise ValueError("Ambiguous source description")
        effects = tool.get("annotations") or {}
        if (
            effects.get("readOnlyHint") is not True
            or effects.get("destructiveHint") is not False
            or effects.get("openWorldHint") is not False
        ):
            raise ValueError("Unsafe source description")
        selected[provider] = key
    if len(selected) > 16:
        raise ValueError("Source description budget exceeded")
    return selected


def identity(reply):
    packet = reply.get("structuredContent")
    if (
        reply.get("isError")
        or not isinstance(packet, dict)
        or packet.get("status") != "ok"
    ):
        raise SourceDescriptionUnavailable("Source description unavailable")
    data, origin = packet["data"], packet["provenance"]
    for field in ("source_instance", "service_instance", "data_environment"):
        value = data.get(field)
        if (
            not isinstance(value, str)
            or not value.strip()
            or value != origin.get(field)
        ):
            raise ValueError("Source description and evidence disagree")
    label = data["data_environment"]
    if "driver" in origin and (
        not isinstance(origin["driver"], str) or not origin["driver"].strip()
    ):
        raise ValueError("Invalid driver declaration")
    if label not in (*ENVIRONMENTS, "unknown") or data.get("read_only_api") is not True:
        raise ValueError("Invalid source description")
    basis = "not_declared" if label == "unknown" else "service_configuration"
    if data.get("environment_basis") != basis:
        raise ValueError("Unknown environment basis")
    if "require_read_constraints" in data and (
        type(data["require_read_constraints"]) is not bool
        or (
            data["require_read_constraints"]
            and (label == "unknown" or "read_constraints" not in data)
        )
    ):
        raise ValueError("Invalid read constraint policy")
    if "require_query_ref" in data and type(data["require_query_ref"]) is not bool:
        raise ValueError("Invalid query preflight policy")
    if "source_revision_mode" in data:
        mode = data["source_revision_mode"]
        if mode not in REVISION_MODES or (
            mode == "sqlite-v1" and origin.get("driver") != "sqlite"
        ):
            raise ValueError("Invalid source revision mode")
    if "read_constraints" in data:
        expected = None
        if label != "unknown":
            expected = dict(
                expected_data_environment=label,
                expected_source_sha256=fingerprint(data["source_instance"]),
                expected_service_sha256=fingerprint(data["service_instance"]),
            )
        if data["read_constraints"] != expected:
            raise ValueError("Invalid source read constraints")
    return data["source_instance"], data["service_instance"], label


CATALOG_FIELDS = ("instance", "access_view", "contracts", "publication")


def baseline_sources(baseline, expected):
    """Only accept a successful same-environment receipt, never a partial stop."""
    if (
        not isinstance(baseline, dict)
        or baseline.get("scope") != "declared_sources_only"
        or baseline.get("stop_reason", False) is not None
        or baseline.get("expected_environment") != expected
        or not isinstance(baseline.get("descriptions"), list)
        or not 1 <= len(baseline["descriptions"]) <= 16
    ):
        raise ValueError("Invalid baseline")

    def digest(record, field):
        value = record.get(field + "_sha256")
        if not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value):
            raise ValueError("Invalid baseline fingerprint")
        return value

    for field in CATALOG_FIELDS:
        digest(baseline, field)
    sources = {}
    for row in baseline["descriptions"]:
        if not isinstance(row, dict) or row.get("data_environment") != expected:
            raise ValueError("Invalid baseline environment")
        if (
            "require_read_constraints" in row
            and type(row["require_read_constraints"]) is not bool
        ):
            raise ValueError("Invalid baseline read constraint policy")
        if "require_query_ref" in row and type(row["require_query_ref"]) is not bool:
            raise ValueError("Invalid baseline preflight policy")
        if (
            "source_revision_mode" in row
            and row["source_revision_mode"] not in REVISION_MODES
        ):
            raise ValueError("Invalid baseline revision mode")
        if "driver_sha256" in row:
            digest(row, "driver")
        provider = digest(row, "provider")
        if provider in sources:
            raise ValueError("Duplicate baseline provider")
        sources[provider] = (digest(row, "service"), digest(row, "source"))
    return sources


def read_baseline(path, expected):
    baseline = read_receipt(path)
    try:
        baseline_sources(baseline, expected)
    except ValueError:
        raise InvalidReceipt() from None
    return baseline


def reviewed_description(baseline, provider):
    key = fingerprint(provider)
    return next(
        item for item in baseline["descriptions"] if item["provider_sha256"] == key
    )


def policy_mismatch(baseline, provider, reply):
    """New mandatory guards require a baseline that actually reviewed the policy."""
    row = reviewed_description(baseline, provider)
    packet = reply["structuredContent"]
    data = packet["data"]
    if "driver_sha256" in row and (
        "driver" not in packet["provenance"]
        or fingerprint(packet["provenance"]["driver"]) != row["driver_sha256"]
    ):
        return "driver_changed"
    if (
        "require_read_constraints" in row
        or data.get("require_read_constraints") is True
    ) and data.get("require_read_constraints") is not row.get(
        "require_read_constraints"
    ):
        return "read_constraint_policy_changed"
    if (
        "require_query_ref" in row or data.get("require_query_ref") is True
    ) and data.get("require_query_ref") is not row.get("require_query_ref"):
        return "preflight_policy_changed"
    if (
        "source_revision_mode" in row
        and data.get("source_revision_mode") != row["source_revision_mode"]
    ):
        return "source_revision_mode_changed"
    return None


def catalog_mismatch(report, baseline):
    for field in CATALOG_FIELDS:
        key = field + "_sha256"
        if report[key] != baseline[key]:
            return field + "_mismatch"
    return None


def select_target(catalog, expected, baseline, source_sha256, service_sha256=None):
    """Resolve a reviewed target without contacting any upstream service."""
    pinned = baseline_sources(baseline, expected)
    mismatch = catalog_mismatch(catalog_receipt(catalog), baseline)
    if mismatch:
        return mismatch, None
    providers = {fingerprint(p): p for p in description_keys(catalog)}
    if set(providers) != set(pinned):
        return "providers_mismatch", None
    matches = [
        (providers[key], service, source)
        for key, (service, source) in pinned.items()
        if source == source_sha256
        and (service_sha256 is None or service == service_sha256)
    ]
    if len(matches) != 1:
        return "ambiguous_target" if matches else "target_unavailable", None
    return "ok", matches[0]


async def check_sources(client, expected, baseline=None):
    if expected not in ENVIRONMENTS:
        raise ValueError("Expected environment must be known")
    pinned = baseline_sources(baseline, expected) if baseline is not None else None
    catalog = await client.prepare()
    report = catalog_receipt(catalog)

    def stop(reason):
        return dict(
            **report,
            expected_environment=expected,
            baseline_matched=False,
            stop_reason=reason,
        )

    if pinned is not None:
        mismatch = catalog_mismatch(report, baseline)
        if mismatch:
            return stop(mismatch)
    selected = description_keys(catalog)
    if pinned is not None and {fingerprint(p) for p in selected} != set(pinned):
        return stop("providers_mismatch")
    if selected:
        schemas = await client.exact_contracts(list(selected.values()), catalog)
        for key in selected.values():
            schema = schemas[key]["inputSchema"]
            if (
                schema.get("type") != "object"
                or schema.get("properties")
                or schema.get("required")
            ):
                raise ValueError("Source description must take no parameters")
    services = {}
    sources = {}
    observations = []
    for provider, key in sorted(selected.items()):
        reply = await client.call(key, {}, catalog)
        source, service, label = identity(reply)
        data = reply["structuredContent"]["data"]
        if pinned is not None:
            expected_service, expected_source = pinned[fingerprint(provider)]
            if fingerprint(service) != expected_service:
                return stop("service_instance_mismatch")
            if fingerprint(source) != expected_source:
                return stop("source_instance_mismatch")
            if mismatch := policy_mismatch(baseline, provider, reply):
                return stop(mismatch)
            if label != expected:
                return stop(
                    "environment_unknown"
                    if label == "unknown"
                    else "environment_mismatch"
                )
        if services.setdefault(service, (source, label)) != (source, label):
            raise ValueError("Service identity conflict")
        if sources.setdefault(source, label) != label:
            raise ValueError("Source environment conflict")
        origin = reply["structuredContent"]["provenance"]
        observations.append(
            dict(
                provider_sha256=fingerprint(provider),
                service_sha256=fingerprint(service),
                source_sha256=fingerprint(source),
                data_environment=label,
                **(
                    {"driver_sha256": fingerprint(origin["driver"])}
                    if "driver" in origin
                    else {}
                ),
                **{
                    key: data[key]
                    for key in (
                        "require_query_ref",
                        "require_read_constraints",
                        "source_revision_mode",
                    )
                    if key in data
                },
            )
        )
    if selected:
        current = catalog_receipt(await client.prepare())
        if mismatch := catalog_mismatch(current, report):
            return stop(mismatch)
    reason = None
    if not observations:
        reason = "no_source_description"
    elif "unknown" in sources.values():
        reason = "environment_unknown"
    elif set(sources.values()) != {expected}:
        reason = "environment_mismatch"
    return dict(
        **{k: v for k, v in report.items() if k != "scope"},
        scope="declared_sources_only",
        expected_environment=expected,
        providers_without_description=report["visible_providers"] - len(selected),
        distinct_service_ids=len(services),
        distinct_source_ids=len(sources),
        descriptions=observations,
        stop_reason=reason,
        baseline_matched=True if pinned is not None else None,
        independent_evidence_verified=False,
        coverage_verified=False,
        freshness_verified=False,
    )


if __name__ == "__main__":
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--expect", required=True, choices=ENVIRONMENTS)
    parser.add_argument(
        "--baseline",
        type=Path,
        help="Previously reviewed source receipt for this target",
    )
    args = parser.parse_args()
    try:
        baseline = (
            read_baseline(args.baseline, args.expect)
            if args.baseline is not None
            else None
        )
        result = asyncio.run(
            check_sources(
                DataGatewayMcp(args.connection, POLICY), args.expect, baseline
            )
        )
    except Exception as error:
        result = failure_receipt("sources", error)
    print(json.dumps(result, indent=2))
    if result["stop_reason"]:
        raise SystemExit(2)
