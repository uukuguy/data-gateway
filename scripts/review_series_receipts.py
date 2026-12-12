"""Review first responses with a typed output schema, without a gateway or an answer key."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx

from data_gateway.atomic_files import atomic_write_json
from data_gateway.progressive_discovery import fingerprint
from scripts.benchmark_dictionary_agent import repair_cardinality
from scripts.benchmark_series_agent import MODEL, review_answer


async def review_directory(root, output, cases=None, *, dictionary=False):
    stage = "format_repair" if dictionary else "review"
    inputs = sorted(
        root.glob("[QS][0-9][0-9].json" if dictionary else "*/receipt.json")
    )
    if not inputs:
        raise ValueError("No matching receipts found")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434", trust_env=False, timeout=300
    ) as client:
        for path in inputs:
            key = path.stem if dictionary else path.parent.name
            if cases and key not in cases:
                continue
            source = json.loads(path.read_text())
            if source["model"] != MODEL or source["case"] != key:
                raise ValueError("Unexpected model or case")
            previous = source.get(stage) or {}
            record = dict(
                prompt=source["prompt"],
                calls=source["calls"],
                answer=previous.get("original", source["answer"]),
                seconds=0,
            )
            if dictionary:
                await repair_cardinality(client, record)
            else:
                await review_answer(client, record)
            receipt = {k: v for k, v in source.items() if k not in {"score", stage}}
            receipt.update(record)
            receipt["reused_receipt_sha256"] = fingerprint(source)
            receipt["seconds"] = round(
                source["seconds"] - previous.get("seconds", 0) + record["seconds"], 3
            )
            target = output / path.relative_to(root)
            target.parent.mkdir(exist_ok=True)
            atomic_write_json(target, receipt)
            print(key, record.get(stage, {}).get("accepted"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+")
    parser.add_argument(
        "--dictionary",
        action="store_true",
        help="Only resolve multiple source markers in historical first answers",
    )
    args = parser.parse_args()
    asyncio.run(
        review_directory(args.root, args.output, args.cases, dictionary=args.dictionary)
    )
