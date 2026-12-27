from copy import deepcopy
from types import SimpleNamespace

from data_gateway.progressive_discovery import Snapshot
from data_gateway.server import RegisteredToolManager
from test_capability_discovery_sections import fixture


def graph():
    service, source = fixture(
        {
            "capability_summary": {
                "companion_tools": ["next", "next", "off", "foreign", "missing"]
            }
        }
    )
    source.annotations = None
    runtime = service.runtime
    for identifier, name in (
        ("next", "renamed"),
        ("off", "off"),
        ("foreign", "foreign"),
    ):
        target = deepcopy(source)
        target.contract = {}
        target.definition.tool_id = identifier
        target.definition.name = name
        if name == "foreign":
            target.provider_metadata["provider_id"] = "other"
        runtime.tools[name] = target
        if name != "off":
            runtime.published.add(name)
    return service, source


def check_views(service, expected):
    runtime = service.runtime
    name = "bus__fetch"
    manager = RegisteredToolManager(SimpleNamespace(list_tools=lambda: []), runtime)
    listed = next(t for t in manager.list_tools() if t.name == name)
    snapshot = Snapshot(service, {"instance_id": "test"}, "view")
    page = snapshot.catalog({"view": "tools"})
    summary = next(t for t in page["items"] if t["name"] == name)["capability"]
    discovered = next(t for t in service.discover()["tools"] if t["name"] == name)
    for value in [
        summary,
        discovered["capability"],
        listed.meta["data-gateway/capability"],
    ]:
        assert value["semantics"]["companion_tools"] == expected
    for section in ("complete", "usage"):
        assert (
            service.describe(tool_name=name, section=section)["capability_summary"][
                "companion_tools"
            ]
            == expected
        )
    return summary["summary_revision"]


def test_links_follow_current_publication_without_changing_registration():
    service, source = graph()
    before = deepcopy(source.contract)
    first = check_views(service, ["renamed"])
    service.runtime.published.remove("renamed")
    assert check_views(service, []) != first
    service.runtime.published.add("renamed")
    assert check_views(service, ["renamed"]) == first
    assert source.contract == before


def test_ambiguous_id_and_name_do_not_choose_a_tool():
    service, _ = graph()
    target = deepcopy(service.runtime.tools["renamed"])
    target.definition.name, target.definition.tool_id = "next", "other-id"
    service.runtime.tools["next"] = target
    service.runtime.published.add("next")
    check_views(service, [])


def test_native_links_resolve_only_on_the_same_connection():
    service, source = graph()
    for name, native in (("bus__fetch", "first"), ("renamed", "next")):
        tool = service.runtime.tools[name]
        tool.definition.execution.kind = "mcp"
        tool.definition.execution.target = "one/" + native
        tool.definition.tool_id = name
    check_views(service, ["renamed"])
    target = service.runtime.tools["renamed"].definition.execution
    target.environment_id = "other"
    check_views(service, [])
    target.environment_id = source.definition.execution.environment_id
    check_views(service, ["renamed"])
    target.target = "two/next"
    check_views(service, [])


def test_exploration_cannot_override_published_identity():
    service, _ = fixture(
        {
            "capability_summary": {
                "exploration": {
                    "role": "lookup",
                    "tool": "hidden",
                    "provider_id": "other",
                }
            }
        }
    )
    entry = service.discover()["exploration_entrypoints"][0]
    assert (entry["tool"], entry["provider_id"]) == ("bus__fetch", "bus")


def test_reference_links_follow_actual_dataset_publications(tmp_path):
    from pathlib import Path

    from data_gateway.registered_contracts import RegisteredContracts
    from data_gateway.service import Gateway
    from data_gateway.toolset_management import ToolsetManagement

    config = Path(__file__).resolve().parents[1] / "examples/synthetic/gateway.json"
    runtime = ToolsetManagement(Gateway.from_file(config), tmp_path / "state").runtime
    service = RegisteredContracts(runtime, [])

    def directory():
        snapshot = Snapshot(service, {"instance_id": "example"}, "granted")
        return {row["name"]: row["capability"] for row in snapshot.catalog({"view": "tools"})["items"]}

    before = directory()
    assert before["get_operation_series"]["semantics"]["companion_tools"] == ["find_operation_data"]
    assert before["get_operation_series"]["semantics"]["input_reference_kinds"] == [
        {"kind": "registered_dataset", "parameter": "data_ref"}
    ]
    assert before["find_operation_data"]["semantics"]["output_reference_kinds"] == [
        {"kind": "registered_dataset", "field": "data_ref"}
    ]
    assert set(before["find_operation_data"]["semantics"]["companion_tools"]) == {
        "get_operation_series", "get_operation_statistics"
    }
    runtime.published.remove("find_operation_data")
    after = directory()
    assert after["get_operation_series"]["semantics"]["companion_tools"] == []
    assert before["get_operation_series"]["summary_revision"] != after["get_operation_series"]["summary_revision"]


def test_installed_dependencies_are_declared_by_the_same_provider():
    import json
    from pathlib import Path

    files = Path(__file__).resolve().parents[1] / "src/data_gateway/assets/toolsets/defaults"
    installed = {}
    for path in files.glob("*.json"):
        document = json.loads(path.read_text())
        for tool in document["tools"]:
            installed[tool["name"]] = (document["metadata"]["provider_id"], tool)
    for name, producer in [
        ("fetch_production_measurements", "prepare_production_measurement_query"),
        ("query_object_series", "list_object_metrics"),
        ("list_object_metrics", "find_business_objects"),
        ("discover_metric_sources", "list_object_metrics"),
        ("get_metric_availability", "list_object_metrics"),
        ("list_metric_coverage_index", "list_object_metrics"),
    ]:
        provider, tool = installed[name]
        assert producer in tool["contract"]["capability_summary"]["companion_tools"]
        assert provider == installed[producer][0]
        assert installed[producer][1]["annotations"]["readOnlyHint"] is True
