"""Fingerprint the current authorized catalog without reading any business object."""

import argparse
import asyncio
import hashlib
import json
from pathlib import Path

from scripts.capstone_metadata import POLICY


def fingerprint(value):
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()


def catalog_receipt(catalog):
    instance = catalog["instance"]["instance_id"]
    view = catalog["progressive"]["access_view_id"]
    publication = catalog["progressive"].get("publication_revision")
    tools = catalog["tools"]
    if not tools or not all(
        isinstance(value, str) and value.strip()
        for value in (instance, view, publication)
    ):
        raise ValueError("Incomplete catalog identity")
    contracts = []
    providers = set()
    for item in tools.values():
        meta = item["progressive"]
        provider = meta["provider_id"]
        contract = (item["name"], meta["tool_contract_revision"])
        if not all(isinstance(part, str) and part.strip() for part in contract):
            raise ValueError("Incomplete tool identity")
        if provider is not None:
            if not isinstance(provider, str) or not provider.strip():
                raise ValueError("Invalid provider identity")
            providers.add(provider)
        contracts.append((*contract, provider))
    if len({name for name, _, _ in contracts}) != len(contracts):
        raise ValueError("Ambiguous tool identity")
    return dict(
        scope="authorized_catalog_only",
        model_called=False,
        business_data_verified=False,
        production_verified=False,
        instance_sha256=fingerprint(instance),
        access_view_sha256=fingerprint(view),
        publication_sha256=fingerprint(publication),
        contracts_sha256=fingerprint(sorted(contracts)),
        visible_providers=len(providers),
        tools_without_provider=sum(p is None for _, _, p in contracts),
        admitted_tools=len(contracts),
    )


async def discover(connection):
    from capstone_agent.data_gateway_mcp import DataGatewayMcp

    return catalog_receipt(await DataGatewayMcp(connection, POLICY).prepare())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--connection", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(asyncio.run(discover(args.connection)), indent=2))
