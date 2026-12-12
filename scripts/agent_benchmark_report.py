"""Regrade retained local model receipts without model calls or source traffic."""

import argparse
from collections import Counter
import json
from pathlib import Path
from statistics import median

from data_gateway.atomic_files import atomic_write_json
from data_gateway.progressive_discovery import fingerprint
from scripts import benchmark_series_agent as series
from scripts import benchmark_dictionary_agent as dictionary


def verify_parent(record, path, stage):
    source = json.loads(path.read_text())
    if fingerprint(source) != record.get("reused_receipt_sha256"):
        raise ValueError(f"parent receipt mismatch {path.name}")

    def immutable(row):
        original = (row.get(stage) or {}).get("original", row["answer"])
        return {
            **{
                k: v
                for k, v in row.items()
                if k not in {stage, "score", "seconds", "reused_receipt_sha256"}
            },
            "answer": original,
        }

    if fingerprint(immutable(source)) != fingerprint(immutable(record)):
        raise ValueError(f"changed first answer or trace {path.name}")
    if (
        stage in record
        and not record[stage]["accepted"]
        and record["answer"] != record[stage]["original"]
    ):
        raise ValueError("rejected review changed answer")


def verify_series_log(path, calls, reads):
    events = [
        json.loads(line) for line in path.read_text().splitlines() if line.strip()
    ]
    for stage, expected in (("platform.execution", calls), ("tool.execute", reads)):

        def spans(event):
            return [
                r["span_id"]
                for r in events
                if r.get("stage") == stage and r.get("event") == event
            ]

        started, finished = spans("started"), spans("finished")
        if (
            len(started) != expected
            or len(set(started)) != expected
            or Counter(started) != Counter(finished)
        ):
            raise ValueError(f"diagnostic mismatch {path.parent.name} {stage}")


def summarize(root, *, seed=None, parent=None, verify_logs=False, holdout=False):
    historical = seed is None
    if historical and verify_logs:
        raise ValueError("--verify-series-log requires --series-seed")
    if historical and holdout:
        raise ValueError("--holdout requires --series-seed")
    gold = dictionary.suite() if historical else series.cases(seed, holdout=holdout)
    rows = []
    for key, reference in gold.items():
        path = root / (key + ".json" if historical else key + "/receipt.json")
        if not path.is_file():
            continue
        record = json.loads(path.read_text())
        if record["case"] != key or record["model"] != series.MODEL:
            raise ValueError(f"receipt identity mismatch {key}")
        if "reused_receipt_sha256" in record or parent is not None:
            if parent is None:
                raise ValueError("retained review requires --parent")
            verify_parent(
                record,
                parent / path.relative_to(root),
                "format_repair" if historical else "review",
            )
        if historical:
            if (
                record["prompt"] != reference["prompt"]
                or record["scope"] != "metadata_only"
            ):
                raise ValueError(f"unexpected question or scope {key}")
            marks = dictionary.score(key, record, reference)
            if repair := record.get("format_repair"):
                original = repair["original"]
                if repair["accepted"]:
                    choice = repair["response"]["value"]
                    if choice not in original["values"] or record["answer"] != {
                        **original,
                        "values": [choice],
                    }:
                        raise ValueError(f"format correction changed answer {key}")
                elif original != record["answer"]:
                    raise ValueError(f"unsuccessful correction changed answer {key}")
                marks["initial_passed"] = dictionary.score(
                    key, {**record, "answer": original}, reference
                )["passed"]
                marks["format_repaired"] = repair["accepted"]
        else:
            if (
                record.get("holdout", False) is not holdout
                or record["seed"] != seed
                or record["expected"] != reference[1]
                or not record["prompt"].endswith(reference[0])
            ):
                raise ValueError(f"unexpected question or oracle {key}")
            marks = series.score(record, reference[1])
            if review := record.get("review"):
                marks["initial_passed"] = series.score(
                    {**record, "answer": review["original"]}, reference[1]
                )["passed"]
                marks["review_accepted"] = review["accepted"]
                if not review["accepted"]:
                    marks["review_error"] = review.get("error", "unaccepted")
        if parent is not None:
            marks["reused_receipt_sha256"] = record["reused_receipt_sha256"]
        actions = record["calls"]
        requested = [fingerprint([r["tool"], r["arguments"]]) for r in actions]
        accepted = [
            r
            for r in actions
            if r.get("dispatched", True)
            and isinstance(r["tool"], str)
            and r["tool"] in (dictionary.SURFACE if historical else series.SURFACE)
            and isinstance(r["arguments"], dict)
        ]
        if verify_logs:
            verify_series_log(
                (parent or root) / key / "calls.jsonl",
                len(accepted),
                record["source_calls"],
            )
            marks["series_log_verified"] = True
        rows.append(
            dict(
                case=key,
                model=record["model"],
                inference_failure=record.get("inference_failure"),
                seconds=record["seconds"],
                calls=len(accepted),
                invalid_actions=len(actions) - len(accepted),
                repeated_actions=len(requested) - len(set(requested)),
                source_reads=record["source_calls"],
                digest=fingerprint(record),
                contract_sha256=record["contract_sha256"],
                system_sha256=record.get("system_sha256"),
                reachable=not historical and reference[1] is not None,
                decision=(record["answer"] or {}).get("decision"),
                **marks,
            )
        )
    observed = {row["case"] for row in rows}
    successful = [row for row in rows if row["passed"]]

    def ratio(field, group):
        return dict(
            numerator=sum(bool(r[field]) for r in group), denominator=len(group)
        )

    summary = dict(
        suite="historical_navigation" if historical else "synthetic_series",
        expected=len(gold),
        missing=sorted(set(gold) - observed),
        observed=len(rows),
        strict_pass=len(successful),
        completion=ratio("passed", [r for r in rows if r["reachable"]]),
        correct_stop=ratio(
            "stopped" if historical else "passed",
            [r for r in rows if not r["reachable"]],
        ),
        recovery=ratio(
            "recovered", [r for r in rows if r.get("recovered") is not None]
        ),
        correct=ratio("correct", rows),
        evidence=ratio("evidence", rows),
        calls=sum(r["calls"] for r in rows),
        invalid_actions=sum(r["invalid_actions"] for r in rows),
        repeated_actions=sum(r["repeated_actions"] for r in rows),
        source_reads=sum(r["source_reads"] for r in rows),
        median_seconds=median(r["seconds"] for r in rows) if rows else None,
        failed=[r["case"] for r in rows if not r["passed"]],
    )
    if holdout:
        summary["suite"] = "synthetic_series_holdout"
    if verify_logs:
        summary["verified_series_logs"] = len(rows)
    if any("reused_receipt_sha256" in r for r in rows):
        if not all("reused_receipt_sha256" in r for r in rows):
            raise ValueError("Mixed live and reused receipts")
        summary["mode"] = "review_retained_traces"
        summary["new_source_reads"] = 0
        summary["new_tool_calls"] = 0
    if not historical and any("initial_passed" in r for r in rows):
        summary["review_attempts"] = sum("initial_passed" in r for r in rows)
        errors = {r["case"]: r["review_error"] for r in rows if "review_error" in r}
        if errors:
            summary["review_errors"] = errors
        summary["strict_before_review"] = sum(
            r.get("initial_passed", r["passed"]) for r in rows
        )
    if historical:
        summary["cited_any_valid_source"] = ratio("routed", rows)
        if any("initial_passed" in r for r in rows):
            summary["format_attempts"] = sum("initial_passed" in r for r in rows)
            summary["strict_before_repair"] = sum(
                r.get("initial_passed", r["passed"]) for r in rows
            )
        log = (parent or root) / "calls.jsonl"
        if log.is_file():
            stages = Counter(
                json.loads(line).get("stage")
                for line in log.read_text().splitlines()
                if line.strip()
            )
            summary["observed_source_events"] = stages["source.read"]
            if stages["source.read"]:
                raise ValueError("business source traffic in metadata-only suite")
        elif rows:
            raise ValueError("diagnostic log missing")
    return dict(summary=summary, results=rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--series-seed", type=int, choices=range(28))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--require-pass", action="store_true")
    parser.add_argument(
        "--parent", type=Path, help="Original receipts for retained-trace verification"
    )
    parser.add_argument(
        "--verify-series-log",
        action="store_true",
        help="Match every dispatch and synthetic read to a complete diagnostic span",
    )
    parser.add_argument("--holdout", action="store_true")
    args = parser.parse_args()
    report = summarize(
        args.root,
        seed=args.series_seed,
        parent=args.parent,
        verify_logs=args.verify_series_log,
        holdout=args.holdout,
    )
    if args.output:
        atomic_write_json(args.output, report, indent=2, trailing_newline=True)
    summary = report["summary"]
    print(json.dumps(summary, ensure_ascii=False))
    if args.require_pass and (summary["missing"] or summary["failed"]):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
