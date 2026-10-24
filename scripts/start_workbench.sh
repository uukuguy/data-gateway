#!/usr/bin/env sh
# Real-source workbench; model credentials remain in the caller's environment.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
if [ "${DATA_GATEWAY_WORKBENCH_STDIO:-0}" = "1" ]; then
  exec uv run --locked python -m data_gateway.client \
    --gateway-config "${DATA_GATEWAY_CONFIG:-config/gateway.epri.json}" \
    serve --stdio --host 127.0.0.1 "$@"
fi
exec uv run --locked python -m data_gateway.client \
  --gateway-config "${DATA_GATEWAY_CONFIG:-config/gateway.epri.json}" \
  --mcp-url "${DATA_GATEWAY_MCP_URL:-http://127.0.0.1:18001/mcp}" \
  serve --host "${DATA_GATEWAY_WORKBENCH_BIND:-0.0.0.0}" "$@"
