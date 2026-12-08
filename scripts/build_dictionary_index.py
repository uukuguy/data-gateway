"""Build the auditable standards portion of the gateway dictionary index."""

import argparse
from collections import Counter
from hashlib import file_digest, sha256
import json
from pathlib import Path
import re
import sqlite3
from tempfile import TemporaryDirectory

# Each tuple gives the entry kind and the columns for code, label and scope.
HEADERS = {
    ("编码", "名称", "备注"): ("example_value", 0, 1, None),
    ("名称", "标识", "说明"): ("attribute_set_kind", 1, 0, None),
    ("编码", "表名", "中文表名"): ("example_table", 1, 2, 0),
    ("数据类型（sql92）", "本文", "ORACLE", "达梦", "金仓", "南大"): ("sql_type", 1, 0, None),
    ("序号", "属性名", "英文属性名", "数据类型", "约束条件", "备注"): ("field", 2, 1, None),
    ("序号", "属性名", "英文属性名", "数据类型", "约束条件", "产生形式", "备注"): ("field", 2, 1, None),
    ("编码", "对象类型", "中文名称", "英文名称", "序列长度", "备注"): ("object_type", 0, 2, None),
    ("对象编码", "英文表名", "中文表名", "备注"): ("table", 1, 2, 0),
    ("英文表名", "中文属性名", "英文属性名", "数据类型", "约束", "修改时间", "备注"): ("example_field", 2, 1, 0),
    ("英文表名", "中文表名", "分类", "备注"): ("enum_table", 0, 1, None),
    ("CODE", "NAME", "NOTES"): ("enum_value", 0, 1, None),
    ("CODE", "NAME", "NOTES", "NAME_CHN", "DIMENSION"): ("enum_value", 0, 1, None),
}
TABLE_NAME = re.compile(r"表名\s*[:：]\s*([A-Z][A-Z0-9_]*)", re.I)


IDENTIFIER_KINDS = {"field", "table", "example_field", "example_table", "enum_table"}


def searchable_identifier(value):
    compact = "".join(value.split())
    return compact if re.fullmatch(r"[A-Z][A-Z0-9_]*", compact) else value


def semantic_rows(records):
    table_name = None
    source_sha256 = None
    for record in records:
        kind = record["kind"]
        if kind == "document":
            table_name = None
            source_sha256 = record.get("sha256")
        elif kind == "paragraph":
            match = TABLE_NAME.search(record["text"])
            if match:
                table_name = match[1]
        elif kind == "table_row":
            cells = record["cells"]
            if record["row"] == 1:
                header = tuple(cells)
                if header not in HEADERS:
                    raise ValueError(f"Unclassified header at {record['source']} table {record['table']}: {header}")
                entry_kind, code_column, label_column, scope_column = HEADERS[header]
                scope = table_name if entry_kind in {"field", "enum_value"} else None
                table_name = None
                continue
            if len(cells) != len(header):
                raise ValueError(f"Unexpected number of cells at {record['source']} table {record['table']} row {record['row']}")
            code = cells[code_column]
            entry_scope = cells[scope_column] if scope_column is not None else scope
            if entry_kind in IDENTIFIER_KINDS:
                code = searchable_identifier(code)
                if entry_scope:
                    entry_scope = searchable_identifier(entry_scope)
            yield {
                "source_sha256": source_sha256, "source": record["source"], "table": record["table"], "row": record["row"],
                "kind": entry_kind, "scope": entry_scope,
                "code": code, "label": cells[label_column],
                "attributes": dict(zip(header, cells)),
            }


REFERENCE = re.compile(r"(?<![A-Z0-9_])(SG_[A-Z0-9_]+)(?:\.([A-Z][A-Z0-9_]*))?")


def declared_relations(entry):
    if entry["kind"] == "table" and entry["scope"]:
        yield "object_type", entry["scope"], None
    if entry["kind"] not in {"field", "example_field"}:
        return
    notes = entry["attributes"].get("备注", "")
    for table, column in dict.fromkeys(REFERENCE.findall(notes)):
        if table.startswith("SG_DIC_"):
            yield "enum_reference", table, column or None
        elif column or "引用" + table in notes or "引用 " + table in notes:
            yield "field_reference", table, column or None


def import_dameng(database, snapshot):
    counts = Counter()
    with snapshot.open(encoding="utf-8") as stream:
        for record in map(json.loads, stream):
            if record["kind"] == "manifest":
                manifest = record
                if manifest.get("source") != "epri-dameng" or Counter(manifest.get("counts", {})) != counts:
                    raise ValueError("Dameng snapshot manifest does not match its rows")
                database.executemany("INSERT INTO physical_schemas VALUES (?)",
                                     ((schema,) for schema in manifest["schemas"]))
                if stream.read().strip():
                    raise ValueError("Dameng manifest must terminate the snapshot")
                return
            attrs = record["attributes"]
            counts[record["kind"]] += 1
            database.execute(
                "INSERT INTO physical VALUES (?, ?, ?, ?, ?)",
                (record["schema"], record["kind"], attrs.get("TABLE_NAME", attrs.get("VIEW_NAME", attrs.get("TABLE_NAME_ENG"))),
                 attrs.get("COLUMN_NAME"), json.dumps(attrs, ensure_ascii=False)),
            )
    raise ValueError("Dameng snapshot manifest is missing")


def import_national(database, snapshot):
    counts = Counter()
    kinds = {"types", "tables", "fields", "metrics"}
    with snapshot.open(encoding="utf-8") as stream:
        for record in map(json.loads, stream):
            kind = record["kind"]
            if kind == "manifest":
                if (record.get("source") != "epri-national-dispatch-bus"
                        or set(record.get("counts", {})) != kinds
                        or Counter(record["counts"]) != counts or stream.read().strip()):
                    raise ValueError("National snapshot manifest does not match its rows")
                database.execute("INSERT INTO national_manifest VALUES (?)",
                                 (json.dumps(record, ensure_ascii=False),))
                return
            if kind not in kinds:
                raise ValueError(f"Unexpected national directory kind: {kind}")
            counts[kind] += 1
            database.execute("INSERT INTO national_entries VALUES (?, ?, ?, ?, ?)", (
                kind, record["page"], record["position"],
                json.dumps(record["attributes"], ensure_ascii=False),
                json.dumps(record["source_codes"], ensure_ascii=False),
            ))
    raise ValueError("National snapshot manifest is missing")


def build(source, output, *, dameng=None, business_evidence=None, national=None):
    counts = Counter()
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as directory:
        temporary = Path(directory) / "index.sqlite"
        with sqlite3.connect(temporary) as database, source.open(encoding="utf-8") as stream:
            database.executescript("""
                CREATE TABLE snapshot (revision TEXT NOT NULL);
                CREATE TABLE national_manifest (payload TEXT NOT NULL);
                CREATE TABLE national_entries (
                    kind TEXT, page INTEGER, position INTEGER, attributes TEXT, source_codes TEXT,
                    PRIMARY KEY(kind, page, position)
                );
                CREATE TABLE business_evidence (case_id TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TABLE physical_schemas (schema TEXT PRIMARY KEY);
                CREATE TABLE physical (schema TEXT, kind TEXT, table_name TEXT, column_name TEXT, attributes TEXT);
                CREATE INDEX physical_scope ON physical(schema, table_name, column_name);
                CREATE TABLE entries (
                    source TEXT, table_number INTEGER, row_number INTEGER,
                    kind TEXT NOT NULL, scope TEXT, code TEXT NOT NULL,
                    label TEXT NOT NULL, attributes TEXT NOT NULL, source_sha256 TEXT,
                    PRIMARY KEY (source, table_number, row_number)
                );
                CREATE TABLE relations (
                    source TEXT NOT NULL, table_number INTEGER NOT NULL, row_number INTEGER NOT NULL,
                    kind TEXT NOT NULL, target TEXT NOT NULL, target_column TEXT,
                    FOREIGN KEY (source, table_number, row_number)
                        REFERENCES entries(source, table_number, row_number)
                );
                CREATE INDEX relations_source ON relations(source, table_number, row_number);
                CREATE INDEX relations_target ON relations(kind, target, target_column);
                CREATE INDEX entries_code ON entries(code);
                CREATE INDEX entries_scope ON entries(kind, scope, code);
                CREATE INDEX entries_label ON entries(label);
            """)
            with source.open("rb") as raw:
                revision = sha256(b"gateway-dictionary-index-v2\0" + file_digest(raw, "sha256").digest()).hexdigest()
            if dameng is not None:
                with dameng.open("rb") as raw:
                    dameng_revision = file_digest(raw, "sha256").digest()
                revision = sha256(bytes.fromhex(revision) + dameng_revision).hexdigest()
                import_dameng(database, dameng)
            if business_evidence is not None:
                raw = business_evidence.read_bytes()
                database.executemany("INSERT INTO business_evidence VALUES (?, ?)", (
                    (case, json.dumps(evidence, ensure_ascii=False))
                    for case, evidence in json.loads(raw).items()
                ))
                revision = sha256(bytes.fromhex(revision) + sha256(raw).digest()).hexdigest()
            if national is not None:
                with national.open("rb") as raw:
                    revision = sha256(bytes.fromhex(revision) + file_digest(raw, "sha256").digest()).hexdigest()
                import_national(database, national)
            database.execute("INSERT INTO snapshot VALUES (?)", (revision,))
            for entry in semantic_rows(map(json.loads, stream)):
                database.execute(
                    "INSERT INTO entries VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (entry["source"], entry["table"], entry["row"], entry["kind"], entry["scope"],
                     entry["code"], entry["label"], json.dumps(entry["attributes"], ensure_ascii=False),
                     entry["source_sha256"]),
                )
                for kind, target, column in declared_relations(entry):
                    database.execute(
                        "INSERT INTO relations VALUES (?, ?, ?, ?, ?, ?)",
                        (entry["source"], entry["table"], entry["row"], kind, target, column),
                    )
                counts[entry["kind"]] += 1
        temporary.replace(output)
    return counts


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--dameng", type=Path)
    parser.add_argument("--business-evidence", type=Path)
    parser.add_argument("--national", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output, dameng=args.dameng, business_evidence=args.business_evidence, national=args.national), ensure_ascii=False, indent=2))
