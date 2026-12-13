import json

import pytest

from scripts.check_capstone_catalog import catalog_receipt


def catalog():
    return dict(
        instance=dict(instance_id="private-instance"),
        progressive=dict(
            publication_revision="private-publication", access_view_id="private-view"
        ),
        tools={
            name: dict(
                name=name,
                progressive=dict(provider_id=provider, tool_contract_revision="v1"),
            )
            for name, provider in [("private-tool", "private-service"), ("other", None)]
        },
    )


def test_catalog_only_redacts_identities_and_tolerates_different_inventories():
    data = catalog()
    receipt = catalog_receipt(data)
    assert receipt["admitted_tools"] == 2
    assert receipt["tools_without_provider"] == receipt["visible_providers"] == 1
    assert not receipt["production_verified"] and not receipt["business_data_verified"]
    assert "private" not in json.dumps(receipt)
    data["tools"] = dict(reversed(data["tools"].items()))
    assert catalog_receipt(data) == receipt
    data["tools"].pop("private-tool")
    assert catalog_receipt(data)["visible_providers"] == 0
    assert catalog_receipt(data)["contracts_sha256"] != receipt["contracts_sha256"]


def test_separate_instance_access_and_contract_changes():
    data = catalog()
    original = catalog_receipt(data)
    data["instance"]["instance_id"] = "another"
    data["progressive"]["access_view_id"] = "changed"
    data["tools"]["other"]["progressive"]["tool_contract_revision"] = "v2"
    current = catalog_receipt(data)
    for key in ("instance_sha256", "access_view_sha256", "contracts_sha256"):
        assert current[key] != original[key]


def test_ambiguous_identity_is_rejected():
    data = catalog()
    data["tools"]["other"]["name"] = "private-tool"
    with pytest.raises(ValueError):
        catalog_receipt(data)


def test_publication_rules_are_bound_separately_from_tool_contracts():
    view = catalog()
    before = catalog_receipt(view)
    view["progressive"]["publication_revision"] = "private-revised-rules"
    after = catalog_receipt(view)
    assert before["contracts_sha256"] == after["contracts_sha256"]
    assert before["publication_sha256"] != after["publication_sha256"]
    assert "private" not in json.dumps(after)


@pytest.mark.parametrize("revision", [None, "", " ", 42, {}])
def test_unusable_publication_revision_rejected(revision):
    view = catalog()
    view["progressive"]["publication_revision"] = revision
    with pytest.raises(ValueError):
        catalog_receipt(view)
