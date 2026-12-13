"""Offline consistency checks for the task client's version-bound MCP requests."""

import re
from uuid import UUID

from scripts.capstone_field_errors import parse_receipt

EXTENSION = "data-gateway/progressive-discovery"


def same_json(a, b):
    # Python equality alone treats true and 1 as identical.
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        return a.keys() == b.keys() and all(same_json(v, b[k]) for k, v in a.items())
    if isinstance(a, list):
        return len(a) == len(b) and all(same_json(x, y) for x, y in zip(a, b))
    return a == b


def check_trace(root, task):
    state = task.state
    contracts = task.contracts
    session = state["mcp_session_id"]
    length = state["mcp_trace_length"]
    view = state["access_view_id"]
    publication = state["publication_revision"]
    if (
        not isinstance(session, str)
        or str(UUID(session)) != session
        or type(length) is not int
        or not isinstance(contracts, dict)
        or set(contracts) != {t["name"] for t in task.tools}
        or not all(
            re.fullmatch("[0-9a-f]{64}", s)
            for s in [view, publication, *contracts.values()]
        )
    ):
        return False

    pending = {}
    last = -1
    for key in sorted(task.chain_ids, key=lambda k: int(k[1:])):
        entry = task.evidence[key]
        seq = entry["mcp_sequence"]
        if type(seq) is not int or seq <= last:
            return False
        pending[seq] = entry
        last = seq

    seen = listed = 0
    cursor = None
    with (root / "mcp-trace.jsonl").open("rb") as stream:
        for line in stream:
            event = parse_receipt(line, exact_decimals=True)
            if (
                event["session_id"] != session
                or type(event["sequence"]) is not int
                or event["sequence"] != seen
                or seen >= length
            ):
                return False
            seen += 1
            params = event["params"]
            if event["method"] == "tools/list":
                if seen > 1 and not cursor:
                    return False
                if event["ok"] is not True or params != (
                    {"cursor": cursor} if cursor else {}
                ):
                    return False
                page = event["result"]
                tools = page["tools"]
                if not isinstance(tools, list) or not same_json(
                    tools, task.tools[listed : listed + len(tools)]
                ):
                    return False
                listed += len(tools)
                cursor = page.get("nextCursor")
                continue
            if event["method"] != "tools/call" or cursor or listed != len(task.tools):
                return False
            name = params["name"]
            if params["meta"][EXTENSION] != dict(
                version="1",
                access_view_id=view,
                expected_publication_revision=publication,
                expected_tool_contract_revision=contracts[name],
            ):
                return False
            entry = pending.pop(event["sequence"], None)
            if entry is not None and not (
                event["ok"] is True
                and not event["result"].get("isError")
                and entry["tool"] == name
                and same_json(entry["arguments"], params["arguments"])
                and same_json(entry["result"], event["result"]["structuredContent"])
            ):
                return False
    return seen == length and not pending and not cursor and listed == len(task.tools)
