"""Check for one authorized directory/query pair without reading business records."""

import argparse
import asyncio
from collections import Counter
import json
import re
from pathlib import Path

from scripts.capstone_field_errors import failure_receipt
from scripts.capstone_metadata import (
    EvidenceRevision,
    object_mapping,
    unavailable_reason,
)
from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint
from scripts.capstone_role_routes import (
    QUERY_FIELDS,
    QUERY_ROLES,
    path_from_catalog,
    validate_route,
)
from scripts.check_capstone_sources import (
    ENVIRONMENTS,
    read_baseline,
    baseline_sources,
    catalog_mismatch,
    description_keys,
    identity,
    policy_mismatch,
    reviewed_description,
)

PURPOSES = ("metadata", "preflight", "full")
DIRECTORY_ROLES = ("object-types/1", "object-search/1")
DIRECTORY_FIELDS = (set(), {"object_type", "object_id"})


def add_pair_selection(parser):
    parser.add_argument(
        "--pair-services",
        nargs=2,
        metavar=("DIRECTORY_SHA256", "QUERY_SHA256"),
        help="Restrict selection to two reviewed service fingerprints on the same source, directory first",
    )


def reviewed_sources(catalog, baseline, expected):
    pinned = baseline_sources(baseline, expected)
    reason = catalog_mismatch(catalog_receipt(catalog), baseline)
    if reason:
        return reason, None
    providers = {fingerprint(p): p for p in description_keys(catalog)}
    if set(providers) != set(pinned):
        return "providers_mismatch", None
    sources = {}
    for key, (service, source) in pinned.items():
        sources.setdefault(source, {})[providers[key]] = (service, source)
    return "ok", sources


def reviewed_providers(catalog, baseline, expected, source_sha256):
    reason, sources = reviewed_sources(catalog, baseline, expected)
    if sources is None:
        return reason, None
    if source_sha256 is None:
        if len(sources) != 1:
            return "source_selection_required", None
        source_sha256 = next(iter(sources))
    return "ok", sources.get(source_sha256, {})


def role_paths(purpose):
    if purpose not in PURPOSES:
        raise ValueError("Unknown pair purpose")
    directory = DIRECTORY_ROLES if purpose == "full" else DIRECTORY_ROLES[:1]
    depth = {"metadata": 2, "preflight": 3, "full": 4}[purpose]
    return directory, QUERY_ROLES[:depth]


def candidate_services(catalog, eligible, purpose):
    """Role hints only. No service calls or proof of matching contracts."""
    counts = Counter(service for service, _ in eligible.values())
    directory, query = (
        {
            service
            for provider, (service, _) in eligible.items()
            if counts[service] == 1
            and path_from_catalog(catalog, provider_id=provider, roles=roles)
        }
        for roles in role_paths(purpose)
    )
    return dict(
        directory=sorted(d for d in directory if query - {d}),
        query=sorted(q for q in query if directory - {q}),
    )


def role_hints(catalog, eligible, purpose):
    """Count same-source role combinations, without validating or switching routes."""
    counts = {}
    for mode in PURPOSES:
        options = candidate_services(catalog, eligible, mode)
        if mode == purpose:
            selected = options
        counts[mode] = sum(
            d != q for d in options["directory"] for q in options["query"]
        )
    return dict(candidate_services=selected, role_pair_counts=counts)


def candidate_sources(catalog, sources, purpose):
    """Keep same-source choices separate, including sources without any pair."""
    result = []
    for source, eligible in sorted(sources.items()):
        hints = role_hints(catalog, eligible, purpose)
        result.append(
            dict(
                source_sha256=source,
                pair_count=hints["role_pair_counts"][purpose],
                **hints,
            )
        )
    return result


def select_pair(
    catalog,
    baseline,
    expected,
    source_sha256=None,
    *,
    purpose="full",
    pair_services=None,
):
    """Select a unique role path for the requested operation, never fall back on failure."""
    directory_roles, query_roles = role_paths(purpose)
    reason, eligible = reviewed_providers(catalog, baseline, expected, source_sha256)
    if eligible is None:
        return reason, None
    directories = candidates = set(eligible)
    if pair_services is not None:
        if (
            not isinstance(pair_services, (tuple, list))
            or len(pair_services) != 2
            or not all(
                isinstance(s, str) and re.fullmatch("[0-9a-f]{64}", s)
                for s in pair_services
            )
        ):
            return "invalid_pair_selection", None
        if pair_services[0] == pair_services[1]:
            return "same_service", None
        directories, candidates = (
            {p for p, (service, _) in eligible.items() if service == selected}
            for selected in pair_services
        )
        if not directories or not candidates:
            return "pair_selection_mismatch", None
        if len(directories) != 1 or len(candidates) != 1:
            return "ambiguous_service_identity", None
    directory = path_from_catalog(catalog, roles=directory_roles, eligible=directories)
    if not directory:
        return "no_unique_pair", None
    # Directory schema tools cannot stand in for a second provider.
    if purpose != "full":
        candidates = candidates - {
            catalog["tools"][directory[0]]["progressive"]["provider_id"]
        }
    query = path_from_catalog(catalog, roles=query_roles, eligible=candidates)
    if not query:
        return "no_unique_pair", None

    def bind(route):
        provider = catalog["tools"][route[0]]["progressive"]["provider_id"]
        return route, *eligible[provider]

    pair = (bind(directory), bind(query))
    if pair[0][1] == pair[1][1]:
        return "same_service", None
    counts = Counter(service for service, _ in eligible.values())
    if any(counts[service] != 1 for _, service, _ in pair):
        return "ambiguous_service_identity", None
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
    purpose="full",
    pair_services=None,
):
    reason, pair = select_pair(
        catalog,
        baseline,
        expected,
        source_sha256,
        purpose=purpose,
        pair_services=pair_services,
    )
    if not pair:
        return reason, None
    for (route, _, _), fields in zip(
        pair, (DIRECTORY_FIELDS, QUERY_FIELDS), strict=True
    ):
        fields = fields[: len(route) - 1]
        if require_source_revision:
            fields = tuple(field | {"expected_source_revision"} for field in fields)
        status, checked = await validate_route(
            client, catalog, route, fields, baseline=baseline
        )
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


def object_options(data):
    """Project selectable directory identifiers, never physical names or records."""
    types = data.get("object_types")
    if not isinstance(types, list):
        return None
    options = []
    seen = set()
    for item in types:
        if not isinstance(item, dict) or type(item.get("queryable")) is not bool:
            return None
        kind = item.get("object_type")
        if (
            not isinstance(kind, str)
            or not re.fullmatch(r"\w[\w.-]{0,127}", kind)
            or kind in seen
        ):
            return None
        seen.add(kind)
        if not item["queryable"]:
            continue
        label = item.get("label")
        if (
            not isinstance(label, str)
            or not label.strip()
            or not label.isprintable()
            or len(label) > 128
        ):
            return None
        if object_mapping(data, kind, None)[0] != "ok":
            return None
        edges = item.get("direct_relations")
        if not isinstance(edges, list):
            return None
        relations = {}
        for edge in edges:
            if not isinstance(edge, dict):
                return None
            name = edge.get("relation")
            status = edge.get("schema_status")
            if (
                not isinstance(name, str)
                or not re.fullmatch(r"\w[\w.-]{0,127}", name)
                or name in relations
                or status
                not in (
                    "schema_ready",
                    "relation_field_missing",
                    "targets_incomplete",
                    "targets_unavailable",
                )
            ):
                return None
            if status == "schema_ready" and object_mapping(data, kind, name)[0] != "ok":
                return None
            relations[name] = status
        options.append(dict(object_type=kind, label=label, relations=relations))
    return options


async def directory_options(client, catalog, pair, baseline, expected, driver):
    route, source, service, guards = pair[0]
    reply = await client.call(route[1], dict(guards), catalog)
    packet = reply["structuredContent"]
    if reply.get("isError") or packet.get("status") != "ok":
        return "directory_metadata_failed", None
    origin = packet["provenance"]
    if any(
        origin.get(key) != value
        for key, value in dict(
            source_instance=source,
            service_instance=service,
            data_environment=expected,
            driver=driver,
        ).items()
    ):
        return "target_identity_changed", None
    data = packet["data"]
    status, report = directory_report(data, pair, baseline, expected, driver)
    if report is None:
        return status, None
    if mismatch := catalog_mismatch(catalog_receipt(await client.prepare()), baseline):
        return mismatch, None
    return "ok", report


def directory_report(data, pair, baseline, expected, driver):
    """Build the same receipt from a fresh directory read before using any mapping."""
    _, source, service, _ = pair[0]
    binding = dict(
        baseline_sha256=fingerprint(baseline),
        source_sha256=fingerprint(source),
        directory_service_sha256=fingerprint(service),
        service_sha256=fingerprint(pair[1][2]),
        data_environment=expected,
        driver=driver,
        source_revision_bound=driver == "sqlite",
    )
    if driver == "sqlite":
        try:
            EvidenceRevision().observe(data)
        except ValueError:
            return "source_revision_invalid", None
        binding["revision_sha256"] = fingerprint(data["source_revision"])
    options = object_options(data)
    if options is None:
        return "invalid_object_mapping", None
    return "ok", dict(
        scope="authorized_directory_metadata_only",
        pair_found=True,
        source_revision_required=driver == "sqlite",
        expected_driver=driver,
        stop_reason=None,
        business_data_verified=False,
        independent_evidence_verified=False,
        production_verified=False,
        directory_mapping_sha256=fingerprint(data["object_types"]),
        object_types=options,
        unavailable_type_counts=dict(
            Counter(
                unavailable_reason(item)
                for item in data["object_types"]
                if not item["queryable"]
            )
        ),
        evidence_binding=binding,
        query_schema_checked=False,
        relationship_verified=False,
    )


async def check(
    client,
    baseline,
    expected,
    source_sha256=None,
    *,
    require_source_revision=False,
    expected_driver=None,
    list_objects=False,
    pair_services=None,
    purpose=None,
):
    if purpose is None:
        purpose = "metadata" if list_objects else "full"
    if purpose not in PURPOSES or (list_objects and purpose != "metadata"):
        raise ValueError("Invalid pair purpose for this operation")
    if list_objects:
        if expected_driver not in ("sqlite", "dameng"):
            raise ValueError("Listing objects requires an explicit driver")
        require_source_revision = require_source_revision or expected_driver == "sqlite"
    catalog = await client.prepare()
    reason, pair = await resolve_pair(
        client,
        catalog,
        baseline,
        expected,
        source_sha256,
        require_source_revision=require_source_revision,
        expected_driver=expected_driver,
        purpose=purpose,
        pair_services=pair_services,
    )
    report = dict(
        scope="declared_service_pair_only",
        requested_purpose=purpose,
        pair_found=bool(pair),
        source_revision_required=require_source_revision,
        expected_driver=expected_driver,
        stop_reason=None if pair else reason,
        business_data_verified=False,
        independent_evidence_verified=False,
        production_verified=False,
    )

    if reason in (
        "publication_mismatch",
        "preflight_contract_mismatch",
        "preflight_policy_changed",
        "read_constraint_contract_mismatch",
        "read_constraint_policy_changed",
    ):
        report["next_action"] = (
            "Review the service policy, refresh the published tool contracts and obtain a new source baseline."
        )
    if reason == "source_selection_required" and pair_services is None:
        _, sources = reviewed_sources(catalog, baseline, expected)
        report["candidate_sources"] = candidate_sources(catalog, sources, purpose)
        report["next_action"] = (
            "Review the source and service fingerprints before specifying --source-sha256. "
            "Role hints do not verify contracts or source identity."
            if any(row["pair_count"] for row in report["candidate_sources"])
            else "No source has a distinct service pair for this operation. Check published roles and service identities."
        )
    if reason == "no_unique_pair" and pair_services is None:
        _, eligible = reviewed_providers(catalog, baseline, expected, source_sha256)
        if eligible:
            report.update(role_hints(catalog, eligible, purpose))
            report["next_action"] = (
                "Review the service fingerprints and specify --pair-services for this purpose."
                if report["role_pair_counts"][purpose]
                else "Check the published roles, authorized scope and service identities for the requested purpose. No alternate route was selected."
            )
    if pair and not list_objects:
        directory, query = (
            reviewed_description(
                baseline, catalog["tools"][route[0]]["progressive"]["provider_id"]
            )
            for route, _, _, _ in pair
        )
        report["checked_policy"] = dict(
            directory_requires_read_constraints=directory.get(
                "require_read_constraints"
            ),
            query_requires_read_constraints=query.get("require_read_constraints"),
        )
        if purpose == "full":
            report["checked_policy"]["execution_requires_query_ref"] = query.get(
                "require_query_ref"
            )
    if pair and pair_services is not None:
        report["selected_services"] = dict(
            directory=fingerprint(pair[0][2]), query=fingerprint(pair[1][2])
        )
    if list_objects and pair:
        status, options = await directory_options(
            client, catalog, pair, baseline, expected, expected_driver
        )
        if options is None:
            report["stop_reason"] = status
        else:
            return options
    return report


if __name__ == "__main__":
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--expect", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--source-sha256")
    parser.add_argument(
        "--purpose",
        choices=PURPOSES,
        help="Check only the requested role contracts and service descriptions. Default full, or metadata with --list-objects.",
    )
    add_pair_selection(parser)
    parser.add_argument("--expect-driver", choices=("sqlite", "dameng"))
    parser.add_argument(
        "--require-source-revision",
        action="store_true",
        help="Require both services to declare compatible revision guards before reading records",
    )
    parser.add_argument(
        "--list-objects",
        action="store_true",
        help="List queryable types, relation status and counts by unavailability reason without reading records",
    )
    args = parser.parse_args()
    if args.list_objects and args.purpose not in (None, "metadata"):
        parser.error("--list-objects only supports --purpose metadata")
    if args.list_objects and not args.expect_driver:
        parser.error("--list-objects requires --expect-driver")
    try:
        baseline = read_baseline(args.baseline, args.expect)
        result = asyncio.run(
            check(
                DataGatewayMcp(args.connection, POLICY),
                baseline,
                args.expect,
                args.source_sha256,
                require_source_revision=args.require_source_revision,
                expected_driver=args.expect_driver,
                list_objects=args.list_objects,
                purpose=args.purpose,
                pair_services=args.pair_services,
            )
        )
    except Exception as error:
        result = failure_receipt("pair", error)
    print(json.dumps(result, indent=2, ensure_ascii=False))
    if result["stop_reason"]:
        raise SystemExit(2)
