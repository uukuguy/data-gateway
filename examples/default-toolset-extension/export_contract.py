"""Export an installed toolset as a local, MCP, or HTTP extension contract."""
import argparse
import json
from pathlib import Path

from data_gateway.toolset_externalize import extension_contract, installed_contract


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--toolset', default='table_access')
    parser.add_argument('--execution', choices=['local', 'http', 'mcp'], required=True)
    parser.add_argument('--url', default='http://127.0.0.1:18009/mcp')
    parser.add_argument('--environment', default='synthetic')
    parser.add_argument('--auth-env', default='')
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    document = extension_contract(
        installed_contract(args.toolset), args.execution,
        url=None if args.execution == 'local' else args.url,
        environment_id=None if args.execution == 'local' else args.environment,
        auth_env=args.auth_env or None)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(document, ensure_ascii=False, indent=2) + '\n')
    print(f"{document['registration_id']} {args.execution} tools={len(document['tools'])}")


if __name__ == '__main__':
    main()
