"""Extract the 54 historical national-bus acceptance cases with source coordinates."""

import argparse
from hashlib import sha256
import json
from pathlib import Path
import re

EXPECTED_CASES = {f"S{i:02}" for i in range(1, 11)} | {f"Q{i:02}" for i in range(1, 45)}
CASE_ROW = re.compile(r"^\| ([SQ]\d{2}) \|")
METRIC = re.compile(r"(?<!\d)\d{8}(?!\d)")
TABLE = re.compile(r"\bSG_[A-Z][A-Z0-9_]+\b")


def read_cases(path):
    source = path.read_bytes()
    revision = sha256(source).hexdigest()
    cases = {}
    accepted_section = False
    for line_number, line in enumerate(source.decode("utf-8").splitlines(), 1):
        if line.startswith("### "):
            accepted_section = line.startswith(("### 2. S01–S10 ", "### 3. Q01–Q44 "))
        match = CASE_ROW.match(line) if accepted_section else None
        if not match:
            continue
        case, route, observed, status = (cell.strip().replace(r"\|", "|")
                                        for cell in re.split(r"(?<!\\)\|", line)[1:-1])
        if case in cases:
            raise ValueError(f"Duplicate acceptance case: {case}")
        cases[case] = {
            "case": case, "route_evidence": route, "observed_evidence": observed,
            "reported_status": status,
            "metric_mentions": sorted(set(METRIC.findall(route))),
            "table_mentions": sorted(set(TABLE.findall(route))),
            "source": path.name, "source_line": line_number, "source_sha256": revision,
            "evidence_scope": "historical_acceptance",
        }
    if cases.keys() != EXPECTED_CASES:
        raise ValueError(f"Unexpected case set: missing={sorted(EXPECTED_CASES - cases.keys())}")
    return cases


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    cases = read_cases(args.source)
    args.output.write_text(json.dumps(cases, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(cases)} historical acceptance cases")
