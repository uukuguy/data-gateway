import asyncio
from copy import deepcopy
import json

import pytest

from scripts.check_capstone_sources import check_sources
from test_capstone_catalog import catalog


class Client:
    def __init__(self):
        self.catalog = catalog()
        self.calls = []
        self.responses = {}
        self.inputs = {}
        for index in (1, 2):
            name = f"renamed-{index}"
            self.catalog["tools"][name] = dict(
                name=name,
                annotations=dict(
                    readOnlyHint=True, destructiveHint=False, openWorldHint=False
                ),
                progressive=dict(
                    provider_id=f"private-{index}",
                    tool_contract_revision="v2",
                    capability=dict(
                        semantics=dict(
                            exploration=dict(role="source-description/1", arguments={})
                        )
                    ),
                ),
            )
            origin = dict(
                source_instance="private-source",
                service_instance=f"private-service-{index}",
                data_environment="historical_copy",
            )
            self.inputs[name] = dict(inputSchema=dict(type="object", properties={}))
            self.responses[name] = dict(
                status="ok",
                provenance=origin,
                data=dict(
                    **origin,
                    read_only_api=True,
                    environment_basis="service_configuration",
                ),
            )

    async def prepare(self):
        return deepcopy(self.catalog)

    async def exact_contracts(self, names, current):
        return self.inputs

    async def call(self, key, args, current):
        assert not args
        self.calls.append(key)
        return dict(structuredContent=self.responses[key])


def test_role_based_checks_group_shared_ids_and_never_infer_production():
    client = Client()
    report = asyncio.run(check_sources(client, "historical_copy"))
    assert client.calls == ["renamed-1", "renamed-2"]
    assert report["distinct_source_ids"] == report["providers_without_description"] == 1
    assert report["distinct_service_ids"] == 2
    assert report["stop_reason"] is None
    assert (
        not report["independent_evidence_verified"]
        and not report["production_verified"]
    )
    assert "private" not in json.dumps(report)
    assert (
        asyncio.run(check_sources(client, "live_production"))["stop_reason"]
        == "environment_mismatch"
    )


@pytest.mark.parametrize("unsafe", ["annotation", "schema", "duplicate"])
def test_preflight_all_descriptions_before_dispatch(unsafe):
    client = Client()
    tool = client.catalog["tools"]["renamed-2"]
    if unsafe == "annotation":
        tool["annotations"]["readOnlyHint"] = False
    elif unsafe == "duplicate":
        tool["progressive"]["provider_id"] = "private-1"
    else:
        client.inputs["renamed-2"]["inputSchema"]["required"] = ["argument"]
    with pytest.raises(ValueError):
        asyncio.run(check_sources(client, "synthetic"))
    assert not client.calls


def test_no_declarations_or_unknown_stops():
    client = Client()
    for packet in client.responses.values():
        packet["data"]["environment_basis"] = "not_declared"
        packet["data"]["data_environment"] = packet["provenance"][
            "data_environment"
        ] = "unknown"
    assert (
        asyncio.run(check_sources(client, "synthetic"))["stop_reason"]
        == "environment_unknown"
    )
    client.catalog = catalog()
    assert (
        asyncio.run(check_sources(client, "synthetic"))["stop_reason"]
        == "no_source_description"
    )


@pytest.mark.parametrize("change", ["provenance", "source", "view", "publication"])
def test_discard_partial_evidence_on_conflict_or_reauthorization(change):
    client = Client()
    packet = client.responses["renamed-2"]
    if change in ("view", "publication"):
        original = client.prepare

        async def prepare():
            result = await original()
            if client.calls:
                field = "access_view_id" if change == "view" else "publication_revision"
                result["progressive"][field] = "new"
            return result

        client.prepare = prepare
        result = asyncio.run(check_sources(client, "historical_copy"))
        assert result["stop_reason"] == (
            "access_view_mismatch" if change == "view" else "publication_mismatch"
        )
        assert "descriptions" not in result and not result["baseline_matched"]
        return
    else:
        packet["data"]["data_environment"] = "synthetic"
        if change == "source":
            packet["provenance"]["data_environment"] = "synthetic"
    with pytest.raises(ValueError):
        asyncio.run(check_sources(client, "historical_copy"))


def accepted(client):
    return asyncio.run(check_sources(client, "historical_copy"))


@pytest.mark.parametrize(
    "field", ["instance", "access_view", "contracts", "publication", "providers"]
)
def test_baseline_rejects_wrong_target_before_source_dispatch(field):
    client = Client()
    baseline = accepted(client)
    client.calls.clear()
    if field == "instance":
        client.catalog["instance"]["instance_id"] = "other"
    elif field == "access_view":
        client.catalog["progressive"]["access_view_id"] = "other"
    elif field == "publication":
        client.catalog["progressive"]["publication_revision"] = "private-new"
    elif field == "contracts":
        client.catalog["tools"]["private-tool"]["progressive"][
            "tool_contract_revision"
        ] = "new"
    else:
        del client.catalog["tools"]["renamed-1"]["progressive"]["capability"]
    report = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert report["stop_reason"] == field + "_mismatch"
    assert not client.calls and "private" not in json.dumps(report)


@pytest.mark.parametrize("field", ["source_instance", "service_instance"])
def test_same_environment_cannot_hide_replaced_source_or_service(field):
    client = Client()
    baseline = accepted(client)
    baseline["descriptions"].reverse()
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] is None and result["baseline_matched"]
    client.calls.clear()
    packet = client.responses["renamed-1"]
    packet["data"][field] = packet["provenance"][field] = "private-replacement"
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == field + "_mismatch"
    assert client.calls == ["renamed-1"]
    assert "private" not in json.dumps(result) and "descriptions" not in result


@pytest.mark.parametrize(
    "change",
    ["failed", "missing", "legacy_publication", "duplicate", "environment", "empty"],
)
def test_rejects_unusable_baseline_without_source_calls(change):
    client = Client()
    baseline = accepted(client)
    client.calls.clear()
    if change == "failed":
        baseline["stop_reason"] = "environment_unknown"
    elif change == "missing":
        del baseline["instance_sha256"]
    elif change == "legacy_publication":
        del baseline["publication_sha256"]
    elif change == "duplicate":
        baseline["descriptions"] *= 2
    elif change == "environment":
        baseline["expected_environment"] = "live_production"
    else:
        baseline["descriptions"] = []
    with pytest.raises(ValueError):
        asyncio.run(check_sources(client, "historical_copy", baseline))
    assert not client.calls


@pytest.mark.parametrize("label", ["unknown", "live_production"])
def test_pinned_environment_change_stops_at_first_service(label):
    client = Client()
    baseline = accepted(client)
    client.calls.clear()
    packet = client.responses["renamed-1"]
    packet["data"]["data_environment"] = packet["provenance"]["data_environment"] = (
        label
    )
    if label == "unknown":
        packet["data"]["environment_basis"] = "not_declared"
    report = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert report["stop_reason"] == (
        "environment_unknown" if label == "unknown" else "environment_mismatch"
    )
    assert client.calls == ["renamed-1"]
    assert not report["baseline_matched"] and "descriptions" not in report


@pytest.mark.parametrize(
    "change", ["service", "source", "environment", "extra", "missing", "null"]
)
def test_untrusted_read_constraints_rejected_before_second_provider(change):
    from scripts.check_capstone_catalog import fingerprint

    client = Client()
    data = client.responses["renamed-1"]["data"]
    constraints = dict(
        expected_data_environment=data["data_environment"],
        expected_source_sha256=fingerprint(data["source_instance"]),
        expected_service_sha256=fingerprint(data["service_instance"]),
    )
    data["read_constraints"] = constraints
    assert accepted(client)["stop_reason"] is None
    client.calls.clear()
    if change in ("service", "source"):
        constraints[f"expected_{change}_sha256"] = fingerprint("replacement")
    elif change == "environment":
        constraints["expected_data_environment"] = "live_production"
    elif change == "extra":
        constraints["request"] = {"table": "unexpected"}
    elif change == "missing":
        del constraints["expected_service_sha256"]
    else:
        data["read_constraints"] = None
    with pytest.raises(ValueError, match="constraints"):
        accepted(client)
    assert client.calls == ["renamed-1"]


def test_reviewed_target_requires_unique_match_and_unchanged_authorization():
    from scripts.check_capstone_sources import select_target

    client = Client()
    baseline = accepted(client)
    first = baseline["descriptions"][0]
    args = (client.catalog, "historical_copy", baseline, first["source_sha256"])
    assert select_target(*args) == ("ambiguous_target", None)
    assert select_target(*args, "0" * 64) == ("target_unavailable", None)
    assert select_target(*args, first["service_sha256"]) == (
        "ok",
        ("private-1", first["service_sha256"], first["source_sha256"]),
    )
    client.catalog["progressive"]["access_view_id"] = "other"
    assert select_target(*args, first["service_sha256"]) == (
        "access_view_mismatch",
        None,
    )


@pytest.mark.parametrize("new", [False, None])
def test_reviewed_preflight_policy_cannot_disappear_or_change(new):
    client = Client()
    data = client.responses["renamed-1"]["data"]
    data["require_query_ref"] = True
    baseline = accepted(client)
    assert baseline["descriptions"][0]["require_query_ref"] is True
    client.calls.clear()
    if new is None:
        del data["require_query_ref"]
    else:
        data["require_query_ref"] = new
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "preflight_policy_changed"
    assert client.calls == ["renamed-1"]


def test_preflight_enforcement_requires_review_even_for_older_baselines():
    client = Client()
    baseline = accepted(client)
    assert "require_query_ref" not in baseline["descriptions"][0]
    client.responses["renamed-1"]["data"]["require_query_ref"] = True
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "preflight_policy_changed"


def test_invalid_preflight_policy_is_not_coerced():
    client = Client()
    client.responses["renamed-1"]["data"]["require_query_ref"] = "false"
    with pytest.raises(ValueError, match="preflight policy"):
        accepted(client)


@pytest.mark.parametrize("new", ["unavailable", None])
def test_pinned_revision_mode_cannot_change_or_disappear(new):
    client = Client()
    packet = client.responses["renamed-1"]
    packet["provenance"]["driver"] = "sqlite"
    packet["data"]["source_revision_mode"] = "sqlite-v1"
    baseline = accepted(client)
    assert baseline["descriptions"][0]["source_revision_mode"] == "sqlite-v1"
    if new is None:
        del packet["data"]["source_revision_mode"]
    else:
        packet["data"]["source_revision_mode"] = new
    client.calls.clear()
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "source_revision_mode_changed"
    assert client.calls == ["renamed-1"]


@pytest.mark.parametrize("mode", [False, "unknown", "sqlite-v1"])
def test_reject_invalid_or_contradictory_driver_claims(mode):
    client = Client()
    packet = client.responses["renamed-1"]
    packet["provenance"]["driver"] = "dameng"
    packet["data"]["source_revision_mode"] = mode
    with pytest.raises(ValueError, match="revision mode"):
        asyncio.run(check_sources(client, "historical_copy"))


@pytest.mark.parametrize("new", ["sqlite", None])
def test_driver_change_or_loss_stops_before_next_service(new):
    client = Client()
    origin = client.responses["renamed-1"]["provenance"]
    origin["driver"] = "private-driver"
    baseline = accepted(client)
    assert "private-driver" not in json.dumps(baseline)
    if new is None:
        del origin["driver"]
    else:
        origin["driver"] = new
    client.calls.clear()
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "driver_changed"
    assert client.calls == ["renamed-1"]
    assert "descriptions" not in result


def test_invalid_driver_digest_rejected_before_discovery_calls():
    client = Client()
    baseline = accepted(client)
    baseline["descriptions"][0]["driver_sha256"] = "dameng"
    client.calls.clear()
    with pytest.raises(ValueError, match="fingerprint"):
        asyncio.run(check_sources(client, "historical_copy", baseline))
    assert not client.calls


@pytest.mark.parametrize("new", [False, None])
def test_mandatory_read_policy_cannot_disappear_or_change(new):
    from scripts.check_capstone_catalog import fingerprint

    client = Client()
    data = client.responses["renamed-1"]["data"]
    data["require_read_constraints"] = True
    data["read_constraints"] = dict(
        expected_data_environment=data["data_environment"],
        expected_source_sha256=fingerprint(data["source_instance"]),
        expected_service_sha256=fingerprint(data["service_instance"]),
    )
    baseline = accepted(client)
    assert baseline["descriptions"][0]["require_read_constraints"] is True
    client.calls.clear()
    if new is None:
        del data["require_read_constraints"]
    else:
        data["require_read_constraints"] = new
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "read_constraint_policy_changed"
    assert client.calls == ["renamed-1"]
    assert "descriptions" not in result


@pytest.mark.parametrize("invalid", [True, "true", 1, None])
def test_reject_required_policy_without_valid_guards(invalid):
    client = Client()
    client.responses["renamed-1"]["data"]["require_read_constraints"] = invalid
    with pytest.raises(ValueError, match="read constraint policy"):
        accepted(client)


def test_newly_mandatory_read_policy_requires_new_baseline():
    from scripts.check_capstone_catalog import fingerprint

    client = Client()
    baseline = accepted(client)
    client.calls.clear()
    data = client.responses["renamed-1"]["data"]
    data["require_read_constraints"] = True
    data["read_constraints"] = dict(
        expected_data_environment=data["data_environment"],
        expected_source_sha256=fingerprint(data["source_instance"]),
        expected_service_sha256=fingerprint(data["service_instance"]),
    )
    result = asyncio.run(check_sources(client, "historical_copy", baseline))
    assert result["stop_reason"] == "read_constraint_policy_changed"
    assert client.calls == ["renamed-1"]
