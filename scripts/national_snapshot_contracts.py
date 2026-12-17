"""Build offline registrations from the exact provider schemas. No publication or credentials."""

import json

from data_gateway.registration_contract import validate_contract
from epri_national_dispatch_bus.contracts import contract_directory
from epri_national_dispatch_bus.offline_snapshot import SNAPSHOT_GUIDANCE, TOOLS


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
            version=doc["version"] + "-offline",
            scope="complete",
            title="国调离线目录" if name.endswith("discovery") else "国调离线指标",
            description=SNAPSHOT_GUIDANCE["purpose"],
        )
        for tool in doc["tools"]:
            tool["description"] = (
                "仅限离线目录快照，禁止回源、对象实证和业务取数。" + tool["description"]
            )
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
