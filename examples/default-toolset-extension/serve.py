"""Serve an installed toolset as the data-side MCP service or HTTP API."""
import argparse
import os
from pathlib import Path

import uvicorn

from data_gateway.default_toolset_endpoint import EndpointAuthentication, create_http, create_mcp


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--config', type=Path, required=True)
    parser.add_argument('--mode', choices=['mcp', 'http'], required=True)
    parser.add_argument('--host', default='127.0.0.1')
    parser.add_argument('--port', type=int, required=True)
    args = parser.parse_args()
    token = os.getenv('DEFAULT_TOOLSET_TOKEN')
    if args.host not in {'127.0.0.1', 'localhost', '::1'} and not token:
        parser.error('Remote listening requires DEFAULT_TOOLSET_TOKEN')
    if args.mode == 'mcp':
        app = create_mcp(args.config, args.host, args.port).streamable_http_app()
    else:
        app = create_http(args.config)
    uvicorn.run(EndpointAuthentication(app, token), host=args.host, port=args.port)


if __name__ == '__main__':
    main()
