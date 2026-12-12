"""Identify one authorized table from a reviewed source without reading records."""

import argparse
import asyncio
import json
from pathlib import Path

from scripts.capstone_role_routes import QUERY_ROLES, path_from_catalog, validate_route
from scripts.capstone_sqlite_evidence import EvidenceRevision
from scripts.check_capstone_catalog import POLICY, catalog_receipt, fingerprint
from scripts.check_capstone_sources import (
    ENVIRONMENTS,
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
):
    """Return a schema to the caller only after rechecking the authorized view."""
    if (
        driver not in ("sqlite", "dameng")
        or not isinstance(query, str)
        or (not query.strip() and not required_columns and not metadata_terms)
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
    catalog = await client.prepare()
    reason, target = select_target(
        catalog, expected, baseline, source_sha256, service_sha256
    )
    if not target:
        return reason, None
    provider, service_digest, source_digest = target
    route = path_from_catalog(catalog, provider, QUERY_ROLES[:2])
    if not route:
        return "no_unique_metadata_path", None
    fields = {"table"}
    if driver == "sqlite":
        fields.add("expected_source_revision")
    search_args = dict(query=query, limit=2, refresh=True)
    if metadata_terms:
        search_args["metadata_terms"] = metadata_terms
    if required_columns:
        search_args["required_columns"] = required_columns
    status, checked = await validate_route(
        client, catalog, route, (set(search_args), fields)
    )
    if not checked:
        return status, None
    description, search, describe = route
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
    pin = None
    if driver == "sqlite":
        if packet["data"].get("source_revision_mode") != "sqlite-v1":
            return "source_revision_unavailable", None
        pin = EvidenceRevision()

    async def read(key, **args):
        if pin:
            args.update(pin.guard())
        response = await client.call(key, dict(args, **guards), catalog)
        packet = response["structuredContent"]
        origin = packet["provenance"]
        if any(
            origin.get(k) != v
            for k, v in dict(
                source_instance=source,
                service_instance=service,
                data_environment=expected,
                driver=driver,
            ).items()
        ):
            return "target_identity_changed", None
        if response.get("isError") or packet.get("status") != "ok":
            return "metadata_read_failed", None
        data = packet["data"]
        if pin:
            try:
                pin.observe(data)
            except ValueError:
                return "source_revision_invalid", None
        return "ok", data

    status, page = await read(search, **search_args)
    if page is None:
        return status, None
    tables = page["tables"]
    if page["total"] == 0 and not tables and page["next_offset"] is None:
        return "table_not_found", None
    if (
        type(page["total"]) is not int
        or page["total"] != 1
        or len(tables) != 1
        or page["next_offset"] is not None
    ):
        return "table_not_unique", None
    table = tables[0]
    ref = table.get("table_ref")
    if (
        not isinstance(ref, str)
        or not ref.strip()
        or query.casefold() not in ref.casefold()
    ):
        return "table_mismatch", None
    if table.get("readable") is not True:
        return "table_unreadable", None
    status, schema = await read(describe, table=ref)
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
    if required_columns and not set(required_columns).issubset(names):
        return "required_columns_missing", None
    if metadata_terms:
        if not verified_matches(table, schema, metadata_terms, driver):
            return "metadata_match_mismatch", None
        schema = dict(
            schema,
            metadata_matches=table["metadata_matches"],
            business_semantics_verified=False,
        )
    if reason := catalog_mismatch(catalog_receipt(await client.prepare()), baseline):
        return reason, None
    return "ok", schema


def receipt(status, schema):
    report = dict(
        scope="authorized_table_metadata_only",
        stop_reason=None if status == "ok" else status,
        business_data_verified=False,
        production_verified=False,
    )
    if schema is not None:
        report.update(
            table_sha256=fingerprint(schema["table_ref"]),
            schema_sha256=fingerprint([schema["columns"], schema["primary_key"]]),
            columns=len(schema["columns"]),
            primary_key_columns=len(schema["primary_key"]),
        )
        if "metadata_matches" in schema:
            report.update(
                match_sources=[hit["matched_on"] for hit in schema["metadata_matches"]],
                business_semantics_verified=False,
            )
    return report


if __name__ == "__main__":
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--expect", choices=ENVIRONMENTS, required=True)
    parser.add_argument("--expect-driver", choices=("sqlite", "dameng"), required=True)
    parser.add_argument("--source-sha256", required=True)
    parser.add_argument("--service-sha256", required=True)
    parser.add_argument("--query", default="")
    parser.add_argument(
        "--column",
        action="append",
        help="Require an exact column name, repeat up to 8 times",
    )
    parser.add_argument(
        "--term", action="append", help="Literal metadata keyword, repeat up to 5 times"
    )
    args = parser.parse_args()
    try:
        result = receipt(
            *asyncio.run(
                discover(
                    DataGatewayMcp(args.connection, POLICY),
                    json.loads(args.baseline.read_text(encoding="utf-8")),
                    args.expect,
                    args.source_sha256,
                    args.service_sha256,
                    args.expect_driver,
                    args.query,
                    required_columns=args.column,
                    metadata_terms=args.term,
                )
            )
        )
    except Exception:
        raise SystemExit(
            "Metadata discovery failed. Discard partial evidence and rediscover."
        ) from None
    print(json.dumps(result, indent=2))
    if result["stop_reason"]:
        raise SystemExit(2)
