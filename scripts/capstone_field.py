"""Business Data Gateway field checks using the installed Capstone MCP client."""

import argparse
import json
import runpy
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["doctor", "sources", "pair", "schema", "compare", "compare-task"])
    args = parser.parse_args(sys.argv[1:2])
    if args.command == "doctor" and len(sys.argv) > 2:
        parser.error("doctor accepts no connection or other options")
    if sys.version_info < (3, 12):
        raise SystemExit("Python 3.12 or later is required")
    if args.command == "compare-task":
        from scripts.capstone_task_compare import main as compare_task

        return compare_task(sys.argv[2:])
    if args.command == "compare":
        from scripts.capstone_compare import main as compare

        return compare(sys.argv[2:])
    try:
        from capstone_agent.data_gateway_mcp import DataGatewayMcp
        from mcp.client.streamable_http import streamable_http_client
        import httpx
    except ImportError:
        raise SystemExit(
            "Use the Capstone Python environment with its MCP and HTTP dependencies installed."
        ) from None
    if (
        not all(
            callable(getattr(DataGatewayMcp, method, None))
            for method in ("prepare", "exact_contracts", "call")
        )
        or not callable(streamable_http_client)
        or not callable(httpx.AsyncClient)
    ):
        raise SystemExit("Incompatible Capstone MCP client")
    if args.command == "doctor":
        from scripts import check_capstone_schema

        print(
            json.dumps(
                dict(
                    client_importable=callable(check_capstone_schema.main),
                    gateway_contacted=False,
                    production_verified=False,
                )
            )
        )
        return
    sys.argv.pop(1)
    sys.argv[0] += " " + args.command
    if args.command == "schema":
        from scripts.check_capstone_schema import main as schema

        schema(allow_synthetic=False)
    else:
        runpy.run_module("scripts.check_capstone_" + args.command, run_name="__main__")


if __name__ == "__main__":
    main()
