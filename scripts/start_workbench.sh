#!/usr/bin/env sh
# Real-source workbench; model credentials remain in the caller's environment.
set -eu
cd "$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)"
if [ -n "${DATA_GATEWAY_MCP_URL:-}" ]; then
  exec uv run --locked python -m data_gateway.client \
    --gateway-config "${DATA_GATEWAY_CONFIG:-config/gateway.epri.json}" \
    --mcp-url "$DATA_GATEWAY_MCP_URL" serve "$@"
fi
exec uv run --locked python -m data_gateway.client \
  --gateway-config "${DATA_GATEWAY_CONFIG:-config/gateway.epri.json}" \
  serve "$@"
