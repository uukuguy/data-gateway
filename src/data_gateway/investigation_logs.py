"""Authorized, bounded projections of retained diagnostic events."""
from collections import deque
from datetime import datetime, timezone
from hashlib import sha256
import hmac
import json
from pathlib import Path
from typing import Annotated, Literal

from pydantic import Field, model_validator

from .contracts import StrictModel
from .diagnostics import identifier, SAFE_EXCEPTION_TYPES
from .investigation import InvestigationError, ReadRequest

LOG_VERSION = "gateway-investigation-logs/1"
Ref = Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]
LogCursor = Annotated[str, Field(pattern=r"^[a-f0-9]{64}~[a-f0-9]{64}$")]
Level = Literal["info", "warning", "error"]
Component = Literal["gateway", "database", "cache", "provider", "source", "execution"]

_MESSAGES = {
    "source_instance_mismatch": "数据来源实例不匹配，请核对原接入基准",
    "service_instance_mismatch": "服务实例不匹配，请核对原接入基准",
    "data_environment_mismatch": "提供方报告数据环境不匹配，请重新发现符合要求的来源，保留原环境约束",
    "data_environment_unknown": "提供方未声明数据环境，请核对来源配置，保留原环境约束",
    "authorization_view_changed": "授权范围已变更，请重新发现当前可用工具",
    "publication_changed": "发布版本已变更，请重新发现当前可用工具",
    "mcp_execution_unknown": "已进入上游调用，执行结果未知，请查证原请求，避免重复执行",
    "mcp_session_lost_before_dispatch": "上游会话在工具派发前中断",
    "mcp_connect_failed": "重连后仍无法完成上游连接或发现，工具未派发",
    "read_constraints_required": "请先核对服务说明，按原目标补齐环境、来源和服务实例约束",
    "query_ref_required": "提供方要求预检引用，请先预检同一请求，再携带引用执行",
    "field_context_changed": "提供方报告主表字段依据变化，查询未执行。请保留来源约束，按原关键词重新查证列定义和注释，再复核预检",
    "query_ref_mismatch": "提供方报告预检引用不匹配，查询未执行，请核对请求与来源后重新预检",
    "query_rows_discarded_source_changed": "提供方报告查询已执行，来源或结构变化，结果已丢弃。请核对原请求，勿自动重发",
    "query_rows_discarded_schema_unverified": "提供方报告查询已执行，结构复核失败，结果已丢弃。请核对原请求，勿自动重发",
    "schema_recheck_failed": "提供方未能完成结构复核，请核对原请求状态",
    "schema_unavailable": "提供方无法读取表结构，请重新发现授权目录",
    "source_revision_mismatch": "来源版本与请求不匹配，请按同一版本重新收集证据",
    "source_revision_unavailable": "来源无法核对请求的版本，请保留版本约束并核对来源能力",
    "source_changed": "读取过程中来源版本已变化，请从同一版本重新收集证据",
    "region_source_changed": "区域目录来源已变化，请重新核对范围与分页结果",
    "region_scope_changed": "区域范围引用已变化，请重新确认范围并从首页读取",
    "query_timeout": "查询超时",
    "source_timeout": "来源读取超时",
    "source_not_connected": "来源未连接",
    "source_protocol_error": "来源响应格式不符合契约",
    "provider_not_configured": "提供方尚未配置",
    "request_cancelled": "网关已观测到请求取消",
    "binding_unavailable": "数据来源绑定不可用",
    "result_limit_exceeded": "结果超过读取预算",
    "source_response_limit": "来源响应超过大小预算",
    "source_busy": "来源当前繁忙",
    "source_binding_identity_mismatch": "来源返回的绑定身份与查询不符",
    "provider_operation_revision_mismatch": "提供方操作修订已变化",
    "source_fields_not_declared": "来源目录未声明请求字段",
    "metric_not_declared_for_object_type": "来源未给当前对象类型声明该指标",
    "bridge_unavailable": "服务总线桥接不可用",
}


def _instant(value):
    parsed = datetime.fromisoformat(value)
    if parsed.utcoffset() is None:
        raise ValueError("Expected an ISO timestamp with timezone")
    try:
        return parsed.astimezone(timezone.utc)
    except OverflowError as exc:
        raise ValueError("Timestamp exceeds the supported range") from exc


class LogRequest(ReadRequest):
    component: Component | None = None
    severity: Level | None = None
    start_time: Annotated[str, Field(max_length=40)] | None = None
    end_time: Annotated[str, Field(max_length=40)] | None = None
    limit: Annotated[int, Field(strict=True, ge=1, le=50)] = 20
    cursor: LogCursor | None = None
    around_record_ref: Ref | None = None

    @model_validator(mode="after")
    def log_range(self):
        start = _instant(self.start_time) if self.start_time is not None else None
        end = _instant(self.end_time) if self.end_time is not None else None
        if start is not None and end is not None and start >= end:
            raise ValueError("Expected an increasing time interval")
        if self.cursor is not None and self.around_record_ref is not None:
            raise ValueError("Select a cursor or a context reference")
        return self


class LogRecord(StrictModel):
    record_ref: Ref
    time: str
    component: Component
    stage: str
    event: Literal["started", "finished"]
    severity: Level
    message: str
    message_basis: Literal["gateway_template"]
    exception_chain: Annotated[list[str], Field(max_length=4)]


class LogPage(StrictModel):
    contract_version: Literal["gateway-investigation-logs/1"] = LOG_VERSION
    association: Literal["authorized_request_id"] = "authorized_request_id"
    log_read_status: Literal["retained", "not_observed", "unavailable"]
    records: Annotated[list[LogRecord], Field(max_length=50)]
    next_cursor: LogCursor | None = None
    truncated: bool = False
    automatic_retry: Literal[False] = False


def _record(row, observed_at):
    event = row.get("event")
    if event not in {"started", "finished"}:
        return None
    stage = identifier(row.get("stage")) or "gateway.call"
    prefix = stage.partition(".")[0]
    component = prefix if prefix in {"database", "cache", "provider", "source", "execution"} else "gateway"
    status = row.get("status")
    severity = ("error" if status in {"failed", "error"} else
                "warning" if status in {"partial", "unavailable", "cancelled"} else "info")
    message = _MESSAGES.get(row.get("error_code"))
    if message is None:
        message = ("阶段开始" if event == "started" else
                   {"error": "阶段执行失败", "warning": "阶段返回部分结果或受限状态", "info": "阶段结束"}[severity])
    chain = row.get("exception_chain")
    if not isinstance(chain, list):
        chain = [row["error_type"]] if isinstance(row.get("error_type"), str) else []
    return {
        "record_ref": sha256(json.dumps([row["request_id"], row.get("span_id"), event, row["at"]],
                                        ensure_ascii=False).encode()).hexdigest(),
        "time": observed_at.isoformat(), "component": component, "stage": stage, "event": event,
        "severity": severity, "message": message, "message_basis": "gateway_template",
        "exception_chain": [kind if isinstance(kind, str) and kind in SAFE_EXCEPTION_TYPES
                            else "Exception" for kind in chain[:4]],
    }


def _read_events(path, request_id, *, max_bytes, max_events, project=_record):
    path = Path(path)
    files = [path.with_name(f"{path.name}.{n}") for n in range(5, 0, -1)] + [path]
    records = deque(maxlen=max_events)
    truncated = False
    for file in files:
        if file.is_symlink() or not file.is_file():
            continue
        with file.open("rb") as handle:
            size = file.stat().st_size
            if size > max_bytes:
                handle.seek(size - max_bytes)
                truncated = True
            body = handle.read(max_bytes)
            if size > max_bytes:
                body = body.partition(b"\n")[2]
        for line in body.splitlines():
            try:
                row = json.loads(line)
                if not isinstance(row, dict) or row.get("request_id") != request_id:
                    continue
                record = project(row, _instant(row["at"]))
            except (ValueError, KeyError, TypeError, UnicodeError):
                truncated = True
                continue
            if record:
                truncated = truncated or len(records) == max_events
                records.append(record)
    distinct = {row["record_ref"]: row for row in records}
    return sorted(distinct.values(), key=lambda row: (row["time"], row["record_ref"])), truncated


def read_logs(path, request_id, handle, *, component=None, severity=None, start_time=None, end_time=None,
              limit=20, cursor=None, around_record_ref=None, max_bytes=4_000_000, max_events=2000):
    if request_id is None:
        return LogPage(log_read_status="not_observed", records=[]).model_dump()
    bounds = [_instant(value).isoformat() if value is not None else None for value in (start_time, end_time)]
    start, end = bounds

    def signature(ref):
        scope = json.dumps([request_id, component, severity, *bounds, ref], separators=(",", ":"))
        return hmac.new(handle.encode(), scope.encode(), sha256).hexdigest()

    anchor = None
    if cursor is not None:
        anchor, _, mac = cursor.partition("~")
        if not hmac.compare_digest(mac, signature(anchor)):
            raise InvestigationError("receipt_not_visible", 404)
    try:
        events, truncated = _read_events(path, request_id, max_bytes=max_bytes, max_events=max_events)
    except OSError:
        return LogPage(log_read_status="unavailable", records=[], truncated=True).model_dump()
    window = [row for row in events if (start is None or row["time"] >= start) and (end is None or row["time"] < end)]
    matches = [row for row in window if (component is None or row["component"] == component)
               and (severity is None or row["severity"] == severity)]
    next_cursor = None
    if around_record_ref is not None:
        if not any(row["record_ref"] == around_record_ref for row in matches):
            raise InvestigationError("log_record_not_visible", 404)
        center = next(i for i, row in enumerate(window) if row["record_ref"] == around_record_ref)
        left = max(0, center - limit // 2)
        page = window[left:left + limit]
    else:
        start_index = 0
        if anchor:
            match = next((i for i, row in enumerate(matches) if row["record_ref"] == anchor), None)
            if match is None:
                raise InvestigationError("log_cursor_unavailable", 410)
            start_index = match + 1
        page = matches[start_index:start_index + limit]
        if start_index + len(page) < len(matches):
            ref = page[-1]["record_ref"]
            next_cursor = f"{ref}~{signature(ref)}"
    return LogPage(log_read_status="retained" if events else "not_observed", records=page,
                   next_cursor=next_cursor, truncated=truncated).model_dump()


def log_contract():
    import os

    from .investigation import BASE, ErrorResponse

    return {
        "contract_version": LOG_VERSION,
        "operations": {"contract": {"method": "GET", "path": BASE + "/log-contract"},
                       "logs": {"method": "POST", "path": BASE + "/logs"}},
        "schemas": {model.__name__: model.model_json_schema()
                    for model in (LogRequest, LogPage, ErrorResponse)},
        "limits": {"max_page_size": 50, "max_events_per_call": 2000,
                   "max_bytes_per_rotation_file": 4_000_000, "max_rotation_files": 6},
        "export": {
            "deployment_policy": ("allow_sanitized" if os.getenv("DATA_GATEWAY_INVESTIGATION_EXPORT") == "allow_sanitized"
                                  else "undeclared"),
            "allowed": ["contract_version", "association", "log_read_status", "truncated", "automatic_retry"],
            "onsite_only": ["records", "next_cursor"],
            "unlisted": "undeclared",
            "never_include": ["binding_handle", "credentials", "arguments", "sql_values", "business_result"],
        },
    }
