"""Check a directly cited task metric against private reference rows without a gateway."""

import argparse
import json
from pathlib import Path
import re

from data_gateway.agent_environment import EvidenceInvalidated, TaskEnvironment
from scripts.capstone_compare import check_counts, number, recompute, valid_reference
from scripts.capstone_field_errors import read_receipt
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_schema import aggregate_request
from scripts.check_capstone_sources import ENVIRONMENTS


def cited_chain(root, metric_id):
    def read(name):
        return read_receipt(root / name, exact_decimals=True)

    state = read("run.json")
    if state["status"] != "complete" or state.get("evidence_usable", True) is not True:
        raise ValueError
    metrics = read("document.json")["metrics"]
    [metric] = [item for item in metrics if item["id"] == metric_id]
    ref = metric["ref"]
    match = re.fullmatch(r"/data/rows/0/([A-Za-z][A-Za-z0-9_]{0,31})", ref["pointer"])
    if not match:
        raise ValueError
    evidence = read("evidence.json")
    key = ref["evidence_id"]
    item = evidence[key]
    plan_id = item["preflight_evidence_id"]
    info_id = item["source_description_id"]
    plan, info = evidence[plan_id], evidence[info_id]
    ids = [info_id, plan_id, key]
    if not all(re.fullmatch("e[0-9]{4,}", k) for k in ids):
        raise ValueError
    if not int(info_id[1:]) < int(plan_id[1:]) < int(key[1:]):
        raise ValueError
    if not (
        type(info["source_group"]) is int
        and info["source_group"] > 0
        and isinstance(state["delivery"]["citations"], list)
        and set(ids) <= set(state["delivery"]["citations"])
        and plan["source_description_id"] == info_id
        and info["source_group"] == plan["source_group"] == item["source_group"]
        and not item.get("query_truncated")
        and all(entry["result"]["status"] == "ok" for entry in (info, plan, item))
    ):
        raise ValueError
    requirements = read("effective-requirements.json")["data"]
    env = requirements["expected_data_environment"]
    if (
        env in ("synthetic", "recorded_sample")
        and requirements["allow_synthetic"] is not True
    ):
        raise ValueError
    tools = read("discovery.json")["tools"]
    if env not in ENVIRONMENTS or len({tool["name"] for tool in tools}) != len(tools):
        raise ValueError
    return TaskEnvironment(env, tools), info, plan, item, match[1]


def verify_chain(policy, info, plan, item, ref):
    """Recheck the saved identities and plan without calling the recorded endpoints."""
    provider = policy.descriptions[info["tool"]]
    if (
        policy.queries.executions[item["tool"]] != plan["tool"]
        or policy.readers[item["tool"]] != provider
        or policy.environment != ref["data_environment"]
        or info["arguments"] != {}
        or info["result"].get("error") is not None
    ):
        return False
    result = policy.accept(info["tool"], info["result"])
    if result["status"] != "ok":
        return False
    guards = policy.reviewed[provider]
    if any(
        guards["expected_" + k] != ref[k] for k in ("source_sha256", "service_sha256")
    ):
        return False
    driver = result["provenance"]["driver"]
    revision = ref["source_revision"]
    if driver == "sqlite":
        if not isinstance(revision, str) or not re.fullmatch(
            "sqlite-v1:[0-9a-f]{64}", revision
        ):
            return False
    elif driver != "dameng" or revision is not None:
        return False
    request = item["arguments"]["request"]
    for turn, entry in enumerate((plan, item)):
        args = entry["arguments"]
        expected = policy.prepare(entry["tool"], dict(request=request), turn=turn)
        # A previous directory read may already have pinned the preflight.
        if turn == 0 and revision and "expected_source_revision" in args:
            expected["expected_source_revision"] = revision
        if fingerprint(expected) != fingerprint(args):
            return False
        reply = policy.accept(entry["tool"], entry["result"], args=args, turn=turn)
        if reply["status"] != "ok" or reply["data"].get("source_revision") != revision:
            return False
    return True


def compare_task(root, metric_id, ref):
    if not valid_reference(ref):
        return "invalid_reference", False
    policy, info, plan, item, alias = cited_chain(root, metric_id)
    request = item["arguments"]["request"]
    aggregates = request["aggregates"]
    counted = len(aggregates) == 4
    expected = aggregate_request(
        dict(
            table_ref=ref["table"],
            field_bindings=dict(numeric=ref["numeric_field"], time=ref["time_field"]),
        ),
        ref["op"],
        ref["window"],
        with_counts=counted,
    )
    if "limit" in request:
        if type(request["limit"]) is not int:
            return "metric_context_mismatch", False
        expected["limit"] = request["limit"]
    else:
        del expected["limit"]
    for field in ("joins", "group_by", "columns"):
        if field in request:
            expected[field] = []
    if "expected_field_context_sha256" in request:
        if not re.fullmatch("[a-f0-9]{64}", request["expected_field_context_sha256"]):
            return "metric_context_mismatch", False
        expected["expected_field_context_sha256"] = request[
            "expected_field_context_sha256"
        ]
    # Match aggregation roles by operation and field, independent of alias and order.
    roles = {(a["op"], a["field"]): a["as"] for a in expected["aggregates"]}
    aliases = {a["as"]: roles.get((a["op"], a["field"])) for a in aggregates}
    if (
        len(aliases) != len(aggregates)
        or set(aliases.values()) != set(roles.values())
        or aliases.get(alias) != "metric"
        or any(set(a) != {"as", "op", "field"} for a in aggregates)
    ):
        return "metric_context_mismatch", False
    expected["aggregates"] = aggregates
    if expected != request:
        return "metric_context_mismatch", False
    if not verify_chain(policy, info, plan, item, ref):
        return "task_binding_mismatch", False
    data = item["result"]["data"]
    prepared = plan["result"]["data"]
    if (
        data["whole_result_returned"] is not True
        or data["returned_rows"] != 1
        or data["outputs"] != prepared["outputs"]
        or data["outputs"] != list(aliases)
        or prepared["limit"] != data["limit"]
        or data["tables"] != prepared["tables"]
        or len(data["tables"]) != 1
        or data["tables"][0]["table_ref"] != ref["table"]
        or data["tables"][0]["alias"] != "t"
        or not re.fullmatch("[a-f0-9]{64}", data["tables"][0]["schema_sha256"])
        or data.get("field_context_sha256") != prepared.get("field_context_sha256")
        or data.get("field_context_sha256")
        != request.get("expected_field_context_sha256")
        or set(data["rows"][0]) != set(aliases)
    ):
        return "invalid_result", False
    row = {role: data["rows"][0][name] for name, role in aliases.items()}
    if number(row["metric"]) != recompute(ref["rows"], ref["op"], ref["window"]):
        return "aggregate_mismatch", False
    reason = check_counts(row, ref["rows"]) if counted else None
    return reason, counted and reason is None


def main(argv):
    parser = argparse.ArgumentParser(
        prog="data-gateway-check.pyz compare-task", description=__doc__
    )
    parser.add_argument("--task-dir", required=True, type=Path)
    parser.add_argument("--metric-id", required=True)
    parser.add_argument("--reference", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        reason, counts = compare_task(
            args.task_dir,
            args.metric_id,
            read_receipt(args.reference, exact_decimals=True),
        )
    except (
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
        EvidenceInvalidated,
    ):
        reason, counts = "invalid_task_evidence", False
    print(
        json.dumps(
            dict(
                scope="offline_task_metric",
                stop_reason=reason,
                task_metric_matched=reason is None,
                window_counts_matched=counts,
                gateway_contacted=False,
                query_executed_by_checker=False,
                independent_source_verified=False,
                coverage_verified=False,
                production_verified=False,
                business_answer_verified=False,
            )
        )
    )
    if reason:
        raise SystemExit(2)
