"""Bind structured query calls to plans already returned to the task model."""

import hashlib
import json
import re

from .capability_summary import OPERATION_ROLE

PREFLIGHT = "query-preflight/1"
EXECUTION = "query-execution/1"
REFERENCE = "expected_query_ref"


def request_digest(args):
    request = args.get("request")
    if not isinstance(request, dict):
        raise ValueError("A structured request is required")
    # The native QueryRequest serializer omits an explicit null projection.
    if request.get("columns") is None:
        request = {k: v for k, v in request.items() if k != "columns"}
    raw = json.dumps(request, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(raw.encode()).hexdigest()


def verify_result_extent(request, data):
    """Validate the native limit+1 protocol. A full page alone does not imply truncation."""
    rows = data.get("rows")
    count = data.get("returned_rows")
    limit = data.get("limit")
    truncated = data.get("truncated")
    if (
        type(limit) is not int
        or not 1 <= limit <= 1000
        or limit != request.get("limit", 100)
        or type(count) is not int
        or not isinstance(rows, list)
        or not all(isinstance(row, dict) for row in rows)
        or not 0 <= count == len(rows) <= limit
        or type(truncated) is not bool
        or data.get("whole_result_returned") is not (not truncated)
        or (truncated and count != limit)
    ):
        raise ValueError("Inconsistent structured query result extent")


class TaskQueries:
    def __init__(self, tools, readers):
        self.preflights = {}
        self.executions = {}
        self.plans = {}
        self.providers = readers
        self.evidence = {}
        for tool in tools:
            name = tool["name"]
            if name not in readers:
                continue
            role = tool["meta"].get(OPERATION_ROLE)
            fields = tool["inputSchema"]["properties"]
            if role == PREFLIGHT and "request" in fields:
                self.preflights[name] = readers[name]
            elif role == EXECUTION or REFERENCE in fields:
                self.executions[name] = None
                if role == EXECUTION and {"request", REFERENCE} <= fields.keys():
                    self.executions[name] = readers[name]
        for name, provider in self.executions.items():
            matches = [
                key for key, value in self.preflights.items() if value == provider
            ]
            self.executions[name] = matches[0] if len(matches) == 1 else None

    def forget(self, provider):
        self.plans.pop(provider, None)

    def link_evidence(self, identifier, item):
        """Only link accepted calls, using the provider and the exact plan and request."""
        name = item["tool"]
        if name not in self.preflights and name not in self.executions:
            return
        if item["result"].get("status") != "ok":
            if name in self.preflights:
                self.plans.get(self.preflights[name], {}).pop(
                    request_digest(item["arguments"]), None
                )
            return
        data = item["result"]["data"]
        key = (self.providers[name], data["request_sha256"], data["query_ref"])
        if name in self.preflights:
            if data["execution_allowed"]:
                self.evidence[key] = identifier
        else:
            item["preflight_evidence_id"] = self.evidence.pop(key)

    def prepare(self, name, args, turn):
        if name in self.preflights:
            self.plans.get(self.preflights[name], {}).pop(request_digest(args), None)
        if name not in self.executions:
            return args
        entry = self.executions[name]
        if not entry:
            raise ValueError(
                "No unique compatible preflight is published for this service"
            )
        provider = self.providers[name]
        digest = request_digest(args)
        plan = self.plans.get(provider, {}).get(digest)
        if not plan or plan["turn"] >= turn:
            raise ValueError(
                f"Call {entry} with the same request and review its plan before execution"
            )
        if args.get(REFERENCE, plan["ref"]) != plan["ref"]:
            raise ValueError(
                f"Query reference conflicts with {entry}. Review the current plan"
            )
        # A plan is consumed before dispatch, including on transport failure.
        del self.plans[provider][digest]
        return {**args, REFERENCE: plan["ref"]}

    def verify(self, name, args, result, turn):
        if name not in self.preflights and name not in self.executions:
            return
        if result.get("status") == "error" and not result.get("data"):
            return
        if result.get("status") != "ok":
            raise ValueError("Unexpected structured query status")
        data = result.get("data")
        digest = request_digest(args)
        if (
            not isinstance(data, dict)
            or data.get("request_sha256") != digest
            or result.get("error") is not None
        ):
            raise ValueError("Query response does not match the requested operation")
        ref = data.get("query_ref")
        if not isinstance(ref, str) or not re.fullmatch("[0-9a-f]{64}", ref):
            raise ValueError("Invalid query reference")
        if name in self.preflights:
            plan = data.get("execution_plan")
            if (
                data.get("query_executed") is not False
                or not isinstance(plan, dict)
                or plan.get("data_query_executed") is not False
                or type(data.get("execution_allowed")) is not bool
            ):
                raise ValueError("Invalid query preflight")
            if data["execution_allowed"]:
                self.plans.setdefault(self.preflights[name], {})[digest] = dict(
                    turn=turn, ref=ref
                )
            return
        if (
            ref != args.get(REFERENCE)
            or data.get("query_executed") is not True
            or data.get("execution_allowed") is not True
            or (
                result["provenance"].get("driver") == "dameng"
                and data.get("schema_rechecked") is not True
            )
        ):
            raise ValueError("Execution result does not match the reviewed plan")
        verify_result_extent(args["request"], data)
