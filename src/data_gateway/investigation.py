"""Durable investigation ownership and payload-free, versioned receipts."""
from contextlib import contextmanager
from contextvars import ContextVar
from hashlib import sha256
import hmac
import json
import os
from pathlib import Path
import secrets
import sqlite3
from time import time
from typing import Annotated, Literal

from pydantic import Field, ValidationError, model_validator
from starlette.requests import Request
from starlette.responses import JSONResponse

from .contracts import StrictModel
from .diagnostics import identifier
from .provider_access import current_grant, grant_still_valid

VERSION = "gateway-investigation/1"
META_KEY = "gateway/investigation"
BASE = "/investigations/v1"
BINDING_SECONDS = 86400
RETENTION_SECONDS = 604800
MAX_CALLS = 1000
dispatch_expected = ContextVar("gateway_investigation_dispatch", default=None)
Id = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}$")]
Handle = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{43}$")]
Cursor = Annotated[str, Field(pattern=r"^[A-Za-z0-9_.:-]{1,128}~[a-f0-9]{64}$")]


class InvestigationError(ValueError):
    def __init__(self, code, status=400):
        super().__init__(code)
        self.code, self.status = code, status


class BindRequest(StrictModel):
    instance_id: Id
    workspace_id: Id
    investigation_id: Id
    idempotency_key: Id


class ScopeRequest(StrictModel):
    binding_handle: Handle
    workspace_id: Id
    investigation_id: Id


class ReadRequest(ScopeRequest):
    client_call_id: Id | None = None
    request_id: Id | None = None

    @model_validator(mode="after")
    def exactly_one_identifier(self):
        if (self.client_call_id is None) == (self.request_id is None):
            raise ValueError("Select exactly one call identifier")
        return self


class ListRequest(ScopeRequest):
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20
    cursor: Cursor | None = None


class CallMetadata(ScopeRequest):
    contract_version: Literal["gateway-investigation/1"]


class BindingResponse(StrictModel):
    contract_version: Literal["gateway-investigation/1"] = VERSION
    binding_handle: Handle
    expires_at: float
    receipt_retention_seconds: int = RETENTION_SECONDS


class Phase(StrictModel):
    stage: Id
    status: Literal["unknown", "ok", "partial", "unavailable", "error", "failed", "cancelled"]
    elapsed_ms: Annotated[float, Field(ge=0)] | None = None


class Receipt(StrictModel):
    contract_version: Literal["gateway-investigation/1"] = VERSION
    state: Literal["unknown", "observed"]
    observed_status: Literal["ok", "partial", "unavailable", "error", "failed", "cancelled"] | None
    client_call_id: Id
    request_id: Id | None
    instance_id: Id
    gateway_version: str | None
    tool: str
    tool_contract_revision: str
    elapsed_ms: float | None
    error_code: Id | None
    phases: Annotated[list[Phase], Field(max_length=50)]
    phase_read_status: Literal["not_requested", "retained", "not_observed", "unavailable"] = "not_requested"
    truncated: bool = False
    automatic_retry: Literal[False] = False


class ReceiptPage(StrictModel):
    contract_version: Literal["gateway-investigation/1"] = VERSION
    receipts: Annotated[list[Receipt], Field(max_length=50)]
    next_cursor: Cursor | None = None


class ErrorDetail(StrictModel):
    code: Id
    automatic_retry: Literal[False] = False


class ErrorResponse(StrictModel):
    contract_version: Literal["gateway-investigation/1"] = VERSION
    error: ErrorDetail
    receipt: Receipt | None = None


class CloseResponse(StrictModel):
    contract_version: Literal["gateway-investigation/1"] = VERSION
    state: Literal["closed"] = "closed"


class BindingStore:
    def __init__(self, path: Path, instance_id: str, *, gateway_version=None):
        self.path, self.instance_id, self.gateway_version = path, instance_id, gateway_version

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        try:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS bindings (
                  handle TEXT PRIMARY KEY, subject TEXT NOT NULL, workspace TEXT NOT NULL,
                  investigation TEXT NOT NULL, instance TEXT NOT NULL, owner_key TEXT NOT NULL,
                  providers TEXT NOT NULL, expires REAL NOT NULL, closed INTEGER NOT NULL DEFAULT 0,
                  UNIQUE(subject, instance, owner_key)
                );
                CREATE TABLE IF NOT EXISTS calls (
                  handle TEXT NOT NULL, client TEXT NOT NULL, fingerprint TEXT NOT NULL,
                  provider TEXT, tool TEXT NOT NULL, revision TEXT NOT NULL, request TEXT,
                  status TEXT, elapsed REAL, error TEXT, created REAL NOT NULL,
                  gateway_version TEXT, PRIMARY KEY(handle, client)
                );
                CREATE INDEX IF NOT EXISTS receipt_by_request ON calls(handle, request);
            """)
            db.execute("BEGIN IMMEDIATE")
            with db:
                yield db
        finally:
            db.close()

    def bind(self, subject, workspace, investigation, key, providers):
        with self.transaction() as db:
            prior = db.execute(
                "SELECT * FROM bindings WHERE subject=? AND instance=? AND owner_key=?",
                (subject, self.instance_id, key)).fetchone()
            db.execute("DELETE FROM calls WHERE created < ?", (time() - RETENTION_SECONDS,))
            scope = sorted(providers)
            if prior:
                if (prior["workspace"], prior["investigation"], json.loads(prior["providers"])) != (
                    workspace, investigation, scope
                ):
                    raise InvestigationError("binding_conflict", 409)
                if prior["expires"] <= time():
                    raise InvestigationError("binding_expired", 410)
                if prior["closed"]:
                    raise InvestigationError("binding_closed", 409)
                return BindingResponse(binding_handle=prior["handle"], expires_at=prior["expires"]).model_dump()
            handle, expires = secrets.token_urlsafe(32), time() + BINDING_SECONDS
            db.execute("INSERT INTO bindings VALUES (?,?,?,?,?,?,?,?,0)",
                       (handle, subject, workspace, investigation, self.instance_id, key, json.dumps(scope), expires))
            return BindingResponse(binding_handle=handle, expires_at=expires).model_dump()

    def _binding(self, db, subject, handle, current, owner=None):
        row = db.execute("SELECT * FROM bindings WHERE handle=? AND subject=? AND instance=?",
                         (handle, subject, self.instance_id)).fetchone()
        if row is None or (owner is not None and (row["workspace"], row["investigation"]) != owner):
            raise InvestigationError("receipt_not_visible", 404)
        eligible = frozenset(json.loads(row["providers"])) & current
        if not eligible:
            raise InvestigationError("receipt_not_visible", 404)
        if row["expires"] <= time():
            raise InvestigationError("binding_expired", 410)
        return row, eligible

    def claim(self, subject, handle, current, client, tool, arguments, provider, revision, *, owner=None, request_id=None):
        fingerprint = sha256(json.dumps([tool, arguments, provider, revision], sort_keys=True,
                                        separators=(",", ":"), allow_nan=False).encode()).hexdigest()
        with self.transaction() as db:
            binding, eligible = self._binding(db, subject, handle, current, owner)
            if not eligible or (provider is not None and provider not in eligible):
                raise InvestigationError("receipt_not_visible", 404)
            if binding["closed"]:
                raise InvestigationError("binding_closed", 409)
            row = db.execute("SELECT * FROM calls WHERE handle=? AND client=?", (handle, client)).fetchone()
            if row:
                if row["fingerprint"] != fingerprint:
                    raise InvestigationError("call_conflict", 409)
                return self._receipt(row)
            count = db.execute("SELECT COUNT(*) FROM calls WHERE handle=?", (handle,)).fetchone()[0]
            if count >= MAX_CALLS:
                raise InvestigationError("binding_call_limit", 429)
            db.execute("""INSERT INTO calls(handle,client,fingerprint,provider,tool,revision,created,gateway_version,request)
                          VALUES (?,?,?,?,?,?,?,?,?)""",
                       (handle, client, fingerprint, provider, tool, revision, time(), self.gateway_version, request_id))

    def finish(self, handle, client, request_id, status, elapsed, error):
        with self.transaction() as db:
            db.execute("""UPDATE calls SET request=?,status=?,elapsed=?,error=?
                          WHERE handle=? AND client=? AND status IS NULL""",
                       (request_id, status, elapsed, identifier(error), handle, client))

    def _receipt(self, row):
        return Receipt(state="observed" if row["status"] else "unknown",
                       observed_status=row["status"], client_call_id=row["client"], request_id=row["request"],
                       instance_id=self.instance_id, gateway_version=row["gateway_version"],
                       tool=row["tool"], tool_contract_revision=row["revision"],
                       elapsed_ms=row["elapsed"], error_code=row["error"], phases=[]).model_dump()

    def read(self, subject, handle, current, *, client_call_id=None, request_id=None, owner=None):
        with self.transaction() as db:
            _, eligible = self._binding(db, subject, handle, current, owner)
            if client_call_id is not None:
                row = db.execute("SELECT * FROM calls WHERE handle=? AND client=?",
                                 (handle, client_call_id)).fetchone()
            else:
                row = db.execute("SELECT * FROM calls WHERE handle=? AND request=?",
                                 (handle, request_id)).fetchone()
            if not eligible or row is None or (row["provider"] is not None and row["provider"] not in eligible):
                raise InvestigationError("receipt_not_visible", 404)
            return self._receipt(row)

    def list_receipts(self, subject, handle, current, owner, limit, cursor):
        with self.transaction() as db:
            _, eligible = self._binding(db, subject, handle, current, owner)
            placeholders = ",".join("?" for _ in eligible)
            scope = "handle=? AND (provider IS NULL OR provider IN (" + placeholders + "))"
            params = (handle, *sorted(eligible))
            offset = 0
            if cursor is not None:
                anchor_id, _, signature = cursor.rpartition("~")
                if not hmac.compare_digest(signature, self._cursor_signature(handle, anchor_id)):
                    raise InvestigationError("receipt_not_visible", 404)
                anchor = db.execute("SELECT rowid FROM calls WHERE " + scope + " AND client=?",
                                    (*params, anchor_id)).fetchone()
                if anchor is None:
                    raise InvestigationError("receipt_not_visible", 404)
                offset = anchor["rowid"]
            rows = db.execute("SELECT * FROM calls WHERE " + scope + " AND rowid>? ORDER BY rowid LIMIT ?",
                              (*params, offset, limit + 1)).fetchall()
            next_cursor = None
            if len(rows) > limit:
                anchor_id = rows[limit - 1]["client"]
                next_cursor = anchor_id + "~" + self._cursor_signature(handle, anchor_id)
            return ReceiptPage(receipts=[self._receipt(row) for row in rows[:limit]],
                               next_cursor=next_cursor).model_dump()

    @staticmethod
    def _cursor_signature(handle, anchor):
        return hmac.new(handle.encode(), anchor.encode(), sha256).hexdigest()

    def close(self, subject, handle, current, owner):
        with self.transaction() as db:
            _, eligible = self._binding(db, subject, handle, current, owner)
            if not eligible:
                raise InvestigationError("receipt_not_visible", 404)
            db.execute("UPDATE bindings SET closed=1 WHERE handle=?", (handle,))


async def control_request(request: Request, ledger, diagnostic_path, allowed_providers):
    from asyncio import to_thread

    from .diagnostic_reader import read_request_stages
    from .investigation_logs import LogRequest, log_contract, read_logs
    from .investigation_evidence import evidence_contract, export_approved, project_evidence

    grant = current_grant.get()
    status, body = 200, None
    try:
        if grant is None or grant.investigation_subject is None:
            raise InvestigationError("receipt_not_visible", 404)
        providers = grant.providers & allowed_providers()
        if not providers:
            raise InvestigationError("receipt_not_visible", 404)

        def require_current_scope():
            # The request body and ledger/log reads can outlive their original grant.
            if not grant_still_valid() or not providers.issubset(allowed_providers()):
                raise InvestigationError("receipt_not_visible", 404)

        operation = request.url.path.removeprefix(BASE + "/")
        if request.method == "GET" and operation in {"contract", "log-contract", "evidence-contract"}:
            body = {"contract": contract, "log-contract": log_contract, "evidence-contract": evidence_contract}[operation]()
        else:
            models = {"bind": BindRequest, "read": ReadRequest, "list": ListRequest,
                      "close": ScopeRequest, "logs": LogRequest, "evidence": ReadRequest}
            if request.method != "POST" or operation not in models:
                raise InvestigationError("receipt_not_visible", 404)
            if request.headers.get("content-type", "").split(";", 1)[0].lower() != "application/json":
                raise InvestigationError("invalid_investigation_request")
            chunks = bytearray()
            async for chunk in request.stream():
                chunks.extend(chunk)
                if len(chunks) > 16384:
                    raise InvestigationError("invalid_investigation_request", 413)
            require_current_scope()
            payload = models[operation].model_validate_json(chunks)
            owner = (payload.workspace_id, payload.investigation_id)
            subject = grant.investigation_subject
            if operation == "bind":
                if payload.instance_id != ledger.instance_id:
                    raise InvestigationError("binding_instance_mismatch", 409)
                body = await to_thread(ledger.bind, subject, *owner, payload.idempotency_key, providers)
            elif operation == "close":
                await to_thread(ledger.close, subject, payload.binding_handle, providers, owner)
                body = CloseResponse().model_dump()
            elif operation == "list":
                body = await to_thread(ledger.list_receipts, subject, payload.binding_handle, providers,
                                       owner, payload.limit, payload.cursor)
            else:
                body = await to_thread(ledger.read, subject, payload.binding_handle, providers,
                                       client_call_id=payload.client_call_id, request_id=payload.request_id, owner=owner)
                require_current_scope()
                if operation == "logs":
                    options = payload.model_dump(include={"component", "severity", "start_time", "end_time",
                                                          "limit", "cursor", "around_record_ref"})
                    body = await to_thread(read_logs, diagnostic_path, body["request_id"],
                                           payload.binding_handle, **options)
                elif operation == "evidence":
                    if not export_approved():
                        raise InvestigationError("evidence_export_undeclared", 403)
                    body = await to_thread(project_evidence, diagnostic_path, body)
                    if not export_approved():
                        raise InvestigationError("evidence_export_undeclared", 403)
                elif body["request_id"]:
                    body.update(await to_thread(read_request_stages, diagnostic_path, body["request_id"]))
        require_current_scope()
    except ValidationError:
        status, body = 400, error_packet("invalid_investigation_request")
    except InvestigationError as exc:
        status, body = exc.status, error_packet(exc.code)
    except (OSError, sqlite3.Error):
        status, body = 503, error_packet("investigation_store_unavailable")
    return JSONResponse(body, status_code=status, headers={"Cache-Control": "no-store"})


def error_packet(code):
    return {"contract_version": VERSION, "error": {"code": code, "automatic_retry": False}}


def contract():
    return {
        "contract_version": VERSION, "metadata_key": META_KEY,
        "binding_ttl_seconds": BINDING_SECONDS, "receipt_retention_seconds": RETENTION_SECONDS,
        "max_calls_per_binding": MAX_CALLS,
        "operations": {name: {"method": method, "path": BASE + "/" + name} for name, method in (
            ("contract", "GET"), ("bind", "POST"), ("read", "POST"), ("list", "POST"), ("close", "POST"))},
        "schemas": {model.__name__: model.model_json_schema() for model in (
            BindRequest, BindingResponse, ScopeRequest, ReadRequest, ListRequest, CallMetadata, Receipt,
            ReceiptPage, CloseResponse, ErrorResponse)},
        "export": {
            "deployment_policy": ("allow_sanitized" if os.getenv("DATA_GATEWAY_INVESTIGATION_EXPORT") == "allow_sanitized"
                                  else "undeclared"),
            "allowed": ["contract_version", "state", "observed_status", "elapsed_ms", "phase_read_status",
                        "truncated", "automatic_retry"],
            "onsite_only": ["client_call_id", "request_id", "instance_id", "tool", "error_code", "phases", "next_cursor"],
            "undeclared": ["gateway_version", "tool_contract_revision"],
            "never_include": ["binding_handle", "credentials", "arguments", "business_result"],
            "unlisted": "undeclared",
        },
    }
