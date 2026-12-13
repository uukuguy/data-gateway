"""MCP transport-independent task metadata and invocation lifecycle."""
import asyncio
import json
import os
import sqlite3
from pathlib import Path
import time
from mcp.server.fastmcp import FastMCP
from .diagnostics import Diagnostics, business_error_code
from .mcp_session_pool import ReconnectFailed, SessionLost


class DiagnosticFastMCP(FastMCP):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        default = Path(os.getenv('DATA_GATEWAY_STATE_DIR', 'runtime')) / 'diagnostics/calls.jsonl'
        self.diagnostics = Diagnostics(os.getenv('DATA_GATEWAY_DIAGNOSTICS_PATH', str(default)))

    async def call_tool(self, name, arguments):
        metadata = {}
        supplied = {}
        try:
            meta = self.get_context().request_context.meta
            if meta:
                supplied = meta.model_dump()
                metadata = supplied.get('gateway/diagnostics') or {}
        except (ValueError, LookupError):
            pass
        if not isinstance(metadata, dict):
            metadata = {}
        started = time.monotonic()
        from .investigation import CallMetadata, InvestigationError, META_KEY, dispatch_expected, error_packet
        from .provider_access import current_grant, grant_still_valid

        def no_dispatch(code, receipt=None):
            from mcp.types import CallToolResult, TextContent

            packet = error_packet(code)
            if receipt is not None:
                packet["receipt"] = receipt
            response = CallToolResult(isError=True, structuredContent=packet,
                                  content=[TextContent(type="text", text=json.dumps(packet))])

            elapsed = round((time.monotonic() - started) * 1000, 3)
            self.diagnostics.finish(trace, 'error', elapsed, error_code=code)
            return response

        with self.diagnostics.call(name, metadata) as trace:
            binding = None
            if META_KEY in supplied:
                grant = current_grant.get()
                if grant is None or grant.investigation_subject is None or not grant_still_valid():
                    return no_dispatch("receipt_not_visible")
                try:
                    binding = CallMetadata.model_validate(supplied[META_KEY])
                    client = trace.get("client_call_id")
                    if not client or not metadata.get("client_call_id"):
                        return no_dispatch("invalid_investigation_request")
                    tool = self.investigation_tool(name)
                    if tool is None:
                        return no_dispatch("receipt_not_visible")
                    existing = await asyncio.to_thread(
                        self.investigation_store.claim, grant.investigation_subject,
                        binding.binding_handle, grant.providers, client, name, arguments, *tool,
                        owner=(binding.workspace_id, binding.investigation_id), request_id=trace["request_id"],
                    )
                    if existing is not None:
                        # Duplicate calls bypass the normal dispatch authorization check.
                        if not grant_still_valid() or self.investigation_tool(name) != tool:
                            return no_dispatch("receipt_not_visible")
                        return no_dispatch("call_already_registered", existing)
                except InvestigationError as exc:
                    return no_dispatch(exc.code)
                except ValueError:
                    return no_dispatch("invalid_investigation_request")
                except (OSError, sqlite3.Error):
                    return no_dispatch("investigation_store_unavailable")

            dispatch = dispatch_expected.set(tool if binding is not None else None)
            try:
                response = await super().call_tool(name, arguments)
            except (SessionLost, ReconnectFailed) as exc:
                if binding is not None:
                    # A transport failure is observable even when the native outcome isn't.
                    status = None if exc.reason == "mcp_execution_unknown" else "failed"
                    elapsed = round((time.monotonic() - started) * 1000, 3)
                    await self._finish_receipt(binding, client, trace, status, elapsed, exc.reason)
                raise
            finally:
                dispatch_expected.reset(dispatch)
            structured = response if isinstance(response, dict) else getattr(response, 'structuredContent', None)
            if isinstance(response, tuple) and len(response) == 2 and isinstance(response[1], dict):
                structured = response[1]
            if structured is None and isinstance(response, list) and len(response) == 1:
                text = getattr(response[0], 'text', None)
                if isinstance(text, str) and len(text) <= 1_000_000:
                    try:
                        structured = json.loads(text)
                    except ValueError:
                        pass
            status = 'error' if getattr(response, 'isError', False) else 'ok'
            error_code = None
            if isinstance(structured, dict):
                if structured.get('status') in {'ok','partial','unavailable','error'} and status != 'error':
                    status = structured['status']
                error_code = business_error_code(structured)
            elapsed = round((time.monotonic()-started)*1000, 3)
            self.diagnostics.finish(trace, status, elapsed, error_code=error_code)
            if binding is not None:
                await self._finish_receipt(binding, client, trace, status, elapsed, error_code)
            return response

    async def _finish_receipt(self, binding, client, trace, status, elapsed, error_code):
        try:
            await asyncio.to_thread(self.investigation_store.finish, binding.binding_handle,
                                    client, trace["request_id"], status, elapsed, error_code)
        except (OSError, sqlite3.Error):
            # The write-ahead claim still prevents replay. A reader sees an unknown outcome.
            import logging
            logging.getLogger(__name__).error("Investigation receipt completion write failed")
