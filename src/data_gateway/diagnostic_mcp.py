"""MCP transport-independent task metadata and invocation lifecycle."""
import os
from pathlib import Path
import time
from mcp.server.fastmcp import FastMCP
from .diagnostics import Diagnostics


class DiagnosticFastMCP(FastMCP):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        default = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime')) / 'diagnostics/calls.jsonl'
        self.diagnostics = Diagnostics(os.getenv('DATA_GATEWAY_DIAGNOSTICS_PATH', str(default)))

    async def call_tool(self, name, arguments):
        metadata = {}
        try:
            meta = self.get_context().request_context.meta
            if meta:
                metadata = meta.model_dump().get('gateway/diagnostics') or {}
        except (ValueError, LookupError):
            pass
        if not isinstance(metadata, dict):
            metadata = {}
        started = time.monotonic()
        with self.diagnostics.call(name, metadata) as trace:
            response = await super().call_tool(name, arguments)
            structured = response if isinstance(response, dict) else getattr(response, 'structuredContent', None)
            if isinstance(response, tuple) and len(response) == 2 and isinstance(response[1], dict):
                structured = response[1]
            if structured is None and isinstance(response, list) and len(response) == 1:
                text = getattr(response[0], 'text', None)
                if isinstance(text, str) and len(text) <= 1_000_000:
                    import json
                    try:
                        structured = json.loads(text)
                    except ValueError:
                        pass
            status = 'error' if getattr(response, 'isError', False) else 'ok'
            error_code = None
            if isinstance(structured, dict):
                if structured.get('status') in {'ok','partial','unavailable','error'} and status != 'error':
                    status = structured['status']
                from .diagnostics import identifier
                gaps = structured.get('gaps')
                if isinstance(gaps, list) and gaps and isinstance(gaps[0], dict):
                    error_code = identifier(gaps[0].get('reason'))
            self.diagnostics.finish(trace, status,
                                    round((time.monotonic()-started)*1000, 3), error_code=error_code)
            return response
