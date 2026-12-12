"""Trusted series definitions, half-open windows and deterministic reconciliation."""

from datetime import timedelta
from decimal import Context, Decimal, InvalidOperation, ROUND_HALF_EVEN, localcontext
from typing import Literal

from pydantic import Field, StrictBool, model_validator

from .contracts import StrictModel, parse_time, validate_window
from .evidence_scope import reconciliation_scope

LEGACY_FORMULA = "gateway-series/1"
FORMULA = "gateway-series/2"
REPLAY_FORMULAS = frozenset((LEGACY_FORMULA, FORMULA))
MAX_POINTS = 100_000
MAX_WINDOWS = 512
POWER = {"W": "0.000001", "kW": "0.001", "MW": "1", "GW": "1000"}
ENERGY = {unit + "h": factor for unit, factor in POWER.items()}


def known(value):
    return bool(
        value
        and value.strip().casefold()
        not in {"", "unknown", "unverified", "?", "未知", "待核"}
    )


class Series(StrictModel):
    """One operator-approved object binding. Caller arguments cannot override this."""

    id: str = Field(pattern=r"^[a-zA-Z0-9_.-]{1,96}$")
    provider: str
    tool: str
    arguments: dict
    metric: str
    quantity: str | None = None
    aliases: list[str] = Field(default_factory=list)
    object_id: str
    canonical_id: str | None = None
    scope: str
    direction: str
    revision: str
    approved: StrictBool = False
    evidence: str | None = None
    unit: str
    sampling: Literal["instant", "interval_mean", "interval_total", "unknown"]
    seconds: int = Field(strict=True, ge=1, le=86400)
    valid_from: str
    valid_to: str
    chunk_seconds: int = Field(default=86400, strict=True, ge=1, le=604800)
    start_arg: str = "start_time"
    end_arg: str = "end_time"
    rows_field: str = "points"
    time_field: str = "time"
    value_field: str = "value"
    object_field: str | None = None
    filters: dict[str, str | int | bool] = Field(default_factory=dict)
    valid_field: str = "valid"
    unit_field: str = "unit"
    cache_seconds: int = Field(default=0, strict=True, ge=0, le=86400)

    @model_validator(mode="after")
    def check(self):
        validate_window(self.valid_from, self.valid_to)
        if self.chunk_seconds % self.seconds or self.start_arg == self.end_arg:
            raise ValueError("时间参数或分片步长不合法")
        if {self.start_arg, self.end_arg} & self.arguments.keys():
            raise ValueError("固定参数不能覆盖时间范围")
        if not all(
            map(
                known,
                [self.provider, self.tool, self.metric, self.object_id, self.revision],
            )
        ):
            raise ValueError("来源、工具、指标、对象及版本必须明确")
        ref = self.arguments.get("metric_ref", {})
        obj = ref.get("object_ref", {}) if isinstance(ref, dict) else {}
        bound = [self.arguments.get("object_id"), self.filters.get(self.object_field)]
        if isinstance(obj, dict):
            bound.append(obj.get("object_id"))
        if any(value is not None and str(value) != self.object_id for value in bound):
            raise ValueError("固定对象原码与声明不一致")
        if self.approved and not known(self.evidence):
            raise ValueError("已审核声明必须提供依据")
        return self

    def semantic_gaps(self, operation):
        missing = [
            key
            for key in ("unit", "scope", "direction", "sampling", "canonical_id")
            if not known(getattr(self, key))
        ]
        if self.quantity is not None and not known(self.quantity):
            missing.append("quantity")
        if not self.approved:
            missing.append("approval")
        if operation == "energy" and self.energy_ratio() is None:
            missing.append("energy_rule")
        return missing

    def energy_ratio(self):
        if self.sampling == "interval_mean" and self.unit in POWER:
            return Decimal(POWER[self.unit]) * self.seconds, 3600
        if self.sampling == "interval_total" and self.unit in ENERGY:
            return Decimal(ENERGY[self.unit]), 1
        return None

    def arguments_for(self, window):
        return {**self.arguments, self.start_arg: window[0], self.end_arg: window[1]}


def plan_windows(series, start, end):
    start, end = validate_window(start, end)
    first, last = validate_window(series.valid_from, series.valid_to)
    step = timedelta(seconds=series.seconds)
    if start < first or end > last:
        raise ValueError("窗口超出声明有效期")
    if (start - first) % step or (end - start) % step:
        raise ValueError("窗口必须与采样边界对齐")
    chunk = timedelta(seconds=series.chunk_seconds)
    if (end - start) // step > MAX_POINTS or end - start > MAX_WINDOWS * chunk:
        raise ValueError("超出点数或分片上限，请缩短窗口")
    windows = []
    while start < end:
        stop = min(start + chunk, end)
        windows.append([start.isoformat(), stop.isoformat()])
        start = stop
    return windows


def _number(value):
    if (
        isinstance(value, bool)
        or not isinstance(value, (int, float, str))
        or len(str(value)) > 64
    ):
        return None
    try:
        number = Decimal(str(value))
        if (
            number.is_finite()
            and -30 <= number.as_tuple().exponent <= 30
            and number.adjusted() <= 30
        ):
            return number
    except InvalidOperation:
        pass
    return None


def _text(value):
    return None if value is None else format(value.normalize(), "f")


def _summary(values):
    if not values:
        return {"count": 0, "min": None, "max": None, "mean": None}
    return {
        "count": len(values),
        "min": _text(min(values)),
        "max": _text(max(values)),
        "mean": _text(sum(values) / len(values)),
    }


def cacheable_samples(series, page):
    start, end = validate_window(*page["window"])
    step = timedelta(seconds=series.seconds)
    rows = page["rows"]
    if len(rows) != (end - start) // step:
        return False
    seen = set()
    for stamp, value in rows:
        try:
            t = parse_time(stamp) if isinstance(stamp, str) else None
        except (ValueError, OverflowError):
            return False
        if (
            not t
            or not start <= t < end
            or (t - start) % step
            or t in seen
            or _number(value) is None
        ):
            return False
        seen.add(t)
    return True


def _measure(series, pages, start, end, operation, group_seconds, formula):
    step = timedelta(seconds=series.seconds)
    expected = (end - start) // step
    slots = {}
    duplicates = invalid = 0
    missing = []
    issues = series.semantic_gaps(operation)
    if any(p.get("unit") not in (None, series.unit) for p in pages):
        issues.append("unit_conflict")
    warning = any(p["status"] != "ok" or p.get("gaps") for p in pages)
    for page in pages:
        lower, upper = (
            validate_window(*page["window"]) if "window" in page else (start, end)
        )
        for stamp, value in page["rows"]:
            try:
                t = parse_time(stamp) if isinstance(stamp, str) else None
            except (ValueError, OverflowError):
                t = None
            if (
                not t
                or not lower <= t < upper
                or not start <= t < end
                or (t - start) % step
            ):
                invalid += 1
                continue
            i = (t - start) // step
            if i in slots:
                duplicates += 1
                slots[i] = None
            else:
                slots[i] = _number(value)
                if slots[i] is None:
                    invalid += 1

    def at(i):
        return (start + step * i).isoformat()

    values = []
    for i in range(expected):
        if slots.get(i) is None:
            if missing and missing[-1][1] == i:
                missing[-1][1] += 1
            else:
                missing.append([i, i + 1])
        else:
            values.append(slots[i])
    quality = reconciliation_scope(
        retained_inputs=True,
        row_identity=not duplicates and not invalid,
        coverage=not missing and not warning,
        semantics=not issues,
    )
    ratio = series.energy_ratio() if operation == "energy" and not issues else None

    def contribution(samples):
        if ratio is None or not samples:
            return None
        # Divide last so a repeating interval fraction cannot create a false delta.
        numerator, denominator = ratio
        if formula == LEGACY_FORMULA:
            # Historical plans rounded the per-interval factor before summing.
            return _text(sum(samples) * (numerator / denominator))
        return _text(sum(samples) * numerator / denominator)

    stride = group_seconds // series.seconds
    groups = []
    for i in range(0, expected, stride):
        stop = min(expected, i + stride)
        part = [slots[j] for j in range(i, stop) if slots.get(j) is not None]
        groups.append(
            {
                "start": at(i),
                "end": at(stop),
                "expected": stop - i,
                "covered_total": contribution(part),
                **_summary(part),
            }
        )
    peak = max(values, default=None)
    return {
        "id": series.id,
        "expected": expected,
        "valid": len(values),
        "invalid": invalid,
        "duplicates": duplicates,
        "missing": [[at(a), at(b)] for a, b in missing],
        "semantic_gaps": issues,
        "source_warning": warning,
        "quality": quality,
        "covered_total": contribution(values),
        "unit": series.unit,
        "groups": groups,
        "peak_time": (
            at(min(i for i, v in slots.items() if v == peak))
            if peak is not None
            else None
        ),
        **_summary(values),
    }


def _delta(a, b):
    left, right = Decimal(a), Decimal(b)
    difference = left - right
    return {
        "difference": _text(difference),
        "percentage": _text(round(100 * difference / abs(right), 6)) if right else None,
    }


def difference_directions(data, inputs):
    """Label both signs of a verified difference. Percentages are not reversible."""
    comparison = data.get("comparison") or {}
    rows = data.get("series") or []
    field = comparison.get("field")
    if (
        comparison.get("order") != "left_minus_right"
        or comparison.get("blockers")
        or comparison.get("difference") is None
        or field not in ("covered_total", "mean", "max")
        or len(rows) != 2
        or len(inputs) != 2
        or any(
            not r.get("id")
            or r["id"] != item.get("id")
            or r.get(field) is None
            or r.get("quality", {}).get("status") != "verified"
            for r, item in zip(rows, inputs)
        )
    ):
        return None
    left, right = [
        {"id": r["id"], "metric": item["metric"], "value": r[field]}
        for r, item in zip(rows, inputs)
    ]
    delta = Decimal(comparison["difference"])
    return {
        "field": field,
        "unit": data.get("total_unit") if field == "covered_total" else rows[0]["unit"],
        "left": left,
        "right": right,
        "left_minus_right": comparison["difference"],
        "right_minus_left": format(delta.copy_negate(), "f") if delta else "0",
    }


def comparison_blockers(series, operation):
    """Static comparison rules shared by preflight and calculation."""
    if len(series) != 2:
        return []
    a, b = series
    keys = ["canonical_id", "scope", "direction"]
    if operation in {"summary", "peak"}:
        keys.extend(["unit", "sampling", "seconds", "metric"])
    conflicts = [key for key in keys if getattr(a, key) != getattr(b, key)]
    if (a.provider, a.tool, a.arguments, a.filters, a.value_field) == (
        b.provider,
        b.tool,
        b.arguments,
        b.filters,
        b.value_field,
    ):
        conflicts.append("same_input")
    if (a.quantity or a.metric) != (b.quantity or b.metric):
        conflicts.append("quantity")
    return conflicts


def calculate(series, start, end, operation, group_seconds, inputs, *, formula=FORMULA):
    if formula not in REPLAY_FORMULAS:
        raise ValueError("analysis_formula_unsupported")
    start, end = validate_window(start, end)
    if not 1 <= len(series) <= 2 or len(series) != len(inputs):
        raise ValueError("选择一条时序或一对可比较时序")
    if (
        operation not in {"summary", "energy", "peak"}
        or group_seconds <= 0
        or any(group_seconds % s.seconds for s in series)
    ):
        raise ValueError("统计分组必须与所有来源的采样间隔对齐")
    if end - start > timedelta(seconds=group_seconds) * 2048:
        raise ValueError("分组过多，请增大分组时长")
    with localcontext(Context(prec=96, rounding=ROUND_HALF_EVEN)):
        rows = [
            _measure(s, pages, start, end, operation, group_seconds, formula)
            for s, pages in zip(series, inputs)
        ]
        output = {
            "formula": formula,
            "operation": operation,
            "series": rows,
            "window": [start.isoformat(), end.isoformat()],
            "total_unit": "MWh" if operation == "energy" else None,
        }
        if len(rows) == 2:
            conflicts = comparison_blockers(series, operation)
            if any(r["quality"]["status"] != "verified" for r in rows):
                conflicts.append("unverified_input")
            field = {"summary": "mean", "peak": "max", "energy": "covered_total"}[
                operation
            ]
            comparison = {
                "field": field,
                "order": "left_minus_right",
                "blockers": conflicts,
                "difference": None,
                "percentage": None,
                "groups": [],
            }
            if not conflicts:
                comparison.update(_delta(rows[0][field], rows[1][field]))
                comparison["groups"] = [
                    {
                        "start": lhs["start"],
                        "end": lhs["end"],
                        **_delta(lhs[field], rhs[field]),
                    }
                    for lhs, rhs in zip(
                        rows[0]["groups"], rows[1]["groups"], strict=True
                    )
                ]
            output["comparison"] = comparison
        return output
