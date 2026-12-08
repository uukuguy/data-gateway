"""Extract an auditable JSONL baseline from the standards' Word packages."""

import argparse
from collections import Counter
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
from tempfile import NamedTemporaryFile
import xml.etree.ElementTree as ET
from zipfile import ZipFile

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
BREAKS = {W + "br": "\n", W + "cr": "\n", W + "tab": "\t"}


def paragraph_text(paragraph):
    return "".join(
        (node.text or "") if node.tag == W + "t" else BREAKS.get(node.tag, "")
        for node in paragraph.iter()
    )


def extract(source):
    raw = source.read_bytes()
    with ZipFile(BytesIO(raw)) as archive:
        body = ET.fromstring(archive.read("word/document.xml")).find(W + "body")
        embedded = sorted(name for name in archive.namelist() if name.startswith("word/embeddings/"))
    if body is None:
        raise ValueError(f"Missing Word document body in {source.name}")

    identity = {"source": source.name, "sha256": sha256(raw).hexdigest()}
    yield {"kind": "document", **identity, "embedded": embedded}
    table_number = 0
    extracted_rows = 0
    for block, element in enumerate(body, 1):
        origin = {"source": source.name, "block": block}
        if element.tag == W + "p":
            style = element.find(f"{W}pPr/{W}pStyle")
            yield {
                "kind": "paragraph", **origin, "text": paragraph_text(element),
                "style": style.get(W + "val") if style is not None else None,
            }
        elif element.tag == W + "tbl":
            table_number += 1
            for row_number, row in enumerate(element.findall(W + "tr"), 1):
                cells = [
                    "\n".join(map(paragraph_text, cell.findall(W + "p")))
                    for cell in row.findall(W + "tc")
                ]
                extracted_rows += 1
                yield {
                    "kind": "table_row", **origin, "table": table_number,
                    "row": row_number, "cells": cells,
                }

    if extracted_rows != sum(1 for _ in body.iter(W + "tr")):
        raise ValueError(f"Unextracted Word table rows in {source.name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_dir", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = sorted(p for p in args.source_dir.iterdir() if p.suffix.lower() in {".doc", ".docx"})
    if not sources:
        parser.error("source directory contains no Word packages")
    counts = {}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=args.output.parent, delete=False) as stream:
        temporary = Path(stream.name)
        try:
            for source in sources:
                source_counts = Counter()
                for record in extract(source):
                    source_counts[record["kind"]] += 1
                    stream.write(json.dumps(record, ensure_ascii=False) + "\n")
                counts[source.name] = dict(source_counts)
            stream.close()
            temporary.replace(args.output)
        finally:
            temporary.unlink(missing_ok=True)
    print(json.dumps(counts, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
