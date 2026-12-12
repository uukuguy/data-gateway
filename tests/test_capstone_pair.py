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
        progressive=dict(access_view_id="view"),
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


@pytest.mark.parametrize("case", ["changed", "missing", "catalog", "ok"])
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
    result = asyncio.run(check(client, baseline, "synthetic"))
    assert (
        result["stop_reason"]
        == dict(
            changed="target_identity_changed",
            missing="read_constraints_unavailable",
            catalog="catalog_changed",
            ok=None,
        )[case]
    )
    assert client.call.await_count == (1 if case in ("changed", "missing") else 2)
    assert result["pair_found"] == (case == "ok")
    assert "private" not in json.dumps(result)
