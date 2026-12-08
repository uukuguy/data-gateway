"""Reconcile documented business route references with the captured national directory."""

import argparse
from collections import Counter, defaultdict
from contextlib import closing
import json
from pathlib import Path
import sqlite3

from audit_dictionary_metric_coverage import audit as audit_metrics
from build_dictionary_business_evidence import CASE_ROW, EXPECTED_CASES, read_cases


def read_requirements(checklist):
    requirements = {}
    in_requirements = False
    for number, line in enumerate(checklist.read_text(encoding="utf-8").splitlines(), 1):
        if line.startswith("#"):
            in_requirements = False
        if line == "| 用例 | 待拆解核对的输入 |":
            in_requirements = True
        match = CASE_ROW.match(line) if in_requirements else None
        if match:
            case = match[1]
            if case in requirements:
                raise ValueError(f"Duplicate input requirement: {case}")
            requirements[case] = {"text": line[match.end():].removesuffix("|").strip(),
                                  "source_line": number}
    if requirements.keys() != EXPECTED_CASES:
        raise ValueError("The checklist input requirements do not cover exactly S01–S10 and Q01–Q44")
    return requirements


def audit(index, checklist):
    requirements = read_requirements(checklist)
    with closing(sqlite3.connect(index.resolve().as_uri() + "?mode=ro", uri=True)) as database:
        database.execute("BEGIN")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        tables = {
            json.loads(attributes)["TABLE_NAME_ENG"]
            for (attributes,) in database.execute("SELECT attributes FROM national_entries WHERE kind='tables'")
        }
        metrics = {
            str(json.loads(codes).get("MEAS_ID") or json.loads(attributes)["MEAS_ID"])
            for attributes, codes in database.execute(
                "SELECT attributes, source_codes FROM national_entries WHERE kind='metrics'"
            )
        }
    if not tables or not metrics:
        raise ValueError("The index must contain the national table and metric snapshots")

    preflight_by_code = defaultdict(Counter)
    for row in audit_metrics(index, "national"):
        if row["revision"] != revision:
            raise ValueError("The dictionary index changed during business route audit")
        code = str(row["source_codes"].get("MEAS_ID") or row["declaration"]["MEAS_ID"])
        preflight_by_code[code][row["gap"]] += 1

    cases = []
    for case, evidence in sorted(read_cases(checklist).items()):
        table_mentions = set(evidence["table_mentions"])
        prefixes = {name for name in table_mentions if name.endswith("_")}
        catalog_search = table_mentions & {"SG_META_TABLE"}
        exact_tables = table_mentions - prefixes - catalog_search
        metric_mentions = set(evidence["metric_mentions"])
        cases.append({
            "case": case,
            "required_input": requirements[case],
            "tables_in_snapshot": sorted(exact_tables & tables),
            "tables_unmatched": sorted(exact_tables - tables),
            "table_prefix_counts": {
                prefix: sum(table.startswith(prefix) for table in tables)
                for prefix in sorted(prefixes)
            },
            "catalog_search_references": sorted(catalog_search),
            "metric_codes_in_snapshot": sorted(metric_mentions & metrics),
            "metric_codes_unmatched": sorted(metric_mentions - metrics),
            "metric_declaration_status_counts": {
                code: dict(preflight_by_code[code]) for code in sorted(metric_mentions & metrics)
            },
            "route_evidence": evidence["route_evidence"],
            "observed_evidence": evidence["observed_evidence"],
            "reported_status": evidence["reported_status"],
            "source": evidence["source"],
            "source_line": evidence["source_line"],
            "source_sha256": evidence["source_sha256"],
        })
    return {
        "dictionary_revision": revision,
        "evidence_scope": "historical_references_and_snapshot_membership",
        "cases_with_catalog_reference": sum(
            bool(row["tables_in_snapshot"] or row["metric_codes_in_snapshot"]) for row in cases
        ),
        "cases": cases,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("index", type=Path)
    parser.add_argument("checklist", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = audit(args.index, args.checklist)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(Counter(
        "catalog_reference_found" if case["tables_in_snapshot"] or case["metric_codes_in_snapshot"]
        else "catalog_reference_missing" for case in report["cases"]
    )))
