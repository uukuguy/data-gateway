"""Check declared source environments through authorized description tools only."""

import argparse
import asyncio
import json
from pathlib import Path

from data_gateway.capability_summary import SOURCE_DESCRIPTION
from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint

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
    packet = reply["structuredContent"]
    if reply.get("isError") or packet.get("status") != "ok":
        raise ValueError("Source description unavailable")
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
    if label not in (*ENVIRONMENTS, "unknown") or data.get("read_only_api") is not True:
        raise ValueError("Invalid source description")
    basis = "not_declared" if label == "unknown" else "service_configuration"
    if data.get("environment_basis") != basis:
        raise ValueError("Unknown environment basis")
    return data["source_instance"], data["service_instance"], label


async def check_sources(client, expected):
    if expected not in ENVIRONMENTS:
        raise ValueError("Expected environment must be known")
    catalog = await client.prepare()
    report = catalog_receipt(catalog)
    selected = description_keys(catalog)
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
        source, service, label = identity(await client.call(key, {}, catalog))
        if services.setdefault(service, (source, label)) != (source, label):
            raise ValueError("Service identity conflict")
        if sources.setdefault(source, label) != label:
            raise ValueError("Source environment conflict")
        observations.append(
            dict(
                provider_sha256=fingerprint(provider),
                service_sha256=fingerprint(service),
                source_sha256=fingerprint(source),
                data_environment=label,
            )
        )
    if selected and catalog_receipt(await client.prepare()) != report:
        raise ValueError("Authorized catalog changed during discovery")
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
        independent_evidence_verified=False,
        coverage_verified=False,
        freshness_verified=False,
    )


if __name__ == "__main__":
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--expect", required=True, choices=ENVIRONMENTS)
    args = parser.parse_args()
    try:
        result = asyncio.run(
            check_sources(DataGatewayMcp(args.connection, POLICY), args.expect)
        )
    except Exception:
        raise SystemExit(
            "Source discovery failed. Discard partial evidence and rediscover."
        ) from None
    print(json.dumps(result, indent=2))
    if result["stop_reason"]:
        raise SystemExit(2)
