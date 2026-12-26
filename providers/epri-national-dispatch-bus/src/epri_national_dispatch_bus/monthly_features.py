"""One closed calendar month of source features. Never infer bucket duration."""

import calendar
from datetime import date, datetime
import json
import math
import os
import re

from .daily_features import ZONE
from .directory_projection import object_code
from .source import BridgeError

ROUTES = {
    "0101": ("PwrgridCalConMeas", "11032001"),
    "0111": ("PlantCalConMeas", "30022001"),
    "0112": ("SubstationCalConMeas", "00002001"),
    "0401": ("SectionCalConMeas", "00002001"),
    "1101": ("GeneratorCalDevMeasure", "00002001"),
    "1201": ("AclineCalDevMeasure", "00002001"),
    "1312": ("TransformerWindCalDevMeasure", "00002001"),
    "1301": ("BusbarCalDevMeasure", "00002202"),
}


def request(object_id, metric_id, data_source_id, month, station_id=None):
    code = object_code(object_id)
    if (
        code not in ROUTES
        or metric_id != ROUTES[code][1]
        or object_code(data_source_id) != "0021"
    ):
        raise ValueError("需使用匹配的国调对象、指标和数据源编码")
    if code == "1201":
        if object_code(station_id) not in {"0111", "0112", "0113"}:
            raise ValueError("交流线路须指定厂站端编码")
    elif station_id is not None:
        raise ValueError("仅线路接受厂站端编码")
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
        raise ValueError("月份格式为 YYYY-MM")
    first = date.fromisoformat(month + "-01")
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    if last >= datetime.now(ZONE).date():
        raise ValueError("仅允许已结束的北京时间自然月")
    method = ROUTES[code][0]
    service = (
        "CalculateConMeasHis" if method.endswith("ConMeas") else "CalculateDevMeasHis"
    )
    return dict(
        service="dcloud.bigdata.measure." + service,
        method=method,
        params=dict(
            ids=[dict(sgDevId=object_id, sgStId=station_id or "")],
            measType=metric_id,
            dataSourceId=data_source_id,
            dataType=0,
            startTime=f"{first} 00:00:00",
            endTime=f"{last} 23:59:59",
        ),
    )


def _timestamp(value, month, allow_date=False):
    if not isinstance(value, str) or not value.startswith(month + "-"):
        raise ValueError
    if allow_date and len(value) == 10:
        return date.fromisoformat(value).isoformat()
    return datetime.strptime(value, "%Y-%m-%d %H:%M:%S").isoformat(sep=" ")


def _rows(result, params):
    if not isinstance(result, dict) or len(result) > 1:
        raise ValueError
    if not result:
        return []
    key, values = next(iter(result.items()))
    expected = params["ids"][0]
    identity = json.loads(key)
    if (
        not isinstance(identity, dict)
        or identity.get("sgDevId") != expected["sgDevId"]
        or (identity.get("sgStId") or "") != expected["sgStId"]
    ):
        raise ValueError
    if not isinstance(values, list) or len(values) > 31:
        raise ValueError
    month = params["startTime"][:7]
    rows = {}
    for row in values:
        if not isinstance(row, dict):
            raise ValueError
        for field, expected_value in (
            ("sgDevId", expected["sgDevId"]),
            ("sgStId", expected["sgStId"]),
            ("st_id", expected["sgStId"]),
            ("dataSourceId", params["dataSourceId"]),
            ("measType", params["measType"]),
            ("meas_type", params["measType"]),
            ("datasource_id", params["dataSourceId"]),
        ):
            if field in row and row[field] != expected_value:
                raise ValueError
        stamp = _timestamp(row["create_time"], month, True)
        if stamp[:10] in rows:
            raise ValueError
        clean = dict(create_time=stamp)
        for field in ("max_value_time", "min_value_time"):
            clean[field] = _timestamp(row[field], month)
        fields = ["average", "max_value", "min_value"]
        if params["measType"] != "00002202":
            fields.append("integral_power")
        for field in fields:
            if isinstance(row[field], bool) or not math.isfinite(float(row[field])):
                raise ValueError
            clean[field] = float(row[field])
        rows[stamp[:10]] = clean
    return [rows[d] for d in sorted(rows)]


def query(bus, **arguments):
    req = request(**arguments)
    if (
        req["service"] == "dcloud.bigdata.measure.CalculateConMeasHis"
        and os.getenv("NATIONAL_CON_FEATURE_ACCESS_DENIED") == "1"
    ):
        raise BridgeError("source_container_feature_disabled")
    envelope = bus.call(req, 10)
    if envelope.get("success") is not True:
        if envelope.get("error") == "feature_access_denied":
            raise BridgeError("source_feature_access_denied", source_code="4005")
        raise BridgeError("source_feature_proxy_error")
    try:
        body = envelope["body"]
        packet = json.loads(body) if isinstance(body, str) else body
        if not isinstance(packet, dict) or str(packet.get("code")) != "200":
            raise BridgeError("source_feature_service_error")
        rows = _rows(packet["result"], req["params"])
    except (KeyError, ValueError, TypeError, OverflowError) as exc:
        raise BridgeError("source_feature_invalid_response") from exc
    return dict(
        state="succeeded",
        binding=arguments,
        method=req["method"],
        rows=rows,
        timezone="Asia/Shanghai",
        origin="source_precomputed",
        bucket_duration_verified=False,
        month_coverage_verified=False,
        binding_basis="requested_source_and_metric",
        business_quality_verified=False,
        extrema_semantics="source_reported_only",
        automatic_minute_fallback=False,
        gaps=[]
        if rows
        else [
            dict(
                reason="feature_window_empty",
                message="指定对象、来源和月份无特征记录，不自动补查。",
            )
        ],
    )
