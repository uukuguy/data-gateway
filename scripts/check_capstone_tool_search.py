"""Rank Chinese tool intents using Capstone's authorized catalog and search code."""

import argparse
import asyncio
import json
from pathlib import Path
import subprocess

from scripts.check_capstone_catalog import POLICY, catalog_receipt


async def main(connection, root):
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    client = DataGatewayMcp(connection, POLICY)
    catalog = await client.prepare()
    baseline = catalog_receipt(catalog)
    run = subprocess.run(
        ["node", Path(__file__).with_suffix(".mjs"), root],
        input=json.dumps(catalog["tools"]),
        text=True,
        capture_output=True,
        timeout=30,
    )
    if run.returncode not in (0, 2) or not run.stdout:
        raise SystemExit(
            "Search check failed. Check Capstone resources and authorized roles."
        )
    if catalog_receipt(await client.prepare()) != baseline:
        raise SystemExit("Catalog changed during tool search. Discard the comparison.")
    print(json.dumps(json.loads(run.stdout), indent=2))
    return run.returncode


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", required=True, type=Path)
    parser.add_argument("--capstone-root", default=Path("../capstone"), type=Path)
    args = parser.parse_args()
    raise SystemExit(asyncio.run(main(args.connection, args.capstone_root)))
