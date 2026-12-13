"""Discover authorized schemas. Only --verify-synthetic reads synthetic records."""

import argparse
import asyncio
import json
import re
from pathlib import Path

from grid_database.database.declared_types import numeric_type, temporal_kind
from scripts.capstone_field_errors import failure_receipt, read_receipt
from scripts import capstone_field_terms as clues
from scripts.capstone_metadata import EvidenceRevision, local_time_key, object_mapping
from scripts.capstone_query_plan import check_plan
from scripts.capstone_role_routes import (
    QUERY_ROLES,
    path_from_catalog,
    validate_contracts,
    reviewed_contract_policies,
)
from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint
from scripts.check_capstone_pair import (
    add_pair_selection,
    directory_report,
    resolve_pair,
)
from scripts.check_capstone_sources import (
    ENVIRONMENTS,
    read_baseline,
    baseline_sources,
    catalog_mismatch,
    identity,
    policy_mismatch,
    select_target,
)


def verified_matches(table, schema, terms, driver):
    """Recheck physical names. Comments are provider-reported hints only."""
    matches = table.get("metadata_matches")
    if (
        table.get("business_semantics_verified") is not False
        or not isinstance(matches, list)
        or len(matches) != len(terms)
    ):
        return False
    names = {c["name"] for c in schema["columns"]}
    for index, (term, hit) in enumerate(zip(terms, matches, strict=True)):
        if (
            not isinstance(hit, dict)
            or type(hit.get("term_index")) is not int
            or hit["term_index"] != index
        ):
            return False
        kind = hit.get("matched_on")
        needle = term.strip().casefold()
        if kind in ("column_name", "column_comment"):
            column = hit.get("column")
            if not isinstance(column, str) or column not in names:
                return False
            if kind == "column_name" and needle not in column.casefold():
                return False
        elif kind == "table_name":
            if needle not in schema["table"].casefold():
                return False
        elif kind != "table_comment":
            return False
        if kind.endswith("_comment") and driver != "dameng":
            return False
    return True


async def check_relation_targets(read, describe, source_schema, targets):
    """Check every declared target within the same authorization and revision."""
    schemas = {source_schema["table_ref"]: source_schema}
    checked = {}
    for kind, (table, fields) in targets.items():
        if table not in schemas:
            status, schema = await read_definition(read, describe, table)
            if schema is None:
                if status in ("metadata_read_failed", "table_mismatch"):
                    return "relation_target_unavailable", None
                return status, None
            schemas[table] = schema
        schema = schemas[table]
        if not set(fields).issubset(column["name"] for column in schema["columns"]):
            return "relation_target_fields_missing", None
        checked[kind] = [table, fields, schema["columns"], schema["primary_key"]]
    return "ok", fingerprint(checked)


def reviewed_services(binding, baseline, expected, source_sha256, pair_services):
    """Pin both instances before dispatch, without selecting among multiple sources."""
    source = binding.get("source_sha256")
    services = (binding.get("directory_service_sha256"), binding.get("service_sha256"))
    pinned = baseline_sources(baseline, expected).values()
    if (
        (source_sha256 is not None and source_sha256 != source)
        or (pair_services is not None and tuple(pair_services) != services)
        or services[0] == services[1]
        or any((service, source) not in pinned for service in services)
    ):
        return None
    return services


async def discover(
    client,
    baseline,
    expected,
    source_sha256,
    service_sha256,
    driver,
    query="",
    *,
    required_columns=None,
    metadata_terms=None,
    numeric_field=None,
    time_field=None,
    exact_numeric_field=None,
    exact_time_field=None,
    unique_numeric_field=False,
    unique_time_field=False,
    numeric_terms=None,
    calendar_terms=None,
    preflight=None,
    window=None,
    with_counts=False,
    verify_synthetic=False,
    reference=None,
    from_pair=False,
    object_type=None,
    relation=None,
    directory_receipt=None,
    schema_receipt=None,
    foreign_key_target=None,
    require_relation_fk=False,
    pair_services=None,
    exact_table=None,
):
    """Return a schema to the caller only after rechecking the authorized view."""
    if exact_table is not None:
        if (
            query
            or object_type is not None
            or not isinstance(exact_table, str)
            or not all(exact_table.partition(".")[::2])
            or "\x00" in exact_table
        ):
            raise ValueError(
                "Supply one exact qualified table reference instead of a search or object type"
            )
        query = exact_table
    if pair_services is not None and not from_pair:
        raise ValueError("Service pair selection requires paired discovery")
    join_check = foreign_key_target is not None or require_relation_fk
    if require_relation_fk and (
        relation is None
        or foreign_key_target is not None
        or preflight is not None
        or verify_synthetic
    ):
        raise ValueError(
            "Relation FK preflight requires one directory relation and no target override or aggregate"
        )
    if foreign_key_target is not None and (
        not isinstance(foreign_key_target, str)
        or not all(foreign_key_target.partition(".")[::2])
        or "\x00" in foreign_key_target
        or len(foreign_key_target) > 512
        or preflight is not None
        or relation is not None
        or verify_synthetic
    ):
        raise ValueError(
            "Use one fully qualified foreign key target without aggregation or directory relation"
        )
    if schema_receipt is not None:
        if not preflight:
            raise ValueError("A reviewed schema requires aggregate preflight")
        if (
            not isinstance(schema_receipt, dict)
            or schema_receipt.get("scope") != "authorized_table_metadata_only"
            or schema_receipt.get("stop_reason", False) is not None
            or not isinstance(schema_receipt.get("evidence_binding"), dict)
        ):
            return "schema_receipt_mismatch", None
        reviewed = schema_receipt["evidence_binding"]
        if (
            reviewed.get("baseline_sha256") != fingerprint(baseline)
            or reviewed.get("data_environment") != expected
            or reviewed.get("driver") != driver
            or (
                source_sha256 is not None
                and reviewed.get("source_sha256") != source_sha256
            )
            or (
                service_sha256 is not None
                and reviewed.get("service_sha256") != service_sha256
            )
            or ("directory_service_sha256" in reviewed) != from_pair
        ):
            return "schema_receipt_mismatch", None
        if from_pair:
            pair_services = reviewed_services(
                reviewed, baseline, expected, source_sha256, pair_services
            )
            if pair_services is None:
                return "schema_receipt_mismatch", None
    if directory_receipt is not None:
        if not from_pair or object_type is None:
            raise ValueError("Directory receipts require paired object discovery")
        if (
            not isinstance(directory_receipt, dict)
            or directory_receipt.get("scope") != "authorized_directory_metadata_only"
            or directory_receipt.get("stop_reason", False) is not None
            or directory_receipt.get("pair_found") is not True
            or directory_receipt.get("expected_driver") != driver
            or not isinstance(directory_receipt.get("evidence_binding"), dict)
            or directory_receipt["evidence_binding"].get("baseline_sha256")
            != fingerprint(baseline)
        ):
            return "directory_receipt_mismatch", None
        binding = directory_receipt["evidence_binding"]
        if (
            binding.get("data_environment") != expected
            or binding.get("driver") != driver
        ):
            return "directory_receipt_mismatch", None
        pair_services = reviewed_services(
            binding, baseline, expected, source_sha256, pair_services
        )
        if pair_services is None:
            return "directory_receipt_mismatch", None
    if relation is not None and object_type is None:
        raise ValueError("A relation requires an object type")
    if object_type is not None and (
        not from_pair
        or query
        or metadata_terms
        or required_columns
        or any(
            not isinstance(x, str) or not x.strip() or len(x) > 128
            for x in (object_type, relation)
            if x is not None
        )
    ):
        raise ValueError(
            "Object mapping requires a pair and replaces table search criteria"
        )
    if from_pair and (service_sha256 is not None or verify_synthetic):
        raise ValueError("Pair discovery cannot override a service or execute queries")
    if reference is not None and not verify_synthetic:
        raise ValueError("A reference requires explicit synthetic verification")
    if verify_synthetic and (
        expected != "synthetic" or driver != "sqlite" or not preflight or window is None
    ):
        raise ValueError(
            "Recomputation requires synthetic SQLite, a preflight and a time window"
        )
    if type(with_counts) is not bool or (
        with_counts and (not preflight or window is None or verify_synthetic)
    ):
        raise ValueError(
            "Window counts require an aggregate preflight with a window, without synthetic execution"
        )
    options = clues.field_options(numeric_terms, calendar_terms)
    inferred = set()
    exact_fields = {}
    for kind, enabled, fragment, name in (
        ("numeric", unique_numeric_field, numeric_field, exact_numeric_field),
        ("time", unique_time_field, time_field, exact_time_field),
    ):
        if type(enabled) is not bool:
            raise ValueError("Expected a boolean type-only field selection")
        if sum((enabled, fragment is not None, name is not None, kind in options)) > 1:
            raise ValueError("Choose one field selection method per type")
        if enabled:
            inferred.add(kind)
        if name is not None:
            exact_fields[kind] = name
    if (inferred or options) and verify_synthetic:
        raise ValueError(
            "Inferred field selection supports metadata and preflight only"
        )
    numeric_field = exact_fields.get("numeric", numeric_field)
    time_field = exact_fields.get("time", time_field)
    if preflight is not None:
        if preflight not in ("sum", "avg", "min", "max") or (
            numeric_field is None
            and not unique_numeric_field
            and "numeric" not in options
        ):
            raise ValueError("Aggregate preflight requires a numeric field")
        if (time_field is None and not unique_time_field and "time" not in options) != (
            window is None
        ):
            raise ValueError(
                "Supply both a time field and an explicit half-open window"
            )
    if window is not None:
        if preflight is None or not isinstance(window, list) or len(window) != 2:
            raise ValueError("A window requires an aggregate preflight and two bounds")
        start, end = map(local_time_key, window)
        if start >= end:
            raise ValueError("Expected increasing source-local bounds without offsets")
    requirements = {
        kind: fragment if kind in exact_fields else fragment.strip().casefold()
        for kind, fragment in (("numeric", numeric_field), ("time", time_field))
        if isinstance(fragment, str)
    }
    if any(
        value is not None
        and (
            not isinstance(value, str)
            or not value.strip()
            or len(value) > 128
            or "\x00" in value
        )
        for value in (numeric_field, time_field)
    ):
        raise ValueError("Invalid field name or fragment")
    if len(set(exact_fields.values())) != len(exact_fields):
        raise ValueError("Numeric and time fields must be distinct")
    if (
        query == ""
        and object_type is None
        and required_columns is None
        and not exact_fields
        and metadata_terms is None
        and (requirements or options)
    ):
        # Reuse the authorized metadata index before pagination. A name or
        # comment hit is only a lead. match_fields still checks actual columns.
        names = [
            *requirements.values(),
            *(term for terms in options.values() for term in terms),
        ]
        metadata_terms = list({term.casefold(): term for term in names}.values())
        if len(metadata_terms) > 5:
            raise ValueError(
                "Use a narrower table search for more than five column clues"
            )
        if any(len(term) > 64 for term in metadata_terms):
            raise ValueError(
                "Field-only search requires fragments up to 64 characters or another search criterion"
            )
    if (
        driver not in ("sqlite", "dameng")
        or not isinstance(query, str)
        or (
            not query.strip()
            and not required_columns
            and not exact_fields
            and not metadata_terms
            and object_type is None
        )
        or (
            metadata_terms is not None
            and (
                not isinstance(metadata_terms, list)
                or not 1 <= len(metadata_terms) <= 5
                or any(
                    not isinstance(t, str)
                    or not t.strip()
                    or len(t) > 64
                    or "\x00" in t
                    for t in metadata_terms
                )
                or len({t.strip().casefold() for t in metadata_terms})
                != len(metadata_terms)
            )
        )
        or (
            required_columns is not None
            and (
                not isinstance(required_columns, list)
                or not 1 <= len(required_columns) <= 8
                or any(
                    not isinstance(n, str)
                    or not n.strip()
                    or len(n) > 128
                    or "\x00" in n
                    for n in required_columns
                )
                or len(set(required_columns)) != len(required_columns)
            )
        )
    ):
        raise ValueError(
            "Supply a driver and a table search or column names or keywords"
        )
    # Only named criteria may initiate a catalog search. A type is a local
    # constraint over the complete candidate set, never a wildcard search.
    requirements.update(dict.fromkeys(sorted(inferred | options.keys())))
    if exact_fields and object_type is None and exact_table is None:
        # Narrow broad searches before pagination. Always check names and types
        # again against the selected table definition, including mapped objects.
        required_columns = list(
            dict.fromkeys([*(required_columns or []), *exact_fields.values()])
        )
        if len(required_columns) > 8:
            raise ValueError(
                "At most eight distinct exact search columns are supported"
            )
    catalog = await client.prepare()
    roles = (
        QUERY_ROLES
        if verify_synthetic
        else QUERY_ROLES[: 3 if preflight or join_check else 2]
    )
    if from_pair:
        reason, pair = await resolve_pair(
            client,
            catalog,
            baseline,
            expected,
            source_sha256,
            expected_driver=driver,
            require_source_revision=driver == "sqlite",
            purpose="preflight" if preflight or join_check else "metadata",
            pair_services=pair_services,
        )
        if not pair:
            return reason, None
        directory, query_service = pair
        full_route, source, service, guards = query_service
        source_digest, service_digest = fingerprint(source), fingerprint(service)
        route = full_route[: len(roles) + 1]
    else:
        reason, target = select_target(
            catalog, expected, baseline, source_sha256, service_sha256
        )
        if not target:
            return reason, None
        provider, service_digest, source_digest = target
        route = path_from_catalog(catalog, provider, roles)
        if not route:
            return "no_unique_metadata_path", None
    fields = {"table"}
    if driver == "sqlite":
        fields.add("expected_source_revision")
    search_args = dict(query=query, limit=5 if requirements else 2, refresh=True)
    if metadata_terms:
        search_args["metadata_terms"] = metadata_terms
    if required_columns:
        search_args["required_columns"] = required_columns
    arguments = [set(search_args), fields]
    if object_type is not None and driver == "sqlite":
        arguments[0].add("expected_source_revision")
    if preflight or join_check:
        arguments.append({"request"} | (fields - {"table"}))
    fields.update(clues.arguments(options))
    if join_check:
        fields.add("include_foreign_keys")
    if verify_synthetic:
        arguments.append({"request", "expected_source_revision", "expected_query_ref"})
    contracts = await client.exact_contracts(route, catalog)
    if options and (preflight or join_check):
        contract = contracts[route[3]]["inputSchema"]
        request_schema = contract.get("properties", {}).get("request", {})
        ref = request_schema.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/$defs/"):
            request_schema = contract.get("$defs", {}).get(
                ref.removeprefix("#/$defs/"), {}
            )
        if "expected_field_context_sha256" not in request_schema.get("properties", {}):
            return "unsupported_contract", None
    if object_type is not None or exact_table is not None:
        properties = contracts[route[1]]["inputSchema"].get("properties", {})
        if properties.get("exact_table", {}).get("type") == "boolean":
            search_args["exact_table"] = True
            arguments[0].add("exact_table")
        elif exact_table is not None:
            return "exact_table_unsupported", None
    status, checked = validate_contracts(
        contracts,
        route,
        arguments,
        **(
            reviewed_contract_policies(catalog, route, baseline)
            if not from_pair
            else {}
        ),
    )
    if not checked:
        return status, None
    description, search, describe = route[:3]
    if not from_pair:
        reply = await client.call(description, {}, catalog)
        source, service, label = identity(reply)
        if (fingerprint(source), fingerprint(service), label) != (
            source_digest,
            service_digest,
            expected,
        ):
            return "target_identity_changed", None
        if reason := policy_mismatch(baseline, provider, reply):
            return reason, None
        packet = reply["structuredContent"]
        if packet["provenance"].get("driver") != driver:
            return "driver_mismatch", None
        guards = packet["data"].get("read_constraints")
        if not guards:
            return "read_constraints_unavailable", None
        if (
            driver == "sqlite"
            and packet["data"].get("source_revision_mode") != "sqlite-v1"
        ):
            return "source_revision_unavailable", None

    pin = EvidenceRevision() if driver == "sqlite" else None

    async def read(key, *, directory_read=False, **args):
        if directory_read:
            _, origin_source, origin_service, constraints = directory
        else:
            origin_source, origin_service, constraints = source, service, guards
        if pin:
            args.update(pin.guard())
        response = await client.call(key, dict(args, **constraints), catalog)
        packet = response["structuredContent"]
        origin = packet["provenance"]
        if any(
            origin.get(k) != v
            for k, v in dict(
                source_instance=origin_source,
                service_instance=origin_service,
                data_environment=expected,
                driver=driver,
            ).items()
        ):
            return "target_identity_changed", None
        if response.get("isError") or packet.get("status") != "ok":
            if (packet.get("error") or {}).get("reason") == "field_context_changed":
                return "field_evidence_changed", None
            if (packet.get("error") or {}).get("reason") in (
                "source_revision_mismatch",
                "source_changed",
                "source_revision_unavailable",
            ):
                return "source_revision_invalid", None
            if (preflight or join_check) and key == route[3]:
                return "preflight_failed", None
            if verify_synthetic and key == route[4]:
                return "execution_failed", None
            return "metadata_read_failed", None
        data = packet["data"]
        if pin:
            try:
                pin.observe(data)
            except ValueError:
                return "source_revision_invalid", None
        return "ok", data

    if object_type is not None:
        status, data = await read(directory[0][1], directory_read=True)
        if data is None:
            return status, None
        if directory_receipt is not None:
            status, current = directory_report(data, pair, baseline, expected, driver)
            if current is None:
                return status, None
            if fingerprint(current) != fingerprint(directory_receipt):
                return "directory_receipt_mismatch", None
        status, mapping = object_mapping(data, object_type, relation)
        if mapping is None:
            return status, None
        mapping_digest = fingerprint(data["object_types"])
        query, required_columns, target_mappings, declared = mapping
        if require_relation_fk:
            if len(target_mappings) != 1:
                return "relation_target_ambiguous", None
            if declared is None:
                return "relation_key_unavailable", None
            foreign_key_target, _ = next(iter(target_mappings.values()))
        search_args["query"] = query
    status, page = await read(search, **search_args)
    if page is None:
        return status, None
    tables = page["tables"]
    if page["total"] == 0 and not tables and page["next_offset"] is None:
        return "table_not_found", None
    if (
        type(page["total"]) is not int
        or not tables
        or page["total"] != len(tables)
        or page["next_offset"] is not None
        or len(tables) > (5 if requirements else 1)
    ):
        return "candidate_set_incomplete" if requirements else "table_not_unique", None
    if object_type is not None and (
        len(tables) != 1 or tables[0].get("table_ref") != query
    ):
        return "object_table_mismatch", None
    if exact_table is not None and (
        len(tables) != 1 or tables[0].get("table_ref") != exact_table
    ):
        return "table_mismatch", None
    candidates = []
    reviewed_definitions = {}
    seen = set()
    for table in tables:
        ref = table.get("table_ref")
        if isinstance(ref, str) and ref.casefold() in seen:
            return "duplicate_candidate", None
        status, schema = await read_schema(
            read,
            describe,
            table,
            query,
            required_columns,
            metadata_terms,
            driver,
            options,
        )
        if schema is None:
            return status, None
        if options and pin is None:
            reviewed_definitions[ref] = (
                schema["columns"],
                schema["primary_key"],
                schema["verified_hints"],
                schema["field_context_sha256"],
            )
        seen.add(schema["table_ref"].casefold())
        if requirements:
            status, bindings = match_fields(
                schema,
                requirements,
                exact_kinds=exact_fields.keys(),
                calendar_window=window is not None,
            )
            if status == "no_matching_fields":
                continue
            if status != "ok":
                return status, None
            schema = dict(
                schema,
                field_bindings=bindings,
                exact_field_types=sorted(exact_fields),
                inferred_field_types=sorted(inferred),
                candidates_checked=len(tables),
                business_semantics_verified=False,
            )
        candidates.append(schema)
    if relation is not None and len(candidates) == 1 and not require_relation_fk:
        status, target_digest = await check_relation_targets(
            read, describe, candidates[0], target_mappings
        )
        if status != "ok":
            return status, None
    if reason := catalog_mismatch(catalog_receipt(await client.prepare()), baseline):
        return reason, None
    if not candidates:
        return "no_matching_fields", None
    if len(candidates) != 1:
        return "table_not_unique", None
    chosen = candidates[0]
    if join_check:
        status, evidence = await preflight_foreign_key(
            read,
            describe,
            route[3],
            chosen,
            foreign_key_target,
            recheck=pin is None,
            declared=declared if require_relation_fk else None,
            target_mappings=target_mappings if require_relation_fk else None,
        )
        if evidence is None:
            return status, None
        if reason := catalog_mismatch(
            catalog_receipt(await client.prepare()), baseline
        ):
            return reason, None
        if require_relation_fk:
            target_digest = evidence.pop("target_schemas_sha256")
        chosen = dict(chosen, foreign_key_preflight=evidence)
    binding = dict(
        baseline_sha256=fingerprint(baseline),
        source_sha256=source_digest,
        service_sha256=service_digest,
        data_environment=expected,
        driver=driver,
        source_revision_bound=pin is not None,
    )
    if pin:
        binding["revision_sha256"] = fingerprint(
            pin.guard()["expected_source_revision"]
        )
    if from_pair:
        binding["directory_service_sha256"] = fingerprint(directory[2])
    if object_type is not None:
        if directory_receipt is not None:
            binding["directory_receipt_sha256"] = fingerprint(directory_receipt)
        binding["directory_mapping_sha256"] = mapping_digest
        binding["directory_mapping_rechecked"] = pin is None
        if pin is None:
            binding["mapped_schemas_rechecked"] = True
        binding["object_type_sha256"] = fingerprint(object_type)
        binding["mapping_fields_sha256"] = fingerprint(required_columns)
        if relation is not None:
            binding["relation_sha256"] = fingerprint(relation)
            binding["target_field_checked"] = declared is not None
            binding["target_types_checked"] = len(target_mappings)
            binding["target_schemas_sha256"] = target_digest
            binding["relationship_verified"] = False
            if require_relation_fk:
                binding["directory_foreign_key_matched"] = True
    if schema_receipt is not None:
        current = receipt("ok", dict(chosen, evidence_binding=binding))
        digest = fingerprint(schema_receipt)
        if fingerprint(current) != digest:
            return "schema_receipt_mismatch", None
        binding["schema_receipt_sha256"] = digest
    if preflight:
        request = aggregate_request(chosen, preflight, window, with_counts=with_counts)
        if verify_synthetic:
            request["aggregates"].extend(
                [
                    {"op": "count", "field": "*", "as": "records"},
                    {
                        "op": "count",
                        "field": request["aggregates"][0]["field"],
                        "as": "observed",
                    },
                ]
            )
        status, plan = await read(route[3], request=request)
        if plan is None:
            return status, None
        if reason := check_plan(chosen, request, plan):
            return reason, None
        if reason := catalog_mismatch(
            catalog_receipt(await client.prepare()), baseline
        ):
            return reason, None
        chosen = dict(chosen, prepared_request=request, prepared_plan=plan)
        if with_counts:
            chosen["window_counts_requested"] = True
        if verify_synthetic:
            from scripts.capstone_aggregate_check import (
                reference_rows,
                verify_aggregate,
            )

            async def current_view():
                return catalog_mismatch(
                    catalog_receipt(await client.prepare()), baseline
                )

            expected_rows = None
            if reference is not None:
                status, expected_rows = reference_rows(
                    reference, source_digest, service_digest, request, plan
                )
                if expected_rows is None:
                    return status, None
            status, proof = await verify_aggregate(
                read,
                route[3],
                route[4],
                chosen,
                request,
                plan,
                check_plan,
                current_view,
                expected_rows=expected_rows,
            )
            if proof is None:
                return status, None
            chosen["recomputation"] = proof
    if object_type is not None and pin is None:
        # The gateway publication may stay unchanged while the directory is remapped.
        status, final_directory = await read(directory[0][1], directory_read=True)
        if final_directory is None:
            return status, None
        if reason := catalog_mismatch(
            catalog_receipt(await client.prepare()), baseline
        ):
            return reason, None
        if fingerprint(final_directory.get("object_types")) != mapping_digest:
            return "directory_mapping_changed", None
        # A stable mapping does not pin the physical definitions on the query
        # service. The FK path already checks both ends against the prepared join.
        if not join_check:
            status, current = await read_definition(read, describe, chosen["table_ref"])
            if current is None:
                return status, None
            if any(current[k] != chosen[k] for k in ("columns", "primary_key")):
                return "mapped_schema_changed", None
            if relation is not None:
                status, digest = await check_relation_targets(
                    read, describe, current, target_mappings
                )
                if status != "ok":
                    return status, None
                if digest != target_digest:
                    return "mapped_schema_changed", None
            if reason := catalog_mismatch(
                catalog_receipt(await client.prepare()), baseline
            ):
                return reason, None
    if reviewed_definitions:
        for ref, before in reviewed_definitions.items():
            status, current = await read_definition(
                read, describe, ref, **clues.arguments(options)
            )
            if current is None:
                return status, None
            after = (
                current["columns"],
                current["primary_key"],
                clues.verified_hints(current, options, driver),
                current.get("field_context_sha256"),
            )
            if before != after:
                return "field_evidence_changed", None
        if reason := catalog_mismatch(
            catalog_receipt(await client.prepare()), baseline
        ):
            return reason, None
    return "ok", dict(chosen, evidence_binding=binding)


async def preflight_foreign_key(
    read,
    describe,
    prepare,
    source,
    target_ref,
    *,
    recheck,
    declared=None,
    target_mappings=None,
):
    """Resolve only an exact declared mapping. Never send a data execution request."""

    async def mapping():
        status, current = await read_definition(
            read, describe, source["table_ref"], include_foreign_keys=True
        )
        if current is None:
            return status, None
        if any(current[k] != source[k] for k in ("columns", "primary_key")):
            return "preflight_schema_mismatch", None
        keys = current.get("foreign_keys")
        if current.get(
            "foreign_key_scope"
        ) != "visible_outgoing_primary_keys" or not isinstance(keys, list):
            return "foreign_key_unavailable", None
        if any(
            not isinstance(k, dict) or not isinstance(k.get("target_table"), str)
            for k in keys
        ):
            return "foreign_key_mismatch", None
        matches = [k for k in keys if k["target_table"] == target_ref]
        if not matches:
            return "foreign_key_unavailable", None
        if declared is not None:
            matches = [key for key in matches if key.get("pairs") == [declared]]
            if not matches:
                return "relation_foreign_key_mismatch", None
        if len(matches) != 1:
            return "foreign_key_ambiguous", None
        return "ok", matches[0]

    status, relation = await mapping()
    if relation is None:
        return status, None
    status, target = await read_definition(read, describe, target_ref)
    if target is None:
        return status, None
    extra = {}
    if target_mappings is not None:
        # Reuse the exact target definition being bound to this plan.
        status, digest = await check_relation_targets(
            read, describe, target, target_mappings
        )
        if status != "ok":
            return status, None
        extra["target_schemas_sha256"] = digest
    pairs = relation.get("pairs")
    if (
        not isinstance(pairs, list)
        or not 1 <= len(pairs) <= 40
        or not all(
            isinstance(p, dict)
            and all(
                isinstance(p.get(k), str) for k in ("source_column", "target_column")
            )
            for p in pairs
        )
    ):
        return "foreign_key_mismatch", None
    local = {p["source_column"] for p in pairs}
    remote = {p["target_column"] for p in pairs}
    if (
        len(local) != len(pairs)
        or len(remote) != len(pairs)
        or not local <= {c["name"] for c in source["columns"]}
        or remote != set(target["primary_key"])
    ):
        return "foreign_key_mismatch", None
    fields = [
        dict(left="t." + p["source_column"], right="r." + p["target_column"])
        for p in pairs
    ]
    edge = dict(
        table=target_ref,
        alias="r",
        kind="left",
        foreign_key_direction="left_to_right",
        **fields[0],
    )
    if len(fields) > 1:
        edge["additional_pairs"] = fields[1:]
    request = dict(
        table=source["table_ref"],
        joins=[edge],
        limit=1,
        aggregates=[{"op": "count", "field": "*", "as": "joined_rows"}],
    )
    if "field_context_sha256" in source:
        request["expected_field_context_sha256"] = source["field_context_sha256"]
    status, plan = await read(prepare, request=request)
    if plan is None:
        return status, None
    if reason := check_plan(source, request, plan, target=target):
        return reason, None
    review = plan.get("join_review") or {}
    edges = review.get("edges")
    if (
        not isinstance(edges, list)
        or len(edges) != 1
        or edges[0].get("confirmed_foreign_key_direction") != "left_to_right"
        or edges[0].get("key_coverage", {}).get("right", {}).get("match") != "full"
        or review.get("cardinality_verified") is not False
    ):
        return "preflight_evidence_mismatch", None
    if recheck:
        status, final = await mapping()
        if final is None:
            return status, None
        if final != relation:
            return "foreign_key_mismatch", None
        status, final_target = await read_definition(read, describe, target_ref)
        if final_target is None:
            return status, None
        if any(final_target[k] != target[k] for k in ("columns", "primary_key")):
            return "preflight_schema_mismatch", None
    return "ok", dict(
        **extra,
        target_table_sha256=fingerprint(target_ref),
        target_schema_sha256=fingerprint([target["columns"], target["primary_key"]]),
        foreign_key_sha256=fingerprint(pairs),
        field_pairs=len(pairs),
        mapping_rechecked=recheck,
        request_sha256=plan["request_sha256"],
        scan_risk=plan["scan_risk"],
        query_executed=False,
        cardinality_verified=False,
        business_semantics_verified=False,
    )


def aggregate_request(schema, op, window, *, with_counts=False):
    fields = schema["field_bindings"]
    request = dict(
        table=schema["table_ref"],
        limit=1,
        aggregates=[{"op": op, "field": "t." + fields["numeric"], "as": "metric"}],
    )
    if "field_context_sha256" in schema:
        request["expected_field_context_sha256"] = schema["field_context_sha256"]
    if window is not None:
        request["filters"] = [
            dict(field="t." + fields["time"], op="range", value=window)
        ]
    if with_counts:
        if window is None:
            raise ValueError("Window counts require time bounds")
        request["aggregates"].extend(
            [
                {"op": "count", "field": "*", "as": "records"},
                {"op": "count", "field": "t." + fields["numeric"], "as": "observed"},
                {
                    "op": "count_distinct",
                    "field": "t." + fields["time"],
                    "as": "distinct_times",
                },
            ]
        )
    return request


def match_fields(schema, requirements, *, exact_kinds=(), calendar_window=False):
    """None selects by declared type alone. Never sample values to break ties."""
    bindings = {}
    unresolved_type = False
    for kind, fragment in requirements.items():
        hint = schema.get("verified_hints", {}).get(kind)
        if hint is not None:
            if hint["status"] == "none":
                return "no_matching_fields", None
            if hint["status"] == "incomplete_types":
                unresolved_type = True
            if hint["status"] == "primary_key":
                return "numeric_identity_requires_review", None
            if hint["status"] == "unique":
                bindings[kind] = hint["column"]
            continue
        matches = []
        missing_type = False
        for column in schema["columns"]:
            if kind in exact_kinds:
                if column["name"] != fragment:
                    continue
            elif fragment is not None and fragment not in column["name"].casefold():
                continue
            dtype = column.get("data_type")
            if not isinstance(dtype, str) or not dtype.strip():
                missing_type = True
                continue
            if kind == "numeric":
                accepted = numeric_type(dtype)
            else:
                temporal = temporal_kind(dtype)
                accepted = (
                    temporal == "calendar"
                    if calendar_window or fragment is None
                    else temporal is not None
                )
            if accepted:
                matches.append(column["name"])
        # A different required field can still rule out this table entirely.
        if missing_type:
            unresolved_type = True
        elif not matches:
            return "no_matching_fields", None
        elif len(matches) == 1:
            bindings[kind] = matches[0]
    if unresolved_type:
        return "field_type_unavailable", None
    if len(bindings) != len(requirements):
        return "field_not_unique", None
    if (
        "numeric" in requirements
        and requirements["numeric"] is None
        and bindings["numeric"] in schema["primary_key"]
    ):
        return "numeric_identity_requires_review", None
    return "ok", bindings


async def read_definition(read, describe, ref, **options):
    """Describe only the exact table declared by the authorized service."""
    status, schema = await read(describe, table=ref, **options)
    if schema is None:
        return status, None
    if schema.get("table_ref") != ref or schema.get("readable") is not True:
        return "table_mismatch", None
    names = [field["name"] for field in schema["columns"]]
    keys = schema["primary_key"]
    if (
        not names
        or any(not isinstance(n, str) or not n for n in names)
        or len({n.casefold() for n in names}) != len(names)
        or not isinstance(keys, list)
        or len(set(keys)) != len(keys)
        or not set(keys).issubset(names)
    ):
        return "invalid_schema", None
    return "ok", schema


async def read_schema(
    read, describe, table, query, required_columns, metadata_terms, driver, options
):
    ref = table.get("table_ref")
    if (
        not isinstance(ref, str)
        or not ref.strip()
        or query.casefold() not in ref.casefold()
    ):
        return "table_mismatch", None
    if table.get("readable") is not True:
        return "table_unreadable", None
    status, schema = await read_definition(
        read, describe, ref, **clues.arguments(options)
    )
    if schema is None:
        return status, None
    if options:
        hints = clues.verified_hints(schema, options, driver)
        context = schema.get("field_context_sha256")
        if (
            hints is None
            or not isinstance(context, str)
            or not re.fullmatch("[0-9a-f]{64}", context)
        ):
            return "invalid_field_evidence", None
        if driver == "sqlite" and context != fingerprint(
            [ref, schema["columns"], schema["primary_key"], {}]
        ):
            return "invalid_field_evidence", None
    names = [field["name"] for field in schema["columns"]]
    if required_columns and not set(required_columns).issubset(names):
        return "required_columns_missing", None
    # Local evidence and plan fields must never originate in a table description.
    schema = {
        key: schema[key]
        for key in (
            "table_ref",
            "table",
            "schema",
            "columns",
            "primary_key",
            "readable",
            "source_revision",
        )
        if key in schema
    }
    if options:
        schema.update(
            verified_hints=hints,
            field_terms_sha256=fingerprint(options),
            field_context_sha256=context,
        )
    if metadata_terms:
        if not verified_matches(table, schema, metadata_terms, driver):
            return "metadata_match_mismatch", None
        schema = dict(
            schema,
            metadata_matches=table["metadata_matches"],
            business_semantics_verified=False,
        )
    return "ok", schema


def receipt(
    status, schema, *, preflight=False, verify_synthetic=False, join_check=False
):
    report = dict(
        scope=(
            "authorized_aggregate_preflight_only"
            if preflight or status.startswith("preflight_")
            else "authorized_table_metadata_only"
        ),
        stop_reason=None if status == "ok" else status,
        business_data_verified=False,
        production_verified=False,
    )
    if join_check:
        report["scope"] = "authorized_foreign_key_preflight_only"
    guidance = {
        "publication_mismatch": "Review the current gateway publication and regenerate the source baseline before rediscovery.",
        "mapped_schema_changed": "Discard the mapping evidence and repeat discovery against the current source and target definitions.",
        "preflight_contract_mismatch": "Refresh the execution contract to match the reviewed query reference policy.",
        "preflight_policy_changed": "Review the changed preflight policy and obtain a fresh source baseline.",
        "read_constraint_contract_mismatch": "Review the service policy and refresh published tool contracts before rediscovery.",
        "read_constraint_policy_changed": "Review the new read policy and obtain a fresh source baseline.",
        "source_selection_required": "Review pair --list-objects candidates by source, then specify --source-sha256.",
        "ambiguous_service_identity": "Check for duplicate service instance identifiers on this source and refresh the baseline.",
        "relation_key_unavailable": "Review the published target field. Do not infer it from identity field order.",
        "relation_target_ambiguous": "Review all declared target types before choosing a relationship.",
        "relation_foreign_key_mismatch": "Directory columns do not match the declared foreign key. Review both mappings.",
        "foreign_key_unavailable": "Check whether this source exposes a visible outgoing reference to the exact target primary key.",
        "foreign_key_ambiguous": "Multiple references match. Review their meanings before choosing a mapping.",
        "foreign_key_mismatch": "Rediscover both table definitions and the complete ordered foreign key.",
        "execution_risk": "Stop and review the service execution policy and scan risk before replanning.",
        "preflight_schema_mismatch": "Discard the plan and rediscover the authorized schema.",
        "preflight_evidence_mismatch": "Verify the preflight contract and request binding before proceeding.",
        "source_revision_invalid": "Discard this evidence set and rediscover the source.",
        "candidate_set_incomplete": "Narrow the search by table, column or metadata terms before comparing schemas.",
        "table_not_found": "Check source visibility and spelling, then review restrictive table and column filters.",
        "table_not_unique": "Use --exact-table with a reviewed qualified reference or narrow the field requirements.",
        "exact_table_unsupported": "Check the published search contract for boolean exact_table support.",
        "numeric_identity_requires_review": "The only numeric column is part of the primary key. Confirm the measure and supply its exact name.",
        "invalid_field_evidence": "Review the field matches against the authorized column definitions.",
        "field_evidence_changed": "Discard the selection and rediscover column definitions and comment matches.",
        "field_not_unique": "Review the declared columns and specify --exact-numeric-field or --exact-time-field.",
        "field_type_unavailable": "Obtain the declared field type before choosing a table.",
        "no_unique_object_type": "Select an exact object type from the current directory.",
        "source_table_not_discovered": "Check table visibility and the configured directory mapping. Absence from the authorized catalog does not establish business absence.",
        "source_table_ambiguous": "Review conflicting qualified names and identifier case in the directory mapping.",
        "source_not_connected": "Check the directory source connection before refreshing the authorized catalog.",
        "object_schema_not_supported": "Check the declared identity fields against the current source schema before selecting this type.",
        "object_type_unavailable": "Review the authorized directory mapping and connection.",
        "directory_mapping_changed": "Discard this check and review a fresh pair --list-objects receipt.",
        "schema_receipt_mismatch": "Review a fresh metadata-only schema receipt with the same source and field selection before replanning.",
        "directory_receipt_mismatch": "Discard the old object list and review a fresh pair --list-objects receipt.",
        "invalid_object_mapping": "Check the directory identity and schema declarations.",
        "no_unique_relation": "Select an exact direct relation declared for this object type.",
        "relation_schema_unavailable": "Check the source field and all declared target types before following the relation.",
        "relation_target_unavailable": "Check target table visibility in the query service.",
        "relation_target_fields_missing": "Check target identity columns against the approved directory mapping.",
        "object_table_mismatch": "Recheck the mapped table in both authorized catalogs.",
        "no_matching_fields": "Check field spelling and declared types. Do not assume text is numeric or temporal.",
    }
    if status in guidance:
        report["next_action"] = guidance[status]
    if schema is not None:
        report.update(
            table_sha256=fingerprint(schema["table_ref"]),
            schema_sha256=fingerprint([schema["columns"], schema["primary_key"]]),
            columns=len(schema["columns"]),
            primary_key_columns=len(schema["primary_key"]),
        )
        if "evidence_binding" in schema:
            report["evidence_binding"] = schema["evidence_binding"]
        if "foreign_key_preflight" in schema:
            report.update(
                scope="authorized_foreign_key_preflight_only",
                **schema["foreign_key_preflight"],
            )
        if "prepared_plan" in schema:
            plan = schema["prepared_plan"]
            if schema.get("window_counts_requested"):
                report["window_counts_requested"] = True
            report.update(
                scope="authorized_aggregate_preflight_only",
                scan_risk=plan["scan_risk"],
                query_executed=False,
                request_sha256=plan["request_sha256"],
                plan_sha256=fingerprint(plan["query_ref"]),
            )
        if "field_bindings" in schema:
            report.update(
                candidates_checked=schema["candidates_checked"],
                matched_field_types=sorted(schema["field_bindings"]),
                exact_field_types=schema["exact_field_types"],
                field_bindings_sha256=fingerprint(schema["field_bindings"]),
                business_semantics_verified=False,
            )
            if schema.get("inferred_field_types"):
                names = [column["name"] for column in schema["columns"]]
                report["inferred_field_positions"] = {
                    kind: names.index(schema["field_bindings"][kind])
                    for kind in schema["inferred_field_types"]
                }
        if "verified_hints" in schema:
            report.update(
                field_terms_sha256=schema["field_terms_sha256"],
                field_context_sha256=schema["field_context_sha256"],
                field_match_sources={
                    kind: item["matched_on"]
                    for kind, item in schema["verified_hints"].items()
                },
            )
        if "metadata_matches" in schema:
            report.update(
                match_sources=[hit["matched_on"] for hit in schema["metadata_matches"]],
                business_semantics_verified=False,
            )
    if verify_synthetic or (schema is not None and "recomputation" in schema):
        report.update(
            scope="synthetic_aggregate_recomputation", same_source_recomputed=False
        )
        if schema is not None and "recomputation" in schema:
            report.update(query_executed=True, **schema["recomputation"])
    return report


def main(*, allow_synthetic=True):
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(
        description=(
            __doc__
            if allow_synthetic
            else "Check authorized table metadata or preflight an aggregate or declared join without executing it."
        ),
        allow_abbrev=False,
    )
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--expect", choices=ENVIRONMENTS, required=True)
    parser.add_argument("--expect-driver", choices=("sqlite", "dameng"), required=True)
    parser.add_argument("--source-sha256")
    add_pair_selection(parser)
    selection = parser.add_mutually_exclusive_group(required=True)
    selection.add_argument("--service-sha256")
    selection.add_argument(
        "--from-pair",
        action="store_true",
        help="Use the unique reviewed directory/query pair for metadata or preflight only",
    )
    table_input = parser.add_mutually_exclusive_group()
    table_input.add_argument("--query", default="")
    table_input.add_argument(
        "--exact-table",
        help="Match one reviewed, case-sensitive schema.table reference",
    )
    parser.add_argument(
        "--foreign-key-target",
        help="Preflight one declared outgoing join to this exact schema.table without reading records",
    )
    parser.add_argument(
        "--schema-receipt",
        type=Path,
        help="Reuse the reviewed pair with --from-pair and recheck table and field metadata before aggregate preflight",
    )
    parser.add_argument(
        "--directory-receipt",
        type=Path,
        help="Reuse the reviewed service pair and recheck its directory before querying table metadata",
    )
    parser.add_argument(
        "--object-type", help="Use the paired directory's exact object type mapping"
    )
    parser.add_argument(
        "--relation",
        help="Require a declared relation with all target schemas available",
    )
    parser.add_argument(
        "--require-relation-fk",
        action="store_true",
        help="Preflight the directory relation only when its field mapping matches a declared foreign key",
    )
    parser.add_argument(
        "--column",
        action="append",
        help="Require an exact column name, repeat up to 8 times",
    )
    parser.add_argument(
        "--term", action="append", help="Literal metadata keyword, repeat up to 5 times"
    )
    for kind in ("numeric", "time"):
        group = parser.add_mutually_exclusive_group()
        group.add_argument(
            "--" + clues.ROLES[kind] + "-term",
            action="append",
            help="Require all terms on one typed column name or Dameng column comment (repeat up to 5 times)",
        )
        group.add_argument(
            f"--{kind}-field",
            help=f"Require a unique {kind} column matching this name fragment. Used alone, searches metadata first (max 64 characters).",
        )
        group.add_argument(
            f"--unique-{kind}-field",
            action="store_true",
            help=(
                "Require exactly one numeric column, which must not be a primary key component"
                if kind == "numeric"
                else "Require a single DATE, DATETIME or TIMESTAMP column"
            ),
        )
        group.add_argument(
            f"--exact-{kind}-field",
            help=f"Require this exact case-sensitive {kind} column name",
        )
    parser.add_argument(
        "--preflight",
        choices=("sum", "avg", "min", "max"),
        help="Plan a numeric aggregate without executing it",
    )
    parser.add_argument(
        "--with-counts",
        action="store_true",
        help="Preflight row, non-null and distinct timestamp counts together with the window metric. DISTINCT can increase scan cost.",
    )
    parser.add_argument(
        "--window",
        nargs=2,
        metavar=("START", "END"),
        help="Source-local ISO bounds, inclusive start and exclusive end",
    )
    parser.set_defaults(verify_synthetic=False, reference=None)
    if allow_synthetic:
        parser.add_argument(
            "--verify-synthetic",
            action="store_true",
            help="Execute and recompute a time-bounded synthetic SQLite aggregate only",
        )
        parser.add_argument(
            "--reference",
            type=Path,
            help="Private expected synthetic rows bound to the selected service, source version and request",
        )
    args = parser.parse_args()
    if args.pair_services and not args.from_pair:
        parser.error("--pair-services requires --from-pair")
    if not args.from_pair and not args.source_sha256:
        parser.error("--service-sha256 requires --source-sha256")
    if args.from_pair and (args.verify_synthetic or args.reference is not None):
        parser.error("--from-pair permits metadata and preflight only")
    if args.schema_receipt is not None and not args.preflight:
        parser.error("--schema-receipt requires --preflight")
    if args.directory_receipt is not None and (
        not args.from_pair or not args.object_type
    ):
        parser.error("--directory-receipt requires --from-pair and --object-type")
    try:
        baseline = read_baseline(args.baseline, args.expect)
        directory_receipt = (
            read_receipt(args.directory_receipt)
            if args.directory_receipt is not None
            else None
        )
        schema_receipt = (
            read_receipt(args.schema_receipt)
            if args.schema_receipt is not None
            else None
        )
        reference = (
            read_receipt(args.reference, exact_decimals=True)
            if args.reference is not None
            else None
        )
        result = receipt(
            *asyncio.run(
                discover(
                    DataGatewayMcp(args.connection, POLICY),
                    baseline,
                    args.expect,
                    args.source_sha256,
                    args.service_sha256,
                    args.expect_driver,
                    args.query,
                    exact_table=args.exact_table,
                    required_columns=args.column,
                    metadata_terms=args.term,
                    numeric_field=args.numeric_field,
                    time_field=args.time_field,
                    exact_numeric_field=args.exact_numeric_field,
                    exact_time_field=args.exact_time_field,
                    unique_numeric_field=args.unique_numeric_field,
                    unique_time_field=args.unique_time_field,
                    numeric_terms=args.numeric_term,
                    calendar_terms=args.calendar_term,
                    preflight=args.preflight,
                    window=args.window,
                    with_counts=args.with_counts,
                    verify_synthetic=args.verify_synthetic,
                    reference=reference,
                    from_pair=args.from_pair,
                    object_type=args.object_type,
                    relation=args.relation,
                    directory_receipt=directory_receipt,
                    schema_receipt=schema_receipt,
                    foreign_key_target=args.foreign_key_target,
                    require_relation_fk=args.require_relation_fk,
                    pair_services=args.pair_services,
                )
            ),
            preflight=args.preflight is not None,
            join_check=args.foreign_key_target is not None or args.require_relation_fk,
            verify_synthetic=args.verify_synthetic,
        )
    except Exception as error:
        result = failure_receipt("schema", error)
    print(json.dumps(result, indent=2))
    if result["stop_reason"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
