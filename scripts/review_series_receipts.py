"""Review first responses with a typed output schema, without a gateway or an answer key."""

import argparse
import asyncio
import json
from pathlib import Path

import httpx

from data_gateway.atomic_files import atomic_write_json
from data_gateway.progressive_discovery import fingerprint
from scripts.benchmark_series_agent import MODEL, review_answer


async def review_directory(root, output, cases=None):
    inputs = sorted(root.glob("*/receipt.json"))
    if not inputs:
        raise ValueError("No series receipts found")
    output.mkdir(mode=0o700, parents=True, exist_ok=False)
    async with httpx.AsyncClient(
        base_url="http://127.0.0.1:11434", trust_env=False, timeout=120
    ) as client:
        for path in inputs:
            key = path.parent.name
            if cases and key not in cases:
                continue
            source = json.loads(path.read_text())
            if source["model"] != MODEL or source["case"] != key:
                raise ValueError("Unexpected model or case")
            previous = source.get("review") or {}
            record = dict(
                prompt=source["prompt"],
                calls=source["calls"],
                answer=previous.get("original", source["answer"]),
                seconds=0,
            )
            await review_answer(client, record)
            receipt = {k: v for k, v in source.items() if k not in {"score", "review"}}
            receipt.update(record)
            receipt["reused_receipt_sha256"] = fingerprint(source)
            receipt["seconds"] = round(
                source["seconds"] - previous.get("seconds", 0) + record["seconds"], 3
            )
            target = output / key
            target.mkdir()
            atomic_write_json(target / "receipt.json", receipt)
            print(key, record.get("review", {}).get("accepted"), flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--cases", nargs="+")
    args = parser.parse_args()
    asyncio.run(review_directory(args.root, args.output, args.cases))
