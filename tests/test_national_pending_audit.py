import asyncio
from datetime import date, datetime
from unittest.mock import AsyncMock

import pytest

from scripts import audit_national_pending as audit
from scripts import validate_national_pending as records


def page(row):
    return dict(rows=[row], codes=[{}], reported_count=1, next_page=None)


@pytest.mark.parametrize(
    "value,state",
    [(None, "rpc_empty"), (1, "equal"), (1.00004, "within_5e_5"), (2, "different")],
)
def test_same_source_and_minute_required(monkeypatch, value, state):
    stamp = int(datetime.fromisoformat("2026-12-01T12:00:00+08:00").timestamp() * 1000)
    oid = "0101000000"
    row = dict(
        ID=oid,
        MEAS_TYPE="51032001",
        DATASOURCE_ID="src",
        CREATE_TIME=stamp,
        **{f"V{i:02}": 1 for i in range(6)},
    )
    pages = iter([page(row), page({"ID": oid}), page(row)])
    monkeypatch.setattr(audit, "query_sql", lambda *a, **kw: next(pages))

    def call(request, timeout):
        assert request["params"]["dataSourceId"] == "src"
        points = (
            []
            if value is None
            else [dict(time=stamp + i * 60000, value=value, isNull=1) for i in range(6)]
        )
        return dict(success=True, body=dict(code=200, result={oid: points}))

    result = audit.compare(call, "PwrgridConMeasure", "0101", "51032001", "2026-12-01")
    assert result["state"] == state and oid not in str(result)


def test_daily_version_preserved(monkeypatch):
    row = dict(
        ID="0021000000",
        DATA_DATE="2026-12-15",
        DATA_VERSION=3,
        MEAS_TYPE="1001",
        MIN_VALUE=None,
        MAX_VALUE=0,
        INTEGRAL_POWER="",
    )
    read = AsyncMock(side_effect=[[row], [row]])
    monkeypatch.setattr(records, "read", read)
    result = asyncio.run(records.check_daily_stat(None, "00001001", date(2026, 12, 15)))
    assert result == dict(state="daily_fact_only", numeric=1, slots=3)
    assert read.call_args.args[3]["DATA_VERSION"] == 3


def test_wrong_parent_does_not_confirm_line_end(monkeypatch):
    stamp = int(datetime.fromisoformat("2026-12-01T12:00:00+08:00").timestamp() * 1000)
    row = dict(
        ACLINEEND_ID="1210000000",
        ID="1201000001",
        ST_ID="",
        MEAS_TYPE="00002001",
        CREATE_TIME=stamp,
        DATASOURCE_ID="src",
        **dict.fromkeys(records.HOUR, 0),
    )
    read = AsyncMock(
        side_effect=[
            [row],
            [dict(ID=row["ACLINEEND_ID"], LINE_ID="1201000002", ST_ID="")],
        ]
    )
    monkeypatch.setattr(records, "read", read)
    result = asyncio.run(
        records.check(None, records.ROUTES[0], "00002001", date(2026, 12, 1))
    )
    assert result["state"] == "unconfirmed" and read.await_count == 2


@pytest.mark.parametrize("matches", [False, True])
def test_single_line_audit_requires_link_and_endpoint_key(monkeypatch, matches):
    stamp = int(datetime.fromisoformat("2025-06-16T12:00:00+08:00").timestamp() * 1000)
    line, endpoint = '1213'+'0'*14, '1214'+'1'*14
    row = dict(ID=line, ALACLINEEND_ID=endpoint, MEAS_TYPE="00002001",
               CREATE_TIME=stamp, DATASOURCE_ID="src", **dict.fromkeys(records.HOUR, 0))
    read = AsyncMock(side_effect=[[row], [dict(ID=line)],
                                 [dict(ID=endpoint, LINE_ID=line if matches else 'other')], [row]])
    monkeypatch.setattr(records, "read", read)
    route, = [r for r in records.ROUTES if r[0] == "1213"]
    result = asyncio.run(records.check(None, route, "00002001", date(2025,6,16)))
    if matches:
        assert result == dict(state='exact', numeric=60, slots=60)
        assert read.call_args.args[3]['ALACLINEEND_ID'] == endpoint
    else:
        assert result == dict(state='unconfirmed') and read.await_count == 3
