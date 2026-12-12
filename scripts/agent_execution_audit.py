"""Match a sequential client run to gateway roots without exporting identifiers."""

import json
from uuid import uuid4


class ExecutionAudit:
    def __init__(self, context):
        self.context = {
            key: context[key]
            for key in ("task_id", "run_id", "trace_id", "parent_span_id")
        }
        if not all(self.context.values()):
            raise ValueError("missing execution context")
        self.receipts = []
        self.requests = set()

    async def call(self, client, tool, args, catalog):
        # Preserve list order, ignore map order. Keep business arguments in memory only.
        key = (tool, json.dumps(args, sort_keys=True, allow_nan=False))
        if key in self.requests:
            raise ValueError("repeated tool arguments")
        self.requests.add(key)
        context = dict(self.context, client_call_id=uuid4().hex)
        reply = await client.call(
            "data_gateway_" + tool, args, catalog, diagnostics=context
        )
        packet = reply["structuredContent"]
        evidence = packet["provenance"]
        expected = dict(context, chain_scope="task_correlated", tool=tool)
        for field, value in expected.items():
            if field != "parent_span_id" and evidence.get(field) != value:
                raise ValueError("response context mismatch: " + field)
        if evidence.get("stage") != "tool.execute":
            raise ValueError("expected tool execution evidence")
        expected["span_id"] = evidence.get("parent_span_id")
        expected["execution_id"] = evidence.get("span_id")
        expected["request_id"] = evidence.get("request_id")
        for field in ("request_id", "span_id", "execution_id"):
            if not expected[field] or any(
                r[field] == expected[field] for r in self.receipts
            ):
                raise ValueError("missing or reused " + field)
        gaps = packet.get("gaps") or []
        self.receipts.append(
            dict(
                expected,
                status=packet["status"],
                error_code=gaps[0]["reason"] if gaps else None,
            )
        )
        return reply

    def verify(self, rows):
        rows = [row for row in rows if row.get("run_id") == self.context["run_id"]]
        reads = {}
        calls = {r["request_id"]: r for r in self.receipts}
        counts = dict.fromkeys(calls, 0)
        active = None
        for row in rows:
            if row.get("stage") == "tool.execute":
                active = row["request_id"] if row["event"] == "started" else None
            if row.get("stage") not in ("database.read", "source.read"):
                continue
            request = row["request_id"]
            span = row["span_id"]
            if request != active or request not in counts or not span:
                raise ValueError("unattributed read")
            for field in ("task_id", "trace_id", "tool", "client_call_id"):
                if row.get(field) != calls[request][field]:
                    raise ValueError("read context mismatch")
            identity = (request, row["stage"], row["parent_span_id"])
            if row["event"] == "started" and span not in reads:
                reads[span] = identity
            elif row["event"] == "finished" and reads.get(span) == identity:
                counts[request] += 1
                reads[span] = None
            else:
                raise ValueError("unexpected read event")
        if any(reads.values()):
            raise ValueError("unfinished read")
        events = [row for row in rows if row.get("stage") in (None, "tool.execute")]
        if not self.receipts or len(events) != 4 * len(self.receipts):
            raise ValueError("incomplete or unexpected gateway calls")
        for index, receipt in enumerate(self.receipts):
            root = receipt.copy()
            execution = root.pop("execution_id")
            status = root.pop("status")
            reason = root.pop("error_code")
            child = dict(
                root,
                stage="tool.execute",
                parent_span_id=root["span_id"],
                span_id=execution,
            )
            expected = [
                dict(root, event="started", stage=None),
                dict(child, event="started"),
                dict(child, event="finished"),
                dict(
                    root, event="finished", stage=None, status=status, error_code=reason
                ),
            ]
            for row, target in zip(events[4 * index : 4 * index + 4], expected):
                for field, value in target.items():
                    if row.get(field) != value:
                        raise ValueError("gateway mismatch: " + field)
        return dict(
            matched_calls=len(self.receipts),
            root_events=len(events) // 2,
            execution_events=len(events) // 2,
            read_spans_by_call=list(counts.values()),
            repeated_tool_arguments=0,
            unexpected_calls=0,
        )

    def verify_file(self, path):
        return self.verify(run_events(path, self.context["run_id"]))


def run_events(path, run_id):
    """Read only this run from the current log and its immediate predecessor."""
    for file in (path.with_suffix(path.suffix + ".1"), path):
        if file.exists():
            with file.open() as stream:
                for line in stream:
                    if run_id in line:
                        row = json.loads(line)
                        if row.get("run_id") == run_id:
                            yield row
