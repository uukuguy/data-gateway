import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.check_capstone_catalog import catalog_receipt, fingerprint
from scripts.check_capstone_pair import check, select_pair, DIRECTORY_ROLES
from test_capstone_navigation import chain


def fixture(extra=False):
    tools = chain("private-search")
    directory = chain("private-directory", 3)
    for tool, role in zip(list(directory.values())[1:], DIRECTORY_ROLES, strict=True):
        tool["progressive"]["capability"]["semantics"]["operation_role"] = role
    tools.update(directory)
    if extra:
        tools.update(chain("private-alternative"))
    for item in tools.values():
        item["progressive"]["tool_contract_revision"] = "v1"
    catalog = dict(
        tools=tools,
        instance=dict(instance_id="private"),
        progressive=dict(
            publication_revision="private-publication", access_view_id="view"
        ),
    )
    baseline = catalog_receipt(catalog)
    baseline.update(
        scope="declared_sources_only",
        stop_reason=None,
        expected_environment="synthetic",
        descriptions=[
            dict(
                provider_sha256=fingerprint(provider),
                service_sha256=fingerprint(provider + "-service"),
                source_sha256=fingerprint("private-source"),
                data_environment="synthetic",
            )
            for provider in sorted(
                {t["progressive"]["provider_id"] for t in tools.values()}
            )
        ],
    )
    return catalog, baseline


@pytest.mark.parametrize(
    "case,reason",
    [
        ("different", "source_selection_required"),
        ("shared", "same_service"),
        ("unpublished", "contracts_mismatch"),
        ("republished", "publication_mismatch"),
        ("revoked", "access_view_mismatch"),
        ("ambiguous", "no_unique_pair"),
        ("unrelated", "no_unique_pair"),
    ],
)
def test_no_dispatch_without_one_matching_pair(case, reason):
    catalog, baseline = fixture(extra=case == "ambiguous")
    first, second = baseline["descriptions"][:2]
    if case == "different":
        first["source_sha256"] = fingerprint("other")
    elif case == "shared":
        first["service_sha256"] = second["service_sha256"]
    elif case == "republished":
        catalog["progressive"]["publication_revision"] = "new"
    elif case == "unpublished":
        catalog["tools"].pop("key-private-search-4")
    elif case == "revoked":
        catalog["progressive"]["access_view_id"] = "new"
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        exact_contracts=AsyncMock(),
        call=AsyncMock(),
    )
    result = asyncio.run(
        check(
            client,
            baseline,
            "synthetic",
            fingerprint("unrelated") if case == "unrelated" else None,
        )
    )
    assert result["stop_reason"] == reason and not result["pair_found"]
    assert "private" not in json.dumps(result)
    client.exact_contracts.assert_not_called()
    client.call.assert_not_called()


def test_explicit_source_excludes_unrelated_routes_without_mixing_services():
    catalog, baseline = fixture(extra=True)
    alternative = baseline["descriptions"][0]
    alternative["source_sha256"] = fingerprint("other")
    assert select_pair(catalog, baseline, "synthetic", fingerprint("other")) == (
        "no_unique_pair",
        None,
    )
    status, (directory, query) = select_pair(
        catalog, baseline, "synthetic", fingerprint("private-source")
    )
    assert status == "ok"
    assert directory[0][-1] == "key-private-directory-2"
    assert query[0][-1] == "key-private-search-4"


@pytest.mark.parametrize(
    "case",
    ["changed", "missing", "catalog", "ok", "guarded", "unsupported", "undeclared"],
)
def test_check_only_contacts_description_entries(monkeypatch, case):
    catalog, baseline = fixture()
    after = deepcopy(catalog)
    if case == "catalog":
        after["progressive"]["access_view_id"] = "new"

    async def reply(key, args, current):
        assert key.endswith("-0") and not args
        service = current["tools"][key]["progressive"]["provider_id"] + "-service"
        source = "private-source" if case != "changed" else "other"
        origin = dict(
            source_instance=source,
            service_instance=service,
            data_environment="synthetic",
        )
        data = dict(
            **origin, read_only_api=True, environment_basis="service_configuration"
        )
        if case in ("guarded", "unsupported"):
            enabled = case == "guarded" or key.startswith("key-private-directory")
            origin["driver"] = "sqlite" if enabled else "dameng"
            data["source_revision_mode"] = "sqlite-v1" if enabled else "unavailable"
        if case != "missing":
            data["read_constraints"] = dict(
                expected_source_sha256=fingerprint(source),
                expected_service_sha256=fingerprint(service),
                expected_data_environment="synthetic",
            )
        return dict(structuredContent=dict(status="ok", data=data, provenance=origin))

    monkeypatch.setattr(
        "scripts.check_capstone_pair.validate_route",
        AsyncMock(return_value=("ok", True)),
    )
    client = SimpleNamespace(
        prepare=AsyncMock(side_effect=[catalog, after]),
        call=AsyncMock(side_effect=reply),
    )
    strict = case in ("guarded", "unsupported", "undeclared")
    result = asyncio.run(
        check(client, baseline, "synthetic", require_source_revision=strict)
    )
    assert result["source_revision_required"] == strict
    assert (
        result["stop_reason"]
        == dict(
            changed="target_identity_changed",
            missing="read_constraints_unavailable",
            catalog="catalog_changed",
            ok=None,
            guarded=None,
            unsupported="source_revision_unavailable",
            undeclared="source_revision_unavailable",
        )[case]
    )
    assert client.call.await_count == (
        1 if case in ("changed", "missing", "undeclared") else 2
    )
    assert result["pair_found"] == (case in ("ok", "guarded"))
    assert "private" not in json.dumps(result)


def test_strict_pair_requires_revision_argument_before_any_call():
    catalog, baseline = fixture()
    contracts = {}
    for key, tool in catalog["tools"].items():
        fields = (
            {}
            if key.endswith("-0")
            else dict.fromkeys(
                (
                    "object_type",
                    "object_id",
                    "expected_data_environment",
                    "expected_service_sha256",
                    "expected_source_sha256",
                ),
                {},
            )
        )
        contracts[key] = dict(
            annotations=tool["annotations"],
            inputSchema=dict(type="object", properties=fields),
        )
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        exact_contracts=AsyncMock(return_value=contracts),
        call=AsyncMock(),
    )
    report = asyncio.run(
        check(client, baseline, "synthetic", require_source_revision=True)
    )
    assert report["stop_reason"] == "unsupported_contract"
    client.call.assert_not_called()


@pytest.mark.parametrize(
    "drivers,expected,reason,calls",
    [
        (("dameng", "dameng"), "dameng", None, 2),
        (("sqlite", "sqlite"), "dameng", "driver_mismatch", 1),
        ((None, None), "dameng", "driver_unavailable", 1),
        (("dameng", "sqlite"), None, "pair_driver_mismatch", 2),
        (("dameng", None), None, "pair_driver_mismatch", 2),
    ],
)
def test_driver_declarations_on_both_routes(
    monkeypatch, drivers, expected, reason, calls
):
    catalog, baseline = fixture()
    values = iter(drivers)

    async def reply(key, args, current):
        assert key.endswith("-0") and not args
        service = current["tools"][key]["progressive"]["provider_id"] + "-service"
        source = "private-source"
        origin = dict(
            source_instance=source,
            service_instance=service,
            data_environment="synthetic",
        )
        data = dict(
            **origin,
            read_only_api=True,
            environment_basis="service_configuration",
            read_constraints=dict(
                expected_source_sha256=fingerprint(source),
                expected_service_sha256=fingerprint(service),
                expected_data_environment="synthetic",
            ),
        )
        if driver := next(values):
            origin["driver"] = driver
        return dict(structuredContent=dict(status="ok", data=data, provenance=origin))

    monkeypatch.setattr(
        "scripts.check_capstone_pair.validate_route",
        AsyncMock(return_value=("ok", True)),
    )
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog), call=AsyncMock(side_effect=reply)
    )
    result = asyncio.run(check(client, baseline, "synthetic", expected_driver=expected))
    assert result["stop_reason"] == reason
    assert result["pair_found"] == (reason is None)
    assert not result["production_verified"]
    assert client.call.await_count == calls


@pytest.mark.parametrize(
    "case,reason",
    [
        ("ok", "ok"),
        ("dameng", "ok"),
        ("changed", "target_identity_changed"),
        ("stale", "source_revision_invalid"),
        ("revoked", "access_view_mismatch"),
        ("wrong_driver", "target_identity_changed"),
        ("refused", "directory_metadata_failed"),
        ("duplicate", "invalid_object_mapping"),
        ("invalid_label", "invalid_object_mapping"),
        ("wrong_edge", "invalid_object_mapping"),
        ("hidden", "ok"),
    ],
)
def test_directory_options_do_not_leak_partial_or_physical_metadata(case, reason):
    from scripts.check_capstone_pair import directory_options

    catalog, baseline = fixture()
    refreshed = deepcopy(catalog)
    if case == "revoked":
        refreshed["progressive"]["access_view_id"] = "new"
    driver = "dameng" if case == "dameng" else "sqlite"
    guards = dict(
        expected_data_environment="synthetic",
        expected_source_sha256=fingerprint("private-source"),
        expected_service_sha256=fingerprint("private-directory-service"),
    )
    pair = [
        (
            ["describe", "types", "find"],
            "private-source",
            "private-directory-service",
            guards,
        ),
        ([], "private-source", "private-query-service", {}),
    ]
    item = dict(
        object_type="type_a",
        label="可用类别",
        queryable=case != "hidden",
        identity_fields=["private_key"],
        exploration=dict(table="private.TABLE"),
        direct_relations=[],
        extra="private",
    )
    if case == "invalid_label":
        item["label"] = "private\nname"
    if case == "wrong_edge":
        item["direct_relations"] = [
            dict(
                relation="edge",
                schema_status="schema_ready",
                target_object_types=["missing"],
                source_field_present=True,
                source_field="private_id",
                unavailable_target_types=[],
            )
        ]
    data = dict(
        object_types=[item, item] if case == "duplicate" else [item],
        records=["private"],
    )
    if case not in ("dameng", "stale"):
        data["source_revision"] = "sqlite-v1:" + "a" * 64
    origin = dict(
        source_instance="private-source",
        service_instance=(
            "changed" if case == "changed" else "private-directory-service"
        ),
        data_environment="synthetic",
        driver="dameng" if case == "wrong_driver" else driver,
    )
    reply = dict(
        structuredContent=dict(
            status="error" if case == "refused" else "ok", provenance=origin, data=data
        )
    )
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=refreshed), call=AsyncMock(return_value=reply)
    )
    status, result = asyncio.run(
        directory_options(client, catalog, pair, baseline, "synthetic", driver)
    )
    assert status == reason
    client.call.assert_awaited_once_with("types", guards, catalog)
    assert "private" not in json.dumps(result)
    if reason != "ok":
        assert result is None
    else:
        assert len(result["object_types"]) == (0 if case == "hidden" else 1)
        assert result["unavailable_type_counts"] == (
            {"object_type_unavailable": 1} if case == "hidden" else {}
        )
        assert result["evidence_binding"]["source_revision_bound"] == (
            driver == "sqlite"
        )
        assert (
            not result["relationship_verified"] and not result["query_schema_checked"]
        )


def test_directory_report_detects_mapping_changes_even_without_file_revision():
    from scripts.check_capstone_pair import directory_report

    _, baseline = fixture()
    pair = [([], "source", "catalog", {}), ([], "source", "query", {})]
    data = dict(
        object_types=[
            dict(
                object_type="entry",
                queryable=True,
                label="类别",
                identity_fields=["id"],
                direct_relations=[],
                exploration=dict(table="private.A"),
            )
        ]
    )
    status, first = directory_report(data, pair, baseline, "synthetic", "dameng")
    assert status == "ok" and not first["evidence_binding"]["source_revision_bound"]
    data["object_types"][0]["exploration"]["table"] = "private.B"
    status, second = directory_report(data, pair, baseline, "synthetic", "dameng")
    assert status == "ok" and first["object_types"] == second["object_types"]
    assert "private" not in json.dumps(second)
    assert first["directory_mapping_sha256"] != second["directory_mapping_sha256"]


@pytest.mark.parametrize("depth", [2, 3])
def test_metadata_paths_are_independent_of_unrequested_record_roles(depth):
    catalog, baseline = fixture()
    tools = catalog["tools"]
    del tools["key-private-directory-2"]
    for index in range(depth + 1, 5):
        del tools[f"key-private-search-{index}"]
    # The directory's own table browser must not masquerade as the second service.
    for index in (1, 2):
        item = deepcopy(tools[f"key-private-search-{index}"])
        item["name"] = f"browser-{index}"
        item["progressive"]["provider_id"] = "private-directory"
        item["progressive"]["capability"]["semantics"]["companion_tools"] = (
            ["browser-2"] if index == 1 else []
        )
        tools[f"browser-{index}"] = item
    tools["key-private-directory-0"]["progressive"]["capability"]["semantics"][
        "companion_tools"
    ].append("browser-1")
    baseline.update({k: v for k, v in catalog_receipt(catalog).items() if k != "scope"})
    status, (directory, query) = select_pair(
        catalog, baseline, "synthetic", purpose="metadata"
    )
    assert status == "ok" and directory[0][-1] == "key-private-directory-1"
    assert query[0][-1] == "key-private-search-2"
    status, result = select_pair(catalog, baseline, "synthetic", purpose="preflight")
    if depth == 3:
        assert status == "ok" and result[1][0][-1] == "key-private-search-3"
    else:
        assert (status, result) == ("no_unique_pair", None)
    assert select_pair(catalog, baseline, "synthetic") == ("no_unique_pair", None)
    client = SimpleNamespace(prepare=AsyncMock(return_value=catalog), call=AsyncMock())
    report = asyncio.run(check(client, baseline, "synthetic"))
    assert report["role_pair_counts"] == dict(
        metadata=1, preflight=int(depth == 3), full=0
    )
    assert not report["pair_found"] and report["requested_purpose"] == "full"
    assert "checked_policy" not in report
    client.call.assert_not_called()


@pytest.mark.parametrize("purpose", ["unknown", "full", "preflight"])
def test_inconsistent_directory_purpose_stops_before_discovery(purpose):
    client = SimpleNamespace(prepare=AsyncMock())
    with pytest.raises(ValueError):
        asyncio.run(
            check(
                client,
                {},
                "synthetic",
                purpose=purpose,
                list_objects=True,
                expected_driver="sqlite",
            )
        )
    client.prepare.assert_not_called()


def test_ambiguous_service_hints_are_bound_to_the_reviewed_catalog():
    catalog, baseline = fixture(extra=True)
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        exact_contracts=AsyncMock(),
        call=AsyncMock(),
    )
    report = asyncio.run(check(client, baseline, "synthetic"))
    assert report["stop_reason"] == "no_unique_pair" and not report["pair_found"]
    assert "private" not in json.dumps(report)
    directory = fingerprint("private-directory-service")
    query = fingerprint("private-search-service")
    other = fingerprint("private-alternative-service")
    assert report["candidate_services"] == dict(
        directory=[directory], query=sorted([query, other])
    )
    for purpose, depth in (("metadata", 2), ("preflight", 3), ("full", 4)):
        for digest, provider in [(query, "search"), (other, "alternative")]:
            status, pair = select_pair(
                catalog,
                baseline,
                "synthetic",
                purpose=purpose,
                pair_services=[directory, digest],
            )
            assert status == "ok"
            assert pair[1][0][-1] == f"key-private-{provider}-{depth}"
    catalog["progressive"]["access_view_id"] = "changed"
    refused = asyncio.run(
        check(client, baseline, "synthetic", pair_services=[directory, query])
    )
    assert refused["stop_reason"] == "access_view_mismatch"
    assert "candidate_services" not in refused and "selected_services" not in refused
    client.call.assert_not_called()
    client.exact_contracts.assert_not_called()


@pytest.mark.parametrize(
    "fault,reason",
    [
        ("cross_source", "pair_selection_mismatch"),
        ("unknown", "pair_selection_mismatch"),
        ("same", "same_service"),
        ("swapped", "no_unique_pair"),
        ("malformed", "invalid_pair_selection"),
        ("duplicate", "ambiguous_service_identity"),
    ],
)
def test_explicit_selection_never_falls_back_to_another_provider(fault, reason):
    catalog, baseline = fixture(extra=True)
    selected = [
        fingerprint("private-directory-service"),
        fingerprint("private-search-service"),
    ]
    if fault == "cross_source":
        next(r for r in baseline["descriptions"] if r["service_sha256"] == selected[1])[
            "source_sha256"
        ] = fingerprint("other")
    if fault == "unknown":
        selected[1] = fingerprint("missing")
    if fault == "same":
        selected[1] = selected[0]
    if fault == "swapped":
        selected.reverse()
    if fault == "malformed":
        selected.pop()
    if fault == "duplicate":
        baseline["descriptions"][0]["service_sha256"] = selected[1]
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        call=AsyncMock(),
        exact_contracts=AsyncMock(),
    )
    report = asyncio.run(
        check(
            client,
            baseline,
            "synthetic",
            fingerprint("private-source"),
            pair_services=selected,
        )
    )
    assert report["stop_reason"] == reason and not report["pair_found"]
    assert "candidate_services" not in report and "selected_services" not in report
    client.call.assert_not_called()
    client.exact_contracts.assert_not_called()


@pytest.mark.parametrize("mode", ["full", "metadata", "split", "revoked", "duplicate"])
def test_source_candidates_are_local_role_hints_only(mode):
    catalog, baseline = fixture(extra=True)
    alternative, directory, query = baseline["descriptions"]
    alternative["source_sha256"] = fingerprint("other-source")
    if mode == "split":
        directory["source_sha256"] = fingerprint("third-source")
    if mode == "duplicate":
        query["service_sha256"] = directory["service_sha256"]
    if mode == "metadata":
        del catalog["tools"]["key-private-search-4"]
        baseline.update(
            {k: v for k, v in catalog_receipt(catalog).items() if k != "scope"}
        )
    if mode == "revoked":
        catalog["progressive"]["access_view_id"] = "changed"
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        exact_contracts=AsyncMock(),
        call=AsyncMock(),
    )
    report = asyncio.run(
        check(
            client,
            baseline,
            "synthetic",
            list_objects=mode == "metadata",
            expected_driver="sqlite",
        )
    )
    client.call.assert_not_called()
    client.exact_contracts.assert_not_called()
    assert "private" not in json.dumps(report) and not report["pair_found"]
    if mode == "revoked":
        assert report["stop_reason"] == "access_view_mismatch"
        assert "candidate_sources" not in report
        return
    assert report["stop_reason"] == "source_selection_required"
    rows = {row["source_sha256"]: row for row in report["candidate_sources"]}
    assert set(rows) == {row["source_sha256"] for row in baseline["descriptions"]}
    for source, row in rows.items():
        if mode in ("full", "metadata") and source == fingerprint("private-source"):
            assert row["pair_count"] == 1
            assert row["role_pair_counts"] == dict(
                metadata=1, preflight=1, full=int(mode == "full")
            )
            assert row["candidate_services"] == dict(
                directory=[directory["service_sha256"]], query=[query["service_sha256"]]
            )
        else:
            assert row["pair_count"] == 0
            assert row["candidate_services"] == dict(directory=[], query=[])


def test_implicit_pair_rejects_duplicate_identity_even_without_matching_roles():
    catalog, baseline = fixture(extra=True)
    alternative, _, query = baseline["descriptions"]
    alternative["service_sha256"] = query["service_sha256"]
    del catalog["tools"]["key-private-alternative-1"]
    baseline.update({k: v for k, v in catalog_receipt(catalog).items() if k != "scope"})
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        exact_contracts=AsyncMock(),
        call=AsyncMock(),
    )
    report = asyncio.run(check(client, baseline, "synthetic"))
    assert report["stop_reason"] == "ambiguous_service_identity"
    client.call.assert_not_called()
    client.exact_contracts.assert_not_called()


def test_directory_gaps_only_expose_reviewed_reason_counts():
    from scripts.check_capstone_pair import directory_report

    _, baseline = fixture()
    pair = [([], "source", "catalog", {}), ([], "source", "query", {})]
    reasons = [
        "source_table_not_discovered",
        "source_table_not_discovered",
        "source_table_ambiguous",
        "source_not_connected",
        "object_schema_not_supported",
        "private_failure",
        {"text": "private_failure"},
    ]
    types = [
        dict(
            object_type=f"private_{i}", label="private", queryable=False, reason=reason
        )
        for i, reason in enumerate(reasons)
    ]
    status, report = directory_report(
        dict(object_types=types), pair, baseline, "synthetic", "dameng"
    )
    assert status == "ok" and report["object_types"] == []
    assert report["unavailable_type_counts"] == {
        "source_table_not_discovered": 2,
        "source_table_ambiguous": 1,
        "source_not_connected": 1,
        "object_schema_not_supported": 1,
        "object_type_unavailable": 2,
    }
    assert "private" not in json.dumps(report)
    assert not report["business_data_verified"]
