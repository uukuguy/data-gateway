"""Build offline registrations from the exact provider schemas. No publication or credentials."""

import json

from data_gateway.registration_contract import validate_contract
from epri_national_dispatch_bus.contracts import contract_directory
from epri_national_dispatch_bus.offline_snapshot import SNAPSHOT_GUIDANCE, TOOLS, describe_snapshot_parameters


DESCRIPTIONS = {
    "discover_national_bus": "国调离线业务地图入口。同一对象与原窗口的分项用 business_goals（1–6 项）一次解析，单项用 business_goal。口径歧义看 choice_points。即使缺对象名录返回 partial，也可按 provenance.next_actions 批量核对目录。缺绑定或数值时停止取数。",
    "search_national_directory": "国调离线目录。用 kind=metrics、table 和 queries（1–8 个指标编码或关键词）核对原名、口径及 OBJ_ID。登记表冲突看 recommended_measurement_method。也可查 types、tables、fields。声明不能证明原窗口有数。",
    "discover_national_measurements": "国调离线量测声明。无参查看方法。已有可靠国调对象编码时传 method、object_ids 和 metric_id 或 metric_ids 核对声明。缺对象编码请先查 search_national_directory，勿猜码。无法验证来源绑定或时间覆盖。",
}

def _strip_live_discovery_conditions(tool):
    # This builder consumes live contracts. Even identically named tools in a
    # historical snapshot may have different limits, bindings and job policies.
    summary = tool["contract"].get("capability_summary")
    if summary:
        for key in ("applicable_questions", "prerequisites", "out_of_scope", "search_aliases"):
            summary.pop(key, None)


def registrations():
    docs = []
    for name in ("national_service_discovery", "national_measurement_data"):
        doc = json.loads((contract_directory() / f"{name}.json").read_text())
        doc["tools"] = [tool for tool in doc["tools"] if tool["name"] in TOOLS]
        doc["metadata"].pop("task_contract", None)
        doc["metadata"].update(
            data_environment="historical_copy", self_description=SNAPSHOT_GUIDANCE
        )
        doc.update(
            version=doc["version"] + "-offline.2",
            scope="complete",
            title="国调离线目录" if name.endswith("discovery") else "国调离线指标",
            description=SNAPSHOT_GUIDANCE["purpose"],
        )
        for tool in doc["tools"]:
            name = tool["name"]
            _strip_live_discovery_conditions(tool)
            tool["description"] = DESCRIPTIONS[name] + "仅限离线目录快照，禁止回源、对象实证和业务取数。"
            summary = tool["contract"]["capability_summary"]
            summary["companion_tools"] = [other for other in DESCRIPTIONS if other != name]
            describe_snapshot_parameters(tool["input_schema"])
            tool["contract"]["usage"]["purpose"] = tool["description"]
        docs.append(validate_contract(doc))
    return docs


if __name__ == "__main__":
    print(
        json.dumps(
            {"contract_version": 1, "registrations": registrations()},
            ensure_ascii=False,
            indent=2,
        )
    )


def replay_registrations(*, model_transport=False):
    """Private local integration only. Keep the metadata-only publication unchanged."""
    purpose = "国调历史回放，含安徽电网 2026-12-01 分钟数据。先发现对象与指标，再以 lookup_source=true 核对原窗口并取数。未收录不代表生产无数据。"
    docs = []
    for group in ("national_service_discovery", "national_model_data", "national_measurement_data",
                  "national_structured_query", "national_file_delivery"):
        doc = json.loads((contract_directory() / f"{group}.json").read_text())
        if model_transport and group == "national_model_data":
            doc = with_model_transport(doc)
        doc["tools"] = [t for t in doc["tools"] if t["name"] not in {
            "lookup_national_dictionary", "advance_national_query", "cancel_national_query"}]
        task = doc["metadata"].get("task_contract")
        if task:
            task["returned_by"] = [n for n in task["returned_by"] if n in {t["name"] for t in doc["tools"]}]
        doc["metadata"].update(data_environment="historical_copy")
        doc["metadata"]["self_description"]["purpose"] = purpose
        doc.update(version=doc["version"] + "-replay.1", description=purpose)
        for tool in doc["tools"]:
            _strip_live_discovery_conditions(tool)
            tool["description"] = "仅查询本机历史回放。"+tool["description"]
            tool["contract"]["usage"]["purpose"] = tool["description"]
        docs.append(validate_contract(doc))
    return docs


def with_model_transport(doc):
    """Use only where the generic network_model toolset is excluded."""
    from copy import deepcopy
    from epri_national_dispatch_bus import implementation
    doc = deepcopy(doc)
    listing = next(t for t in doc["tools"] if t["name"] == "list_national_grid_cases")
    listing["description"] += " mounted_provinces 列出本批已挂载的省网历史拓扑。"
    listing["contract"]["usage"]["purpose"] = listing["description"]
    template = next(t for t in doc["tools"] if t["name"] == "read_national_grid_case")
    opening = next(t for t in doc["tools"] if t["name"] == "get_national_grid_case")
    opening["description"] += " 客户端导入使用 artifact_ref 和标准模型包传输接口，不要将拓扑当作可运行潮流的算例。"
    opening["description"] += " 历史资料包含同刻机组有功无功、绕组抽头的查询覆盖与实测记录，按数据源分开。"
    opening["contract"]["usage"]["purpose"] = opening["description"]
    for name in ("get_network_model_artifact","read_network_model_artifact"):
        tool = implementation.make_tool(getattr(implementation, name), name)
        entry = deepcopy(template)
        entry.update(id=name, name=name, description=tool.description, input_schema=tool.parameters,
                     output_schema=tool.output_schema, annotations=tool.annotations.model_dump(exclude_none=True))
        entry["execution"]["target"] = "epri_national_dispatch_bus.implementation:" + name
        entry["contract"]["usage"]["purpose"] = entry["description"]
        doc["tools"].append(entry)
    return validate_contract(doc)
