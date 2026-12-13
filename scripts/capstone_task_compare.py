"""Check a task metric and its calculations against private reference rows without a gateway."""

import argparse
from dataclasses import dataclass
from decimal import Decimal
import math
import json
from pathlib import Path
import re

from data_gateway.agent_environment import EvidenceInvalidated, TaskEnvironment
from scripts.capstone_compare import check_counts, number, recompute, valid_reference
from scripts.capstone_field_errors import read_receipt
from scripts.capstone_task_display import verify_display
from scripts.capstone_task_trace import check_trace
from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_schema import aggregate_request
from scripts.check_capstone_sources import ENVIRONMENTS


@dataclass
class TaskSnapshot:
    evidence: dict
    citations: set
    environment: str
    tools: list
    document: dict
    format: str
    delivery: dict
    artifact: str
    state: dict
    contracts: dict | None
    chain_ids: set


def load_metric(root, metric_id):
    def read(name):
        return read_receipt(root / name, exact_decimals=True)

    state = read("run.json")
    if state["status"] != "complete" or state.get("evidence_usable", True) is not True:
        raise ValueError
    document = read("document.json")
    metrics = document["metrics"]
    [metric] = [item for item in metrics if item["id"] == metric_id]
    ref = metric["ref"]
    effective = read("effective-requirements.json")
    requirements = effective["data"]
    env = requirements["expected_data_environment"]
    if (
        env in ("synthetic", "recorded_sample")
        and requirements["allow_synthetic"] is not True
    ):
        raise ValueError
    discovery = read("discovery.json")
    tools = discovery["tools"]
    if env not in ENVIRONMENTS or len({tool["name"] for tool in tools}) != len(tools):
        raise ValueError
    citations = state["delivery"]["citations"]
    if not isinstance(citations, list):
        raise ValueError
    return TaskSnapshot(
        read("evidence.json"),
        set(citations),
        env,
        tools,
        document,
        effective.get("delivery", {}).get("format"),
        state["delivery"],
        state.get("artifact"),
        state,
        discovery.get("tool_contract_revisions"),
        set(),
    ), ref


def cited_chain(task, ref):
    evidence = task.evidence
    match = re.fullmatch(r"/data/rows/0/([A-Za-z][A-Za-z0-9_]{0,31})", ref["pointer"])
    if not match:
        raise ValueError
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
        and set(ids) <= task.citations
        and plan["source_description_id"] == info_id
        and info["source_group"] == plan["source_group"] == item["source_group"]
        and not item.get("query_truncated")
        and all(entry["result"]["status"] == "ok" for entry in (info, plan, item))
    ):
        raise ValueError
    task.chain_ids.update(ids)
    return TaskEnvironment(task.environment, task.tools), info, plan, item, match[1]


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


def compare_leaf(task, pointer, ref):
    if not valid_reference(ref):
        return "invalid_reference", False
    policy, info, plan, item, alias = cited_chain(task, pointer)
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


def calculation_value(value):
    """Accept only the finite JSON numbers that the task calculator can consume."""
    if type(value) is int:
        return value
    if type(value) is not Decimal:
        raise ValueError
    converted = float(value)
    if not math.isfinite(converted) or Decimal(str(converted)) != value:
        raise ValueError
    return converted


def calculate(operation, values, factor):
    """Replay the task client's numeric conventions after verifying every operand."""
    if not values:
        raise ValueError
    if operation == "sum":
        return math.fsum(values)
    if operation == "mean":
        return math.fsum(values) / len(values)
    if operation == "max":
        return max(values)
    if operation == "min":
        return min(values)
    if operation == "scale" and len(values) == 1:
        return values[0] * calculation_value(factor)
    if len(values) != 2:
        raise ValueError
    current, baseline = values
    if operation == "difference":
        return current - baseline
    if operation == "ratio":
        return current / baseline
    if operation == "percent_change":
        return (current / baseline - 1) * 100
    raise ValueError


def compare_task(task, pointer, ref):
    revisions = {}
    counted = True

    def visit(link, baseline, parent=None):
        nonlocal counted
        key = link["evidence_id"]
        if (
            key not in task.citations
            or not re.fullmatch(r"e[0-9]{4,}", key)
            or (parent is not None and int(key[1:]) >= int(parent[1:]))
        ):
            raise ValueError
        item = task.evidence[key]
        result = item["result"]
        if item["tool"] != "calculate":
            reason, counts = compare_leaf(task, link, baseline)
            if reason:
                return reason, None, set()
            counted &= counts
            source = baseline["source_sha256"]
            revision = baseline["source_revision"]
            if revisions.setdefault(source, revision) != revision:
                return "task_binding_mismatch", None, set()
            alias = link["pointer"].rsplit("/", 1)[1]
            value = calculation_value(result["data"]["rows"][0][alias])
            return None, value, {(source, baseline["service_sha256"])}

        args = item["arguments"]
        op = baseline.get("operation")
        fields = {"operation", "inputs"}
        if op == "scale":
            fields.add("factor")
        if set(baseline) != fields or not isinstance(baseline.get("inputs"), list):
            return "invalid_reference", None, set()
        if (
            link["pointer"] != "/value"
            or result["status"] != "ok"
            or result.get("error") is not None
            or result["operation"] != op
            or args["operation"] != op
            or not isinstance(args["inputs"], list)
            or args["inputs"] != result["inputs"]
            or len(args["inputs"]) != len(baseline["inputs"])
            or args.get("factor") != result.get("factor")
        ):
            return "calculation_context_mismatch", None, set()
        if op == "scale" and calculation_value(
            args.get("factor", 1)
        ) != calculation_value(baseline["factor"]):
            return "calculation_context_mismatch", None, set()
        values = []
        sources = set()
        for child, expected in zip(args["inputs"], baseline["inputs"], strict=True):
            reason, value, identities = visit(child, expected, key)
            if reason:
                return reason, None, set()
            values.append(value)
            sources.update(identities)
        if op == "percent_change" and len(sources) != 1:
            return "task_binding_mismatch", None, set()
        try:
            value = calculate(op, values, args.get("factor", 1))
        except (ValueError, ArithmeticError):
            return "invalid_calculation", None, set()
        if not math.isfinite(value) or calculation_value(result["value"]) != value:
            return "calculation_mismatch", None, set()
        return None, value, sources

    reason, value, _ = visit(pointer, ref)
    return reason, reason is None and counted, value


def main(argv):
    parser = argparse.ArgumentParser(
        prog="data-gateway-check.pyz compare-task", description=__doc__
    )
    parser.add_argument("--task-dir", required=True, type=Path)
    parser.add_argument("--metric-id", required=True)
    parser.add_argument("--reference", required=True, type=Path)
    parser.add_argument(
        "--display-reference",
        type=Path,
        help="Check the delivered HTML or Markdown against approved metric id, label, unit and decimals.",
    )
    parser.add_argument(
        "--require-trace",
        action="store_true",
        help="Require a complete version-bound MCP trace, including for legacy tasks.",
    )
    args = parser.parse_args(argv)
    matched = counts = trace_matched = checking_trace = False
    try:
        task, pointer = load_metric(args.task_dir, args.metric_id)
        reason, counts, value = compare_task(
            task,
            pointer,
            read_receipt(args.reference, exact_decimals=True),
        )
        if reason is None and (
            args.require_trace
            or task.contracts is not None
            or {
                "mcp_session_id",
                "mcp_trace_length",
                "publication_revision",
                "access_view_id",
            }
            & task.state.keys()
            or any("mcp_sequence" in task.evidence[k] for k in task.chain_ids)
        ):
            checking_trace = True
            if not check_trace(args.task_dir, task):
                raise ValueError
            trace_matched = True
            checking_trace = False
        matched = reason is None
        if matched and args.display_reference is not None:
            reason = verify_display(
                args.task_dir, task, args.metric_id, value, args.display_reference
            )
    except (
        OSError,
        KeyError,
        TypeError,
        ValueError,
        IndexError,
        AttributeError,
        ArithmeticError,
        RecursionError,
        EvidenceInvalidated,
    ):
        reason = "invalid_display_input" if matched else "invalid_task_evidence"
        if checking_trace:
            reason = "invalid_task_trace"
            counts = False
    print(
        json.dumps(
            dict(
                scope="offline_task_metric",
                stop_reason=reason,
                task_metric_matched=matched,
                publication_trace_matched=trace_matched,
                display_checked=args.display_reference is not None and matched,
                display_matched=args.display_reference is not None and reason is None,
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
