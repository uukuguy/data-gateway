from datetime import date
import json
import pytest
from epri_national_dispatch_bus import data_atlas
from epri_national_dispatch_bus.daily_features import (
    GRID,
    audit,
    describe,
    periods,
    request,
)
from epri_national_dispatch_bus.access_guard import lane
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.implementation import _query_step

KEYS = dict(ID="0101340000", DATASOURCE_ID="0021990100", MEAS_TYPE="11032001")
ROW = dict(
    **KEYS,
    CREATE_DATE="2026-12-18",
    AVERAGE=50695.7182,
    MAX_VALUE=59559.062,
    MAX_VALUE_TIME=1797568680000,
    MIN_VALUE=41980.37,
    MIN_VALUE_TIME=1797544980000,
    INTEGRAL_POWER=1216697.2372,
)
DAY = request(GRID, KEYS, date(2026, 12, 18), date(2026, 12, 19))


def test_year_and_whole_days():
    assert list(periods("2025-12-30T16:00:00Z", "2026-01-02T00:00:00+08:00")) == [
        (date(2025, 12, 31), date(2026, 1, 1)),
        (date(2026, 1, 1), date(2026, 1, 2)),
    ]
    with pytest.raises(ValueError):
        list(periods("2025-12-30T17:00:00Z", "2026-01-02T00:00:00+08:00"))
    assert (
        lane(dict(params=dict(tablenameeng="SG_CON_PWRGRID_H_STA_POW_2026")))
        == "measurement"
    )
    assert (
        lane(dict(params=dict(tablenameeng="SG_DEV_ACLINE_H_STA_POW_INDICATOR2")))
        == "measurement"
    )


@pytest.mark.parametrize(
    "rows,expected",
    [
        ([ROW], "complete"),
        ([], "incomplete"),
        ([ROW, ROW], "incomplete"),
        ([dict(ROW, ID="wrong")], "incomplete"),
        ([dict(ROW, MAX_VALUE_TIME=0)], "incomplete"),
        ([dict(ROW, MIN_VALUE=None)], "incomplete"),
    ],
)
def test_coverage(rows, expected):
    spec = describe(DAY)
    values = [dict(row=x, codes={}) for x in rows]
    report = audit(spec, values, True)
    assert report["coverage"] == expected
    assert ("maximum" in report) == (expected == "complete")
    assert "maximum" not in audit(spec, values, False)
    assert not report["automatic_minute_fallback"]


@pytest.mark.parametrize("rows", [[ROW], []])
def test_daily_discovery_and_read(tmp_path, monkeypatch, rows):
    calls = []

    def source(req, timeout):
        table = req["params"]["tablenameeng"]
        calls.append(table)
        if table == "SG_META_PROPERTY":
            records = [
                dict(
                    PROPERTY_NAME_ENG=k,
                    DATA_TYPE="D" if k == "CREATE_DATE" else "VC(18)",
                )
                for k in ROW
            ]
        else:
            assert table == DAY["table"]
            records = rows
        return dict(
            success=True,
            body=json.dumps(
                dict(
                    code="200",
                    data=dict(
                        count=len(records),
                        values=[
                            {k: dict(value=v) for k, v in x.items()} for x in records
                        ],
                    ),
                )
            ),
        )

    bus = NationalBus(dict(url="http://fixture", state_path=str(tmp_path)), call=source)
    monkeypatch.setattr(bus, "directory_catalog", lambda: object())
    monkeypatch.setattr(
        data_atlas,
        "resolve_object_locally",
        lambda *args: dict(
            candidates=[
                dict(source_codes=dict(ID=KEYS["ID"], START_ST_ID="a", END_ST_ID="b"))
            ]
        ),
    )
    opts = dict(
        object_name="安徽电网",
        business_goal="日峰谷负荷",
        business_scope="调度口径",
        start_time="2026-12-18T00:00:00+08:00",
        end_time="2026-12-19T00:00:00+08:00",
    )
    assert not bus.discover(**opts)["next_actions"]
    opts["preferred_data_source_id"] = KEYS["DATASOURCE_ID"]
    (action,) = bus.discover(**opts)["next_actions"]
    assert action["arguments"] == DAY
    opts.update(
        business_scope=None, object_type="交流线路", business_goal="线路日有功特征"
    )
    assert [
        a["arguments"]["filters"][3]["value"]
        for a in bus.discover(**opts)["next_actions"]
    ] == ["a", "b"]
    assert not calls
    result = _query_step(bus, "prepare_records", action["arguments"])
    assert result["state"] == "succeeded"
    report = result["daily_features"]
    assert report["coverage"] == ("complete" if rows else "incomplete")
    if rows:
        assert report["maximum_times"] == [ROW["MAX_VALUE_TIME"]]
        assert report["maximum_times_iso"] == ["2026-12-18T12:38:00+08:00"]
    assert calls == ["SG_META_PROPERTY", DAY["table"]]


def test_multiple_days_preserve_ties_and_partial_windows():
    q = request(GRID, KEYS, date(2026, 12, 18), date(2026, 12, 20))
    spec = describe(q)
    assert spec["expected_days"] == 2
    rows = [dict(row=ROW, codes={})]
    assert audit(spec, rows, True)["missing_days"] == ["2026-12-19"]
    second = dict(
        ROW,
        CREATE_DATE="2026-12-19",
        MAX_VALUE_TIME=ROW["MAX_VALUE_TIME"] + 86400000,
        MIN_VALUE_TIME=ROW["MIN_VALUE_TIME"] + 86400000,
    )
    result = audit(spec, [dict(row=second, codes={}), *rows], True)
    assert result["maximum_times"] == [ROW["MAX_VALUE_TIME"], second["MAX_VALUE_TIME"]]
    assert result["maximum_times_iso"] == [
        "2026-12-18T12:38:00+08:00",
        "2026-12-19T12:38:00+08:00",
    ]
    assert "average" not in result
    assert "integral_power" not in result
    assert describe(dict(q, aggregate=True)) is None


def test_line_without_station_is_not_verified():
    q = dict(DAY, table="SG_DEV_ACLINE_H_STA_POW_2026")
    assert describe(q) is None


def test_partition_bounds():
    chunks = list(periods("2025-01-01T00:00:00+08:00", "2026-01-01T00:00:00+08:00"))
    assert len(chunks) == 5
    assert all(0 < (b - a).days <= 90 for a, b in chunks)
    assert all(x[1] == y[0] for x, y in zip(chunks, chunks[1:]))


@pytest.mark.parametrize(
    "kind,goal,oid,metric,family",
    [
        ("断面", "断面日有功特征", "040150000020230006", "00002001", "SG_CON_SECTION"),
        ("电厂", "电厂日发电有功特征", "01113400000001", "30022001", "SG_CON_PLANT"),
        (
            "发电机",
            "发电机日有功特征",
            "110134000000000002",
            "00002001",
            "SG_DEV_GENERATOR",
        ),
        (
            "变压器绕组",
            "变压器绕组日有功特征",
            "131234000000000003",
            "00002001",
            "SG_DEV_TRANSFMWD",
        ),
        ("母线", "母线日电压特征", "130134000000000017", "00002202", "SG_DEV_BUSBAR"),
    ],
)
def test_daily_object_code(tmp_path, kind, goal, oid, metric, family):
    bus = NationalBus(
        dict(url="http://fixture", state_path=str(tmp_path)),
        call=lambda *_: pytest.fail("unexpected live call"),
    )
    opts = dict(
        object_type=kind,
        business_goal=goal,
        object_name=oid,
        preferred_data_source_id="0021500000",
        start_time="2026-12-18T00:00:00+08:00",
        end_time="2026-12-19T00:00:00+08:00",
    )
    if kind in {"母线", "发电机", "变压器绕组"}:
        blocked = bus.discover(**opts)
        assert blocked["business_resolution"]["state"] == "coverage_unverified"
        assert not blocked["next_actions"]
        assert goal not in json.dumps(blocked["business_map"], ensure_ascii=False)
        return
    (action,) = bus.discover(**opts)["next_actions"]
    q = action["arguments"]
    spec = describe(q)
    assert spec["table"] == family + "_H_STA_POW_2026"
    assert spec["keys"] == dict(ID=oid, MEAS_TYPE=metric, DATASOURCE_ID="0021500000")
    assert audit(spec, [], True)["missing_days"] == ["2026-12-18"]
    row = dict(ROW, **spec["keys"])
    if kind == "母线":
        row["INTEGRAL_POWER"] = None
    if kind == "断面":
        row.update(
            AVERAGE=576.7191,
            MAX_VALUE=1103.0161,
            MIN_VALUE=-16.17,
            MAX_VALUE_TIME=1797571980000,
            MIN_VALUE_TIME=1797523560000,
            INTEGRAL_POWER=13841.2588,
        )
    result = audit(spec, [dict(row=row, codes={})], True)
    assert result["source_extrema"][0]["MIN_VALUE"] == row["MIN_VALUE"]
    assert "minimum" not in result and "maximum" not in result
    assert ("integral_power" in result) == (kind != "母线")
    q["filters"][2]["value"] = "00000000"
    assert describe(q) is None
    with pytest.raises(ValueError):
        bus.discover(**dict(opts, object_name=KEYS["ID"]))


@pytest.mark.parametrize(
    "index,value", [(0, "01113400000001"), (1, "0101340000"), (2, "00002001")]
)
def test_do_not_promote_wrong_binding(index, value):
    filters = [dict(f) for f in DAY["filters"]]
    filters[index]["value"] = value
    assert describe(dict(DAY, filters=filters)) is None


def test_line_endpoint_must_match_even_when_other_keys_match():
    keys = dict(
        KEYS, ID="120134000000000001", MEAS_TYPE="00002001", ST_ID="01123400000024"
    )
    spec = describe(
        request("SG_DEV_ACLINE", keys, date(2026, 12, 18), date(2026, 12, 19))
    )
    row = dict(ROW, **keys)
    report = audit(spec, [dict(row=row, codes={"ST_ID": "01123400000025"})], True)
    assert report["coverage"] == "incomplete"
    assert "days" not in report and "maximum" not in report


@pytest.mark.parametrize(
    "bad", ["MIN_VALUE", "MIN_VALUE_TIME", "AVERAGE", "INTEGRAL_POWER"]
)
def test_section_field_failure_is_local(bad):
    keys = dict(
        ID="040150000020230006", DATASOURCE_ID="0021500000", MEAS_TYPE="00002001"
    )
    spec = describe(
        request("SG_CON_SECTION", keys, date(2026, 12, 18), date(2026, 12, 19))
    )
    row = dict(ROW, **keys)
    row[bad] = None
    r = audit(spec, [dict(row=row, codes={})], True)
    assert r["coverage"] == "incomplete"
    assert r["days"][0]["invalid_fields"] == [bad]
    assert r["field_valid_days"][bad] == 0
    assert r["field_valid_days"]["MAX_VALUE"] == 1
    assert [c["extremum"] for c in r["case_candidates"]] == (
        ["maximum"] if bad.startswith("MIN") else ["maximum", "minimum"]
    )
    assert all(
        c["scope"] == "transmission_section_active_power"
        and not c["case_match_verified"]
        for c in r["case_candidates"]
    )
    assert "maximum" not in r
    assert ("integral_power" in r["days"][0]) == (bad != "INTEGRAL_POWER")


def test_candidates_survive_gaps_but_exclude_duplicate_dates():
    spec = describe(request(GRID, KEYS, date(2026, 12, 18), date(2026, 12, 21)))
    first = dict(row=ROW, codes={})
    second = dict(
        row=dict(
            ROW,
            CREATE_DATE="2026-12-19",
            MIN_VALUE_TIME=ROW["MIN_VALUE_TIME"] + 86400000,
            MAX_VALUE_TIME=ROW["MAX_VALUE_TIME"] + 86400000,
        ),
        codes={},
    )
    r = audit(spec, [first, second, second], True)
    assert r["missing_days"] == ["2026-12-20"]
    assert r["duplicate_days"] == ["2026-12-19"]
    assert [c["date"] for c in r["case_candidates"]] == ["2026-12-18"] * 2
    assert r["coverage"] == "incomplete" and "maximum" not in r
    assert not audit(spec, [first], False).get("case_candidates")
