import pytest

from data_gateway.progressive_discovery import ProtocolError
from test_provider_entry_tools import setup_catalog, snapshot


def catalog():
    service, add = setup_catalog()
    for name, provider, role in [
        ("a_execute", "east", "query-execution/1"),
        ("b_plan", "east", "query-preflight/1"),
        ("c_plan", "east", "query-preflight/1"),
        ("d_plan", "west", "query-preflight/1"),
        ("secret", "west", "private/1"),
    ]:
        tool = add(name, provider, declared=False)
        tool.contract["capability_summary"] = {"operation_role": role, "purpose": name}
    service.runtime.published.remove("secret")
    entry = add("z_entry", "east")
    entry.contract["capability_summary"] = {
        "exploration": {"role": "source-description/1", "arguments": {}},
        "purpose": "start",
    }
    return snapshot(service)


def test_grouped_catalog_lists_roles_without_promoting_ordinary_tools():
    page = catalog().catalog({})
    east, west = page["items"]
    assert east["tool_count"] == 4
    assert east["operation_roles"] == ["query-execution/1", "query-preflight/1"]
    assert [tool["name"] for tool in east["entry_tools"]] == ["z_entry"]
    assert east["purpose_samples"][0] == "start"
    assert west["entry_tools"] == []
    assert west["operation_roles"] == ["query-preflight/1"]
    assert "private/1" not in str(page)
    assert not page["source_accessed"]


def test_combined_filters_bind_cursors_and_never_expand_visibility():
    snap = catalog()
    request = dict(
        view="tools", provider_id="east", operation_role="query-preflight/1", limit=1
    )
    first = snap.catalog(request)
    assert first["total"] == 2 and not first["entry_tools"]
    assert first["items"][0]["name"] == "b_plan"
    follow = dict(
        request, cursor=first["next_cursor"], publication_revision=snap.revision
    )
    assert snap.catalog(follow)["items"][0]["name"] == "c_plan"
    for change in (
        dict(provider_id="west"),
        dict(operation_role="query-execution/1"),
        dict(discovery_role="source-description/1"),
    ):
        with pytest.raises(ProtocolError) as error:
            snap.catalog({**follow, **change})
        assert error.value.code == "invalid_cursor"
    for fields in (
        dict(provider_id="denied"),
        dict(operation_role="private/1"),
        dict(operation_role="query-preflight/2"),
    ):
        assert snap.catalog(fields)["items"] == []
    grouped = snap.catalog(dict(operation_role="query-preflight/1"))
    assert [g["tool_count"] for g in grouped["items"]] == [2, 1]
    assert all(not g["entry_tools"] for g in grouped["items"])
    entry = snap.catalog(dict(view="tools", discovery_role="source-description/1"))
    assert entry["entry_tools"] == ["z_entry"] and entry["total"] == 1


def test_group_role_limit_does_not_hide_exact_matches():
    service, add = setup_catalog()
    for i in range(18):
        tool = add(f"read{i}", "east", declared=False)
        tool.contract["capability_summary"] = {"operation_role": f"read-{i:02}/1"}
    snap = snapshot(service)
    group = snap.catalog({})["items"][0]
    assert group["operation_roles_truncated"] and len(group["operation_roles"]) == 16
    selected = snap.catalog(dict(view="tools", operation_role="read-17/1"))
    assert [row["name"] for row in selected["items"]] == ["read17"]


def test_provider_filter_does_not_leak_other_groups_or_entries():
    snap = catalog()
    groups = snap.catalog(dict(provider_id="west", toolset_id="data"))
    assert groups["total"] == 1
    assert groups["items"][0]["provider_id"] == "west"
    assert groups["items"][0]["entry_tools"] == []
    assert (
        snap.catalog(
            dict(
                view="tools", provider_id="west", discovery_role="source-description/1"
            )
        )["total"]
        == 0
    )
