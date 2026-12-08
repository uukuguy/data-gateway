"""Compare readable Markdown table cells and prose with each Word original."""

import argparse
from hashlib import sha256
from itertools import zip_longest
import json
from pathlib import Path
import re

from .build_dictionary_ooxml import extract


def compact(text):
    return re.sub(r"\s+", "", text)


def validate_content(source_name, records, markdown):
    lines = markdown.split("\n")
    table_lines = (line for line in lines if line.startswith("|"))
    table_rows = (record for record in records if record["kind"] == "table_row")
    row_count = 0
    for rendered, source in zip_longest(table_lines, table_rows):
        if source is None:
            raise ValueError(f"{source_name}: extra Markdown row after {row_count} Word rows")
        location = f"{source_name}: table {source['table']} row {source['row']}"
        if rendered is None:
            raise ValueError(f"{location}: missing in Markdown")
        parts = re.split(r"(?<!\\)\|", rendered)
        actual = [compact(part.replace(r"\|", "|")) for part in parts[1:-1]]
        expected = [compact(cell.replace("\n", " / ")) for cell in source["cells"]]
        if parts[0] or parts[-1].strip() or actual != expected:
            raise ValueError(f"{location}: Markdown cells differ from Word")
        row_count += 1

    prose = compact("\n".join(line for line in lines if not line.startswith("|")))
    offset = paragraph_count = 0
    for record in records:
        if record["kind"] != "paragraph":
            continue
        paragraph = compact(record["text"])
        if not paragraph:
            continue
        found = prose.find(paragraph, offset)
        if found < 0:
            raise ValueError(f"{source_name}: missing or out-of-order paragraph at block {record['block']}")
        offset = found + len(paragraph)
        paragraph_count += 1
    return row_count, paragraph_count


def verify_documents(source_dir, markdown_dir):
    originals = sorted(path for path in source_dir.iterdir()
                       if path.is_file() and path.suffix.lower() in {".doc", ".docx"})
    if not originals or len({path.stem for path in originals}) != len(originals):
        raise ValueError("Expected Word originals with distinct names")
    reports = []
    for original in originals:
        rendered = markdown_dir / f"{original.stem}.md"
        raw = rendered.read_bytes()
        records = extract(original)
        manifest = next(records)
        rows, paragraphs = validate_content(original.name, list(records), raw.decode("utf-8"))
        reports.append({
            "document": original.name,
            "source_sha256": manifest["sha256"],
            "markdown_sha256": sha256(raw).hexdigest(),
            "table_rows_matched": rows,
            "nonblank_paragraphs_in_order": paragraphs,
        })
    return reports


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("markdown_dir", type=Path)
    args = parser.parse_args()
    print(json.dumps(verify_documents(args.source_dir, args.markdown_dir), ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
