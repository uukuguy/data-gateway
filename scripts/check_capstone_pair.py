"""Check for one authorized directory/query pair without reading business records."""

import argparse
import asyncio
import json
from pathlib import Path

from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint
from scripts.capstone_role_routes import (
    QUERY_FIELDS,
    path_from_catalog,
    validate_route,
)
from scripts.check_capstone_sources import (
    ENVIRONMENTS,
    baseline_sources,
    catalog_mismatch,
    description_keys,
    identity,
    policy_mismatch,
)

DIRECTORY_ROLES = ("object-types/1", "object-search/1")
DIRECTORY_FIELDS = (set(), {"object_type", "object_id"})


def select_pair(catalog, baseline, expected, source_sha256=None):
    pinned = baseline_sources(baseline, expected)
    reason = catalog_mismatch(catalog_receipt(catalog), baseline)
    if reason:
        return reason, None
    providers = {fingerprint(p): p for p in description_keys(catalog)}
    if set(providers) != set(pinned):
        return "providers_mismatch", None
    sources = {source for _, source in pinned.values()}
    if source_sha256 is None:
        if len(sources) != 1:
            return "source_selection_required", None
        source_sha256 = next(iter(sources))
    eligible = {
        providers[k]: (service, source)
        for k, (service, source) in pinned.items()
        if source == source_sha256
    }
    directory = path_from_catalog(catalog, roles=DIRECTORY_ROLES, eligible=eligible)
    query = path_from_catalog(catalog, eligible=eligible)
    if not directory or not query:
        return "no_unique_pair", None

    def bind(route):
        provider = catalog["tools"][route[0]]["progressive"]["provider_id"]
        return route, *eligible[provider]

    pair = (bind(directory), bind(query))
    if pair[0][1] == pair[1][1]:
        return "same_service", None
    return "ok", pair


async def resolve_pair(
    client,
    catalog,
    baseline,
    expected,
    source_sha256=None,
    *,
    require_source_revision=False,
    expected_driver=None,
):
    reason, pair = select_pair(catalog, baseline, expected, source_sha256)
    if not pair:
        return reason, None
    for (route, _, _), fields in zip(
        pair, (DIRECTORY_FIELDS, QUERY_FIELDS), strict=True
    ):
        if require_source_revision:
            fields = tuple(field | {"expected_source_revision"} for field in fields)
        status, checked = await validate_route(client, catalog, route, fields)
        if not checked:
            return status, None
    resolved = []
    drivers = set()
    for route, service_digest, source_digest in pair:
        reply = await client.call(route[0], {}, catalog)
        source, service, label = identity(reply)
        if label != expected or (fingerprint(source), fingerprint(service)) != (
            source_digest,
            service_digest,
        ):
            return "target_identity_changed", None
        provider = catalog["tools"][route[0]]["progressive"]["provider_id"]
        if mismatch := policy_mismatch(baseline, provider, reply):
            return mismatch, None
        driver = reply["structuredContent"]["provenance"].get("driver")
        if expected_driver is not None and driver != expected_driver:
            return "driver_mismatch" if driver else "driver_unavailable", None
        drivers.add(driver)
        if (
            require_source_revision
            and reply["structuredContent"]["data"].get("source_revision_mode")
            != "sqlite-v1"
        ):
            return "source_revision_unavailable", None
        constraints = reply["structuredContent"]["data"].get("read_constraints")
        if not constraints:
            return "read_constraints_unavailable", None
        resolved.append((route, source, service, constraints))
    if len(drivers) != 1:
        return "pair_driver_mismatch", None
    if catalog_receipt(await client.prepare()) != catalog_receipt(catalog):
        return "catalog_changed", None
    return "ok", resolved


async def check(
    client,
    baseline,
    expected,
    source_sha256=None,
    *,
    require_source_revision=False,
    expected_driver=None,
):
    catalog = await client.prepare()
    reason, pair = await resolve_pair(
        client,
        catalog,
        baseline,
        expected,
        source_sha256,
        require_source_revision=require_source_revision,
        expected_driver=expected_driver,
    )
    return dict(
        scope="declared_service_pair_only",
        pair_found=bool(pair),
        source_revision_required=require_source_revision,
        expected_driver=expected_driver,
        stop_reason=None if pair else reason,
        business_data_verified=False,
        independent_evidence_verified=False,
        production_verified=False,
    )


if __name__ == "__main__":
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--expect", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--source-sha256")
    parser.add_argument("--expect-driver", choices=("sqlite", "dameng"))
    parser.add_argument(
        "--require-source-revision",
        action="store_true",
        help="Require both services to declare compatible revision guards before reading records",
    )
    args = parser.parse_args()
    try:
        result = asyncio.run(
            check(
                DataGatewayMcp(args.connection, POLICY),
                json.loads(args.baseline.read_text(encoding="utf-8")),
                args.expect,
                args.source_sha256,
                require_source_revision=args.require_source_revision,
                expected_driver=args.expect_driver,
            )
        )
    except Exception:
        raise SystemExit(
            "Pair check failed. Discard partial evidence and rediscover."
        ) from None
    print(json.dumps(result, indent=2))
    if not result["pair_found"]:
        raise SystemExit(2)
