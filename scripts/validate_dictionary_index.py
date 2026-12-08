"""Reconcile a built dictionary index against the actual source artifacts."""

import argparse
from collections import Counter
from hashlib import file_digest
import json
from pathlib import Path
import sqlite3


def verify(index, standards, national, dameng, evidence):
    documents = {}
    expected_counts = Counter()
    with standards.open(encoding="utf-8") as stream:
        for record in map(json.loads, stream):
            if record["kind"] == "document":
                documents[record["source"]] = record["sha256"]
            elif record["kind"] == "table_row" and record["row"] != 1:
                expected_counts[record["source"]] += 1
    if set(documents) != set(expected_counts):
        raise ValueError("Standard document manifest and indexed row sources differ")

    def compare_snapshot(database, path, sql):
        expected = Counter()
        manifest = None
        with path.open(encoding="utf-8") as stream:
            for row in map(json.loads, stream):
                if row["kind"] == "manifest":
                    manifest = row
                else:
                    expected[row["kind"]] += 1
        actual = Counter(dict(database.execute(sql)))
        if manifest is None or expected != Counter(manifest["counts"]) or expected != actual:
            raise ValueError(f"Snapshot counts disagree for {path.name}")
        return dict(actual), manifest

    with sqlite3.connect(index.resolve().as_uri()+"?mode=ro", uri=True) as database:
        database.execute("BEGIN")
        if database.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise ValueError("Dictionary database integrity check failed")
        if database.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise ValueError("Dictionary database contains orphaned references")
        actual = {
            (source, sha): count for source, sha, count in database.execute(
                "SELECT source,source_sha256,count(*) FROM entries GROUP BY source,source_sha256")
        }
        if actual != {(name, documents[name]): count for name, count in expected_counts.items()}:
            raise ValueError("Standard row counts or original document hashes disagree")
        national_counts, manifest = compare_snapshot(database, national,
            "SELECT kind,count(*) FROM national_entries GROUP BY kind")
        physical_counts, _ = compare_snapshot(database, dameng,
            "SELECT kind,count(*) FROM physical GROUP BY kind")
        actual_manifest, = database.execute("SELECT payload FROM national_manifest").fetchone()
        if json.loads(actual_manifest) != manifest:
            raise ValueError("National instance identity or manifest disagrees")
        cases = json.loads(evidence.read_text(encoding="utf-8"))
        actual_cases = {key: json.loads(payload) for key, payload in database.execute(
            "SELECT case_id,payload FROM business_evidence")}
        expected_cases = {f"S{i:02}" for i in range(1, 11)} | {f"Q{i:02}" for i in range(1, 45)}
        if actual_cases != cases or cases.keys() != expected_cases:
            raise ValueError("Business acceptance case evidence is incomplete")
        revision, = database.execute("SELECT revision FROM snapshot").fetchone()
        relations = dict(database.execute("SELECT kind,count(*) FROM relations GROUP BY kind"))
    with index.open("rb") as stream:
        index_sha256 = file_digest(stream, "sha256").hexdigest()
    return {"revision": revision, "index_sha256": index_sha256,
            "documents": len(documents), "standard_rows": sum(expected_counts.values()),
            "relation_counts": relations, "national_instance": manifest["instance"],
            "national_rows": national_counts, "dameng_rows": physical_counts,
            "business_cases": len(cases)}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for argument in ("index", "standards", "national", "dameng", "evidence"):
        parser.add_argument(argument, type=Path)
    args = parser.parse_args()
    print(json.dumps(verify(args.index, args.standards, args.national, args.dameng, args.evidence),
                     ensure_ascii=False, indent=2))
