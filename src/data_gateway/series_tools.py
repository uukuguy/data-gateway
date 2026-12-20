"""Registered, permission-scoped series discovery, plans and repeatable calculations."""

import asyncio
import contextvars
import logging
import sqlite3
import json
from datetime import timedelta
from pathlib import Path
from typing import Literal

from .contracts import Result, gap, result, validate_window
from .controlled_read import is_composed, _read_only
from .diagnostics import current_trace, identifier
from .execution_budget import checkpoint
from .platform_execution import invoke_registered, retain_recovery
from .progressive_discovery import fingerprint
from .provider_access import (
    current_grant,
    current_principal,
    visible_runtime,
    grant_valid,
    access_scope,
)
from .series_analysis import (
    FORMULA,
    REPLAY_FORMULAS,
    MAX_POINTS,
    MAX_WINDOWS,
    Series,
    cacheable_samples,
    calculate,
    comparison_blockers,
    difference_directions,
    plan_windows,
)
from .series_months import (
    MONTH_FORMULA,
    calculate_months,
    month_window,
    monthly_summary,
)
from .series_store import SeriesStore
from .slice_bindings import source_revision_reader
from .source_errors import SourceError
from .task_contract import task_status
from .toolset_runtime import as_result, response_value

OP = Literal["summary", "energy", "peak"]


def _owner(instance):
    grant = current_grant.get()
    return fingerprint(
        [
            instance,
            current_principal.get(),
            sorted(grant.providers) if grant else None,
            grant.investigation_subject if grant else None,
        ]
    )


def _page(series, packet, window):
    """Retain only required cells. Error and pagination markers never imply completeness."""
    if not isinstance(packet, dict) or packet.get("status") not in ("ok", "partial"):
        raise ValueError("analysis_source_failed")
    data = packet.get("data")
    if not isinstance(data, dict) or not isinstance(data.get(series.rows_field), list):
        raise ValueError("analysis_shape_changed")
    if (
        data.get("truncated")
        or data.get("next_page")
        or data.get("next_offset") is not None
        or data.get("next_cursor")
    ):
        raise ValueError("analysis_shard_truncated")
    items = data[series.rows_field]
    if len(items) > MAX_POINTS:
        raise ValueError("analysis_row_budget")
    rows = []
    for item in items:
        if not isinstance(item, dict):
            raise ValueError("analysis_shape_changed")
        if any(
            type(item.get(k)) is not type(v) or item[k] != v
            for k, v in series.filters.items()
        ):
            continue
        if (
            series.object_field
            and str(item.get(series.object_field)) != series.object_id
        ):
            raise ValueError("analysis_object_changed")
        value = (
            item.get(series.value_field)
            if item.get(series.valid_field, True) is True
            else None
        )
        stamp = item.get(series.time_field)
        rows.append(
            [
                stamp if isinstance(stamp, str) and len(stamp) <= 64 else None,
                (
                    value
                    if isinstance(value, (str, int, float)) and len(str(value)) <= 64
                    else None
                ),
            ]
        )
    provenance = packet.get("provenance") or {}
    return {
        "window": window,
        "rows": rows,
        "status": packet["status"],
        "unit": data.get(series.unit_field),
        "excluded": len(items) - len(rows),
        "request_id": identifier(provenance.get("request_id")),
        "response_sha256": fingerprint(packet),
        "gaps": [
            identifier(g.get("reason")) or "source_gap"
            for g in packet.get("gaps") or []
            if isinstance(g, dict)
        ],
    }


def _failure(error):
    code = str(error)
    if not code.startswith("analysis_") or not identifier(code):
        code = "analysis_invalid_request"
    message = {
        "analysis_invalid_month": "请使用 YYYY-MM 自然月，基准月必须早于目标月。",
        "analysis_month_sampling": "主来源须为区间平均功率，上报来源须为独立的区间电量。",
        "analysis_incompatible_group": "group_seconds 必须是每个来源采样间隔 seconds 的整数倍。细粒度分组可单独选择支持该粒度的来源，不能拆分粗粒度观测。",
        "analysis_group_budget": "group_seconds 必须为正且不超过窗口长度，最多 2048 组。可缩短窗口或增大分组间隔。",
        "analysis_storage_unavailable": "存储暂不可用，请恢复后先检查原计划状态，勿自动重取。",
        "analysis_checksum_failed": "计划或证据完整性检查失败。保留原引用并核查存储，勿自动重取。",
        "analysis_source_unavailable": "来源不在当前授权目录，请重新发现并核实对象与权限，不要猜测标识。",
        "analysis_catalog_changed": "目录修订已变化。请从首页重新发现，勿合并跨版本候选。",
        "analysis_binding_changed": "定义、契约或来源绑定已变化。请重新发现和预检，勿续用旧分片。",
    }.get(code, "核对授权目录、对象、时间、采样边界和预算。引用失效时请重新准备。")
    err_data = {"code": "revalidation_required", "reason": code} if code in {"analysis_catalog_changed", "analysis_binding_changed"} else None
    return as_result(result("error", err_data, gaps=[gap(code, message)]))


def _series_semantic_notes(series_list):
    from .semantic_notes import build_semantic_notes

    seconds = {s.seconds for s in series_list if getattr(s, "seconds", None)}
    units = {s.unit for s in series_list if getattr(s, "unit", None)}
    unit_conv = None
    if len(units) == 1:
        unit = next(iter(units))
        unit_conv = {"declared": unit, "domain_default": unit, "basis": "source_declared"}
    return build_semantic_notes(
        sample_seconds=next(iter(seconds)) if len(seconds) == 1 else None,
        timezone="Asia/Shanghai",
        window_semantics="left_closed_right_open",
        unit_convention=unit_conv,
    )


def _action(ref, action):
    return {"tool": "run_series_plan", "arguments": {"plan_ref": ref, "action": action}}


def _current_formula(plan):
    return MONTH_FORMULA if "baseline_window" in plan else FORMULA


def _summary(job, *, recovery=None):
    plan = job["plan"]
    state = job["state"]
    task = task_status(
        job["ref"],
        "measurement_query",
        state,
        completed=job["completed"],
        total=len(plan["shards"]),
        unit="shards",
        recovery=recovery,
    )
    data = {
        "plan_ref": job["ref"],
        "plan_sha256": job["digest"],
        "formula": plan["formula"],
        "current_formula": _current_formula(plan),
        "task": task,
        "expires_at": job["expires"],
        "reason": job["reason"],
    }
    if plan["formula"] != _current_formula(plan) and plan["operation"] == "energy":
        data["formula_notice"] = (
            "历史公式先对区间换算系数舍入，可能产生微小差额。按新版核算请另建计划。"
        )
    if task["recovery"] == "advance" and state != "running":
        data["next_action"] = _action(job["ref"], "advance")
    if (
        state == "paused"
        and not job["reason"]
        and plan["formula"] == _current_formula(plan)
    ):
        data["remaining_shards"] = len(plan["shards"]) - job["completed"]
        data["guidance"] = (
            "计划尚未完成，分片证据仅供查证，不能替代完整统计。先核对计划窗口和剩余预算，再按 next_action 继续。"
        )
    if state == "succeeded":
        data["next_action"] = _action(job["ref"], "replay")
    return data


class Analysis:
    def __init__(self, path, root, instance, gateway, runtime, snapshot):
        doc = json.loads(Path(path).read_text())
        if (
            doc.get("schema") != "gateway-series/1"
            or not 1 <= len(doc["series"]) <= 4096
        ):
            raise ValueError("Invalid series catalog")
        profiles = [Series.model_validate(s) for s in doc["series"]]
        self.index = {s.id: s for s in profiles}
        if len(self.index) != len(profiles):
            raise ValueError("Duplicate series id")
        self.instance, self.runtime, self.snapshot = instance, runtime, snapshot
        self.source_revision = source_revision_reader(gateway, runtime)
        self.store = SeriesStore(root)
        self.lanes = asyncio.Semaphore(4)
        self.tasks = {}

    def visible(self):
        runtime = visible_runtime(self.runtime())
        return {
            key: s
            for key, s in self.index.items()
            if s.tool in runtime.published
            and (runtime.tools[s.tool].provider_metadata or {}).get("provider_id")
            == s.provider
            and _read_only(runtime.tools[s.tool])
            and not is_composed(runtime.tools[s.tool])
        }

    def discover(self, query, operation, start, end, offset, limit, expected_revision):
        if (
            not 1 <= limit <= 50
            or offset < 0
            or len(query) > 128
            or bool(start) != bool(end)
        ):
            raise ValueError("analysis_invalid_query")
        if start:
            validate_window(start, end)
        visible = self.visible()
        revision = self.catalog_revision(visible)
        if expected_revision is not None and expected_revision != revision:
            raise ValueError("analysis_catalog_changed")
        matches = []
        words = query.casefold().split()
        for key, s in sorted(visible.items()):
            text = [
                key,
                s.metric,
                s.provider,
                s.object_id,
                s.canonical_id or "",
                s.scope,
                *s.aliases,
            ]
            if not all(any(word in t.casefold() for t in text) for word in words):
                continue
            problems = s.semantic_gaps(operation)
            if start:
                try:
                    plan_windows(s, start, end)
                except ValueError:
                    problems.append("window_or_budget")
            matches.append(
                {
                    **s.model_dump(exclude={"arguments", "filters"}),
                    "missing": problems,
                    "source_coverage_verified": False,
                }
            )
        conflicts = [
            k
            for k in (
                "canonical_id",
                "unit",
                "scope",
                "direction",
                "sampling",
                "seconds",
                "revision",
            )
            if len({m[k] for m in matches}) > 1
        ]
        data = {
            "candidates": matches[offset : offset + limit],
            "total": len(matches),
            "next_offset": offset + limit if len(matches) > offset + limit else None,
            "conflicts": conflicts,
            "selection_required": len(matches) > 1,
            "catalog_revision": revision,
            "source_accessed": False,
            "next_tool": "prepare_series_plan" if matches else None,
        }

        if matches:
            data["planning_options"] = {
                "prepare_monthly_comparison": "两个月份的峰值、均值、电量与分时增量，需比对上报量时另选上报来源。",
                "prepare_series_plan": "单一窗口的统计、核算与分组。",
            }
        if not matches:
            data["guidance"] = (
                "当前关键词未命中，不能推断无数据或无权限。空格分隔的词须全部匹配。若要判断可见目录是否缺少目标，请用空查询查完目录并引用相应页。"
            )
        elif all("window_or_budget" in m["missing"] for m in matches):
            data["next_tool"] = None
            data["guidance"] = (
                "当前时间参数或预算不符合声明，不能据此判定无数据。请按请求时区重新发现，"
                "北京时间用 +08:00，整月从当月首日零点至下月首日零点，不用末日 23:59:59。"
                "检查 valid_from、valid_to、采样间隔和分片预算，不得擅自缩小统计范围。"
            )
            # Suggest only an explicitly revalidated discovery. Never adjust a read.
            _, stop = validate_window(start, end)
            if (
                not offset
                and data["next_offset"] is None
                and stop.second == 59
                and not stop.microsecond
                and stop.year < 9999
            ):
                proposed = (stop + timedelta(seconds=1)).isoformat()
                for candidate in data["candidates"]:
                    try:
                        plan_windows(visible[candidate["id"]], start, proposed)
                    except ValueError:
                        continue
                    data[
                        "guidance"
                    ] += "若原意包含末秒，按 next_action 重新发现以确认右开边界。"
                    data["next_action"] = {
                        "tool": "discover_series_sources",
                        "arguments": {
                            "query": query,
                            "operation": operation,
                            "start_time": start,
                            "end_time": proposed,
                            "offset": 0,
                            "limit": limit,
                            "expected_catalog_revision": revision,
                        },
                    }
                    break
        elif all(m["missing"] for m in matches):
            data["next_tool"] = None
            data["guidance"] = (
                "当前候选均有声明或窗口缺口，先核实 missing。若缺口阻止所求结果，请停止，不要为确认已知缺口而取数。"
            )
        elif "scope" in conflicts and len({m["metric"] for m in matches}) == 1:
            data["next_tool"] = None
            data["guidance"] = (
                "同名指标的统计口径不同。若需要唯一结果或同口径差额，请停止并说明须澄清的口径，无需取数。"
            )
        elif conflicts:
            data["guidance"] = (
                "候选存在口径差异，先核对冲突字段。不得自行选择同名对象或计算不可比差额。"
            )
        if not words and matches:
            data["guidance"] = data.get("guidance", "") + (
                "空查询仅列出可见目录，不代表匹配请求。请先核对指标、对象与口径。"
                "若已看完目录仍无目标，请停止并说明可见范围缺口，禁止读取其他指标代替。"
            )
            data["next_tool"] = None
        if operation == "summary" and any(
            m["sampling"] == "instant" and not m["missing"] for m in data["candidates"]
        ):
            data["guidance"] = data.get("guidance", "") + (
                "instant 支持观测点的算术均值，不支持直接积分。目录未取数，不能据此判断缺测。"
                "若存在唯一符合请求的观测来源，可仅对它预检并检查实际覆盖。"
            )
        if (
            operation == "energy"
            and len(matches) == 1
            and data["candidates"]
            and not matches[0]["missing"]
        ):
            primary = visible[matches[0]["id"]]
            other_sampling = {
                "interval_mean": "interval_total",
                "interval_total": "interval_mean",
            }.get(primary.sampling)
            related = []
            for _, other in sorted(visible.items()):
                if (
                    other.sampling != other_sampling
                    or other.semantic_gaps("energy")
                    or comparison_blockers([primary, other], "energy")
                ):
                    continue
                if start:
                    try:
                        plan_windows(other, start, end)
                    except ValueError:
                        continue
                related.append(
                    {
                        k: getattr(other, k)
                        for k in (
                            "id",
                            "metric",
                            "provider",
                            "sampling",
                            "seconds",
                            "unit",
                            "revision",
                        )
                    }
                )
                if len(related) > 5:
                    break
            if related:
                data["energy_counterparts"] = related[:5]
                data["more_counterparts"] = len(related) > 5
                data["guidance"] = (
                    "另列可见且口径相容的功率或区间电量候选，未核实覆盖。"
                    "若需对账，先核对独立来源，按差额顺序传两个 series_ids 并使用 energy，"
                    "分组需对齐两者，整窗统计可省略 group_seconds。不得自动替换或消解歧义。"
                )
        if data["next_offset"] is not None or (words and not matches and visible):
            # A bounded explicit catalog browse can recover an over-constrained search.
            # Keep it separate from matches and never select a source automatically.
            data["next_action"] = {
                "tool": "discover_series_sources",
                "arguments": {
                    "query": query if matches else "",
                    "operation": operation,
                    "start_time": start,
                    "end_time": end,
                    "offset": data["next_offset"] or 0,
                    "limit": limit,
                    "expected_catalog_revision": revision,
                },
            }
        return data

    def catalog_revision(self, visible=None):
        if visible is None:
            visible = self.visible()
        return fingerprint({key: s.model_dump() for key, s in visible.items()})

    def bindings(self, ids):
        visible = self.visible()
        if any(key not in visible for key in ids):
            raise ValueError("analysis_source_unavailable")
        entries = {r["name"]: r for r in self.snapshot().entries.values()}
        return [
            {
                "id": key,
                "profile": fingerprint(s.model_dump()),
                "tool_contract": entries[s.tool]["tool_contract_revision"],
                "binding": self.source_revision(s.tool),
            }
            for key in ids
            for s in (visible[key],)
        ]

    @staticmethod
    def source_arguments(series, window, mode):
        args = series.arguments_for(window)
        if (
            series.tool in {"query_object_series", "query_database_series"}
            and mode != "use"
        ):
            args["cache_mode"] = mode
        return args

    def prepare(
        self,
        ids,
        start,
        end,
        operation,
        group_seconds,
        mode,
        *,
        baseline=None,
        period_hours=None,
    ):
        if not 1 <= len(ids) <= 2 or len(set(ids)) != len(ids):
            raise ValueError("analysis_select_distinct_sources")
        bindings = self.bindings(ids)
        first, last = validate_window(start, end)
        seconds = int((last - first).total_seconds())
        group = group_seconds if group_seconds is not None else seconds
        if not 1 <= group <= seconds or seconds > 2048 * group:
            raise ValueError("analysis_group_budget")
        shards, definitions = [], []
        expected = 0

        def add_windows(key, left, right):
            s = self.index[key]
            validator = self.runtime().tools[s.tool].input_validator()
            for window in plan_windows(s, left, right):
                if not validator.is_valid(self.source_arguments(s, window, mode)):
                    raise ValueError("analysis_input_contract_changed")
                shards.append([key, window])

        month_info = {}
        if baseline:
            primary = self.index[ids[0]]
            if primary.sampling != "interval_mean" or (
                len(ids) == 2 and self.index[ids[1]].sampling != "interval_total"
            ):
                raise ValueError("analysis_month_sampling")
            if (
                not 1 <= period_hours <= 24
                or 24 % period_hours
                or (period_hours * 3600) % primary.seconds
            ):
                raise ValueError("analysis_incompatible_group")
            left, right = validate_window(*baseline)
            if right > first:
                raise ValueError("analysis_invalid_month")
            add_windows(ids[0], *baseline)
            expected = int((right - left).total_seconds()) // primary.seconds
            month_info = dict(
                baseline_window=baseline,
                baseline_shards=len(shards),
                period_hours=period_hours,
            )
        for key in ids:
            s = self.index[key]
            if group % s.seconds:
                raise ValueError("analysis_incompatible_group")
            add_windows(key, start, end)
            expected += seconds // s.seconds
            definitions.append(
                {
                    **s.model_dump(exclude={"arguments", "filters"}),
                    "missing": s.semantic_gaps(operation),
                }
            )
        if expected > MAX_POINTS or len(shards) > MAX_WINDOWS:
            raise ValueError("analysis_plan_budget")
        plan = {
            "ids": ids,
            "bindings": bindings,
            "shards": shards,
            "operation": operation,
            "start": first.isoformat(),
            "end": last.isoformat(),
            "group_seconds": group,
            "cache_mode": mode,
            "formula": MONTH_FORMULA if baseline else FORMULA,
            **month_info,
        }
        blockers = comparison_blockers([self.index[key] for key in ids], operation)
        blocked = bool(blockers or any(d["missing"] for d in definitions))
        owner = _owner(self.instance)
        ref = self.store.create(owner, plan)
        info = _summary(self.store.load(ref, owner))
        if blocked:
            info.pop("next_action", None)
            info["comparison_blockers"] = blockers
            info["guidance"] = (
                "声明缺项或口径冲突，不能确认完整结果或差额。请停止并说明缺口。仅在确需分别查看原始观测时显式推进计划。"
            )
        return {
            **info,
            "definitions": definitions,
            **month_info,
            "budget": {
                "expected_points": expected,
                "planned_reads": len(shards),
                "max_retained_bytes": 16 << 20,
                "short_eligible": not blocked and len(shards) <= 8 and expected <= 4096,
                "max_shards_per_advance": 32,
                "max_seconds_per_advance": self.runtime().max_seconds,
            },
            "source_accessed": False,
            "window": [plan["start"], plan["end"]],
            "shards": shards,
        }

    def check(self, plan, *, historical=False):
        validator = grant_valid.get()
        if validator and not validator():
            raise ValueError("analysis_authorization_changed")
        if plan["bindings"] != self.bindings(plan["ids"]):
            raise ValueError("analysis_binding_changed")
        if plan["formula"] not in (
            {MONTH_FORMULA} if "baseline_window" in plan else REPLAY_FORMULAS
        ):
            raise ValueError("analysis_formula_unsupported")
        if not historical and plan["formula"] != _current_formula(plan):
            raise ValueError("analysis_replan_required")

    async def read(self, job, seq):
        plan = job["plan"]
        key, window = plan["shards"][seq]
        s = self.index[key]
        owner = job["owner"]
        mode = plan["cache_mode"]
        args = self.source_arguments(s, window, mode)
        checksum = fingerprint(
            [
                plan["formula"],
                owner,
                plan["bindings"][plan["ids"].index(key)],
                s.arguments_for(window),
            ]
        )
        page = None
        if mode != "bypass" and s.cache_seconds:
            page = self.store.cached(
                owner, checksum, writer=job["ref"], refresh=mode == "refresh"
            )
        hit = page is not None
        if not hit:
            response = await invoke_registered(self.runtime, s.tool, args)
            if getattr(response, "isError", False):
                raise ValueError("analysis_source_failed")
            packet = response_value(response)
            page = _page(s, packet, window)
        self.check(plan)
        page.update(
            id=key,
            cache_hit=hit,
            arguments_sha256=fingerprint(args),
            delivery_request=identifier(current_trace().get("request_id")),
        )
        cacheable = (
            not hit
            and mode != "bypass"
            and s.cache_seconds
            and page["status"] == "ok"
            and not page["gaps"]
            and page["unit"] in (None, s.unit)
            and cacheable_samples(s, page)
        )
        return self.store.append(
            job["ref"],
            seq,
            page,
            checksum if cacheable else None,
            s.cache_seconds,
            seq + 1 == len(plan["shards"]),
        )

    async def advance(self, job, action, limit):
        ref, owner = job["ref"], job["owner"]
        async with self.lanes:
            with self.store.lease(ref) as acquired:
                if not acquired:
                    return self.store.load(ref, owner)
                job = self.store.load(ref, owner)
                if job["state"] == "running":
                    self.store.mark(ref, "interrupted", "analysis_outcome_unknown")
                    job = self.store.load(ref, owner)
                if job["state"] == "interrupted" and action != "retry":
                    return job
                if job["state"] not in {"queued", "paused", "interrupted"}:
                    return job
                for seq in range(
                    job["completed"],
                    min(job["completed"] + limit, len(job["plan"]["shards"])),
                ):
                    checkpoint()
                    self.check(job["plan"])
                    if not self.store.mark(ref, "running"):
                        break
                    try:
                        if not await self.read(job, seq):
                            break
                    except SourceError as exc:
                        # The platform rechecks grants before returning a child response.
                        if exc.reason == "authorization_view_changed":
                            self.store.mark(ref, "failed", "analysis_authorization_changed")
                        else:
                            self.store.mark(ref, "interrupted", "analysis_outcome_unknown")
                        raise
                    except asyncio.CancelledError:
                        self.store.mark(ref, "interrupted", "analysis_outcome_unknown")
                        raise
                    except ValueError as exc:
                        reason = str(exc)
                        self.store.mark(
                            ref,
                            "failed",
                            (
                                reason
                                if reason.startswith("analysis_") and identifier(reason)
                                else "analysis_input_invalid"
                            ),
                        )
                        break
                    except Exception:
                        self.store.mark(ref, "interrupted", "analysis_outcome_unknown")
                        break
        return self.store.load(ref, owner)

    async def worker(self, job, limit, grant, principal, validator, trace, runtime):
        from .diagnostics import use_trace
        from .platform_execution import dispatch

        engine = self
        ref = job["ref"]

        class Batch:
            async def call_tool(self, name, arguments):
                advanced = await engine.advance(job, "advance", limit)
                return as_result(result("ok", _summary(advanced)))

        try:
            with (
                access_scope(grant, principal=principal, validate=validator),
                use_trace(*trace),
            ):
                for _ in range(len(job["plan"]["shards"])):
                    if self.runtime() is not runtime:
                        return
                    before = job["completed"]
                    response = await dispatch(
                        Batch(), runtime, self.runtime, "run_series_plan", {}, {}
                    )
                    job = self.store.load(ref, job["owner"])
                    if (
                        response_value(response)["status"] != "ok"
                        or job["state"] != "paused"
                        or job["completed"] <= before
                    ):
                        return
                    await asyncio.sleep(0)
        except ValueError as exc:
            if str(exc) in {
                "analysis_authorization_changed",
                "analysis_binding_changed",
            }:
                self.store.mark(ref, "failed", str(exc))
        except Exception as exc:
            logging.getLogger(__name__).warning(
                "Series worker stopped (%s)", type(exc).__name__
            )
        finally:
            self.tasks.pop(ref, None)

    def evidence(self, ref, seq, offset, limit):
        if (
            not 0 <= seq < MAX_WINDOWS
            or not 0 <= offset <= MAX_POINTS
            or not 1 <= limit <= 500
        ):
            raise ValueError("analysis_invalid_page")
        owner = _owner(self.instance)
        job = self.store.load(ref, owner)
        self.check(job["plan"], historical=True)
        page = self.store.page(ref, owner, seq)
        if (
            seq >= len(job["plan"]["shards"])
            or [page["id"], page["window"]] != job["plan"]["shards"][seq]
        ):
            raise ValueError("analysis_checksum_failed")
        rows = page.pop("rows")
        return {
            "formula": job["plan"]["formula"],
            "shard": seq,
            "offset": offset,
            "rows": rows[offset : offset + limit],
            "columns": ["time", "value"],
            "input_sha256": fingerprint(rows),
            "next_offset": offset + limit if len(rows) > offset + limit else None,
            "shard_count": job["completed"],
            "planned_shards": len(job["plan"]["shards"]),
            "plan_state": job["state"],
            "evidence_scope": "retained_shard_only",
            "expires_at": job["expires"],
            "evidence": page,
        }

    def historical_status(self, job):
        plan = job["plan"]
        if job["state"] in {"succeeded", "cancelled"}:
            return result("ok", _summary(job))
        unknown = job["state"] in {"running", "interrupted"}
        info = _summary(job, recovery="none" if unknown else "new_task")
        if unknown:
            reason = "analysis_outcome_unknown"
            message = "旧版请求可能仍在执行或结果未知。先核实原请求，禁止自动重取。"
        else:
            reason = "analysis_replan_required"
            message = "旧公式计划只读。请按新版公式重新预检，新计划不续用旧分片。"
            info["next_action"] = {
                "tool": "prepare_series_plan",
                "arguments": {
                    "series_ids": plan["ids"],
                    "start_time": plan["start"],
                    "end_time": plan["end"],
                    "operation": plan["operation"],
                    "group_seconds": plan["group_seconds"],
                    "cache_mode": plan["cache_mode"],
                    "expected_catalog_revision": self.catalog_revision(),
                    "execute_short": False,
                },
            }
        return result("partial", info, gaps=[gap(reason, message)])

    async def run(self, ref, action, limit):
        if not 1 <= limit <= 32 or len(ref) != 32:
            raise ValueError("analysis_invalid_request")
        owner = _owner(self.instance)
        job = self.store.load(ref, owner)
        plan = job["plan"]
        historical = plan["formula"] != _current_formula(plan)
        if action != "cancel":
            self.check(plan, historical=historical)
            if job["state"] == "running" and (historical or action == "status"):
                # Only an abandoned lease permits classifying a request as interrupted.
                with self.store.lease(ref) as acquired:
                    if acquired:
                        job = self.store.load(ref, owner)
                        if job["state"] == "running":
                            self.store.mark(
                                ref, "interrupted", "analysis_outcome_unknown"
                            )
                            job = self.store.load(ref, owner)
            if historical and action != "replay":
                return self.historical_status(job)
        if action == "replay" and job["state"] != "succeeded":
            raise ValueError("analysis_not_complete")
        if action == "background" and job["state"] != "interrupted":
            if job["state"] in {"queued", "paused"} and ref not in self.tasks:
                if len(self.tasks) >= 16:
                    raise ValueError("analysis_queue_full")
                from .diagnostics import capture_caller

                self.tasks[ref] = asyncio.create_task(
                    self.worker(
                        job,
                        limit,
                        current_grant.get(),
                        current_principal.get(),
                        grant_valid.get(),
                        capture_caller(),
                        self.runtime(),
                    ),
                    context=contextvars.Context(),
                )
            return result(
                "ok",
                {
                    **_summary(job),
                    "scheduled": ref in self.tasks,
                    "next_action": _action(ref, "status"),
                },
            )
        if action == "cancel":
            self.store.mark(ref, "cancelled")
            job = self.store.load(ref, owner)
        elif action in ("advance", "retry"):
            job = await self.advance(job, action, limit)
        info = _summary(job)
        if job["state"] == "interrupted":
            info["scheduled"] = False
        elif ref in self.tasks:
            info["scheduled"] = True
            info["next_action"] = _action(ref, "status")
        if job["state"] != "succeeded" or action in ("status", "cancel"):
            reason = job["reason"]
            message = (
                "授权已变更，本次分片未写入。请重新核对授权范围并新建计划。"
                if reason == "analysis_authorization_changed"
                else "读取未完成。结果未知时仅允许显式重试。"
            )
            return result(
                "partial" if reason else "ok",
                info,
                gaps=[gap(reason, message)] if reason else [],
            )
        if action == "replay":
            info.pop("next_action", None)
        pages = self.store.pages(ref, owner)
        if [[p["id"], p["window"]] for p in pages] != plan["shards"]:
            raise ValueError("analysis_checksum_failed")
        definitions = [self.index[key] for key in plan["ids"]]
        if "baseline_window" in plan:
            data = await asyncio.to_thread(calculate_months, plan, definitions, pages)
            info = {"monthly_summary": monthly_summary(data), **info}
        else:
            groups = [[p for p in pages if p["id"] == key] for key in plan["ids"]]
            data = await asyncio.to_thread(
                calculate,
                definitions,
                plan["start"],
                plan["end"],
                plan["operation"],
                plan["group_seconds"],
                groups,
                formula=plan["formula"],
            )
        self.check(plan, historical=historical)
        evidence = {
            "bindings": plan["bindings"],
            "definitions": [
                self.index[k].model_dump(exclude={"arguments", "filters"})
                for k in plan["ids"]
            ],
            "result_sha256": fingerprint(data),
            "shards": [
                {k: v for k, v in p.items() if k != "rows"}
                | {"input_sha256": fingerprint(p["rows"])}
                for p in pages
            ],
            "replay": action == "replay",
            "formula": plan["formula"],
        }
        # Public scope is separate from the frozen numerical result digest.
        info["result_scope"] = {
            "inputs": [{"id": k, "metric": self.index[k].metric} for k in plan["ids"]],
            "energy_requested": plan["operation"] == "energy",
            "comparison_requested": len(plan["ids"]) == 2,
            "guidance": (
                "仅引用列出的输入与已计算字段。未读取的来源不能推断，上报量须有独立上报来源。"
                + (
                    "当前未核算电量，如需折算须用 energy，不能将均值或峰值当作电量。"
                    if plan["operation"] != "energy"
                    else ""
                )
                + ("本计划未计算跨源差额。" if len(plan["ids"]) == 1 else "")
            ),
        }
        scope = info["result_scope"]
        directions = difference_directions(data, scope["inputs"])
        if directions:
            scope["difference_directions"] = directions
            scope[
                "guidance"
            ] += "差额按问题中的被减数和减数选取方向。原 comparison 按输入顺序左减右，百分比不能直接反号。"
        verified = (
            all(s["quality"]["status"] == "verified" for s in data["series"])
            and not data.get("comparison", {}).get("blockers")
            and not data.get("daily_period_change", {}).get("blockers")
        )
        notes = _series_semantic_notes(definitions)
        prov = {"analysis": evidence, "catalog_revision": self.catalog_revision()}
        if notes:
            prov["semantic_notes"] = notes
        return result(
            "ok" if verified else "partial",
            {**info, **data},
            provenance=prov,
            gaps=(
                []
                if verified
                else [
                    gap(
                        "analysis_unverified",
                        "只报告已核实的观测范围与缺口。禁止将缺失值填零、将部分贡献作为完整总量或自行计算已阻止的差额。",
                    )
                ]
            ),
        )


def register_series_tools(
    mcp, *, path, root, instance, gateway, runtime, snapshot, annotations
):
    engine = Analysis(path, root, instance, gateway, runtime, snapshot)
    mcp.series_store = engine.store

    @mcp.tool(annotations=annotations)
    async def discover_series_sources(
        query: str = "",
        operation: OP = "summary",
        start_time: str | None = None,
        end_time: str | None = None,
        offset: int = 0,
        limit: int = 20,
        expected_catalog_revision: str | None = None,
    ) -> Result:
        """按对象原码、统一标识、别名或指标发现当前授权的时序定义、来源、口径冲突与有效期。时间按请求时区左闭右开，北京时间用 +08:00，整月结束于下一月首日零点。检索多个指标请只传共同对象名，避免把计算要求当关键词。空格分隔多个关键词时要求全部命中。无结果时缩短关键词或留空，不读源，声明不证明实际覆盖。翻页与预检传回 catalog_revision 作为 expected_catalog_revision，修订变化后从首页重新发现。"""
        try:
            discovered = engine.discover(
                query,
                operation,
                start_time,
                end_time,
                offset,
                limit,
                expected_catalog_revision,
            )
            prov = {"catalog_revision": discovered.get("catalog_revision")}
            return as_result(result("ok", discovered, provenance=prov))
        except (OSError, sqlite3.Error):
            return _failure(ValueError("analysis_storage_unavailable"))
        except ValueError as exc:
            return _failure(exc)

    @mcp.tool(annotations=annotations)
    async def prepare_monthly_comparison(
        power_series_id: str,
        baseline_month: str,
        target_month: str,
        reported_series_id: str | None = None,
        period_hours: int = 1,
        expected_catalog_revision: str | None = None,
    ) -> Result:
        """比较两个自然月（含跨年）的负荷峰值、均值、折算电量和每日分时均值变化。必须先调用 discover_series_sources，query 仅传对象名即可同时获取功率和上报电量标识。禁止构造标识。月份用 YYYY-MM，北京时间。需上报量及折算减上报差额时传 reported_series_id，仅在目标月读上报。period_hours 传每个时段的小时数，如半日 12、每六小时 6，须整除 24。仅预检，按计划推进后返回 baseline 基准、目标月 series、comparison 及 daily_period_change。"""
        try:
            if (
                expected_catalog_revision is not None
                and engine.catalog_revision() != expected_catalog_revision
            ):
                raise ValueError("analysis_catalog_changed")
            ids = [power_series_id]
            if reported_series_id is not None:
                ids.append(reported_series_id)
            prepared = engine.prepare(
                ids,
                *month_window(target_month),
                "energy",
                None,
                "use",
                baseline=month_window(baseline_month),
                period_hours=period_hours,
            )
            return as_result(result("ok", prepared))
        except (OSError, sqlite3.Error):
            return _failure(ValueError("analysis_storage_unavailable"))
        except ValueError as exc:
            return _failure(exc)

    @mcp.tool(annotations=annotations)
    async def prepare_series_plan(
        series_ids: list[str],
        start_time: str,
        end_time: str,
        operation: OP = "summary",
        group_seconds: int | None = None,
        cache_mode: Literal["use", "refresh", "bypass"] = "use",
        expected_catalog_revision: str | None = None,
        execute_short: bool = False,
    ) -> Result:
        """从 discover_series_sources 选一或两个不同定义。时间带时区且左闭右开。summary 比较均值，peak 比较峰值并返回首次峰值时间，energy 仅按已核准区间均值或区间电量折算 MWh。双月对比使用 prepare_monthly_comparison。其余不同时间窗分别建计划。group_seconds 从窗口起点连续分组，必须对齐全部来源的采样间隔，省略时按整个窗口统计。每条时序同时返回 min、max、mean 和分组。默认只预检。显式 execute_short 仅在声明齐全、可比且不超过 8 片、4096 点时直接执行，否则返回计划。新窗口或重取请重新准备。"""
        try:
            if (
                expected_catalog_revision is not None
                and engine.catalog_revision() != expected_catalog_revision
            ):
                raise ValueError("analysis_catalog_changed")
            prepared = engine.prepare(
                series_ids, start_time, end_time, operation, group_seconds, cache_mode
            )
            if execute_short and prepared["budget"]["short_eligible"]:
                ref = prepared["plan_ref"]
                retain_recovery(ref, _action(ref, "status"))
                packet = await engine.run(ref, "advance", 8)
                packet["data"]["budget"] = prepared["budget"]
                return as_result(packet)
            notes = _series_semantic_notes([engine.index[sid] for sid in series_ids if sid in engine.index])
            prov = {"catalog_revision": engine.catalog_revision()}
            if notes:
                prov["semantic_notes"] = notes
            return as_result(result("ok", prepared, provenance=prov))
        except (OSError, sqlite3.Error):
            return _failure(ValueError("analysis_storage_unavailable"))
        except ValueError as exc:
            return _failure(exc)

    @mcp.tool(annotations=annotations)
    async def read_series_evidence(
        plan_ref: str, shard: int, offset: int = 0, limit: int = 100
    ) -> Result:
        """按零起始分片号查回留存的时间与数值、来源证据和摘要。缺测不补零，不重新取数。"""
        try:
            return as_result(
                result("ok", engine.evidence(plan_ref, shard, offset, limit))
            )
        except (OSError, sqlite3.Error):
            return _failure(ValueError("analysis_storage_unavailable"))
        except ValueError as exc:
            return _failure(exc)

    @mcp.tool(annotations=annotations)
    async def run_series_plan(
        plan_ref: str,
        action: Literal[
            "advance", "background", "retry", "status", "cancel", "replay"
        ] = "advance",
        max_shards: int = 8,
    ) -> Result:
        """按计划推进分片，background 后台分批执行，status 查回，cancel 停止后续读取，结果未知须先核对再显式 retry。replay 按原公式和留存输入复算。旧版计划只读，可查询状态、证据或取消，未完成时按提示重新预检。比较方向为左减右。"""
        try:
            return as_result(await engine.run(plan_ref, action, max_shards))
        except (OSError, sqlite3.Error):
            return _failure(ValueError("analysis_storage_unavailable"))
        except ValueError as exc:
            return _failure(exc)
