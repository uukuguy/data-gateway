from types import SimpleNamespace
from datetime import datetime
from unittest.mock import patch, Mock

from epri_national_dispatch_bus.binding_atlas import BindingAtlas

import pytest

from epri_national_dispatch_bus.history_records import discover_history, SLOTS, KEYS

START = "2026-12-01T12:00:00+08:00"
END = "2026-12-01T13:00:00+08:00"
OID = "04020000000001"
BASE = "SG_CON_CONTROLAREA_B"
TABLE = "SG_CON_CONTROLAREA_H1_MEA_2026"
TS = int(datetime.fromisoformat(START).timestamp() * 1000)


def page(rows):
    return dict(rows=rows, codes=[{} for _ in rows], reported_count=len(rows), next_page=None)


def read(rows, typ="INT", extra=(), atlas=None, fingerprint="source", **kwargs):
    fields = dict.fromkeys(SLOTS, "N(16,4)")
    fields.update(ID="VC(18)", MEAS_TYPE=typ, DATASOURCE_ID="VC(18)", CREATE_TIME="T")
    fields.update(dict.fromkeys(extra, "VC(18)"))
    data = {
        "metrics": page([dict(OBJ_ID="0402", MEAS_ID="00008351")]),
        "tables": page([dict(OBJECT_CODE="0402", TABLE_NAME_ENG=t) for t in (BASE, TABLE)]),
        "fields": page([dict(TABLE_NAME_ENG=TABLE, PROPERTY_NAME_ENG=k, DATA_TYPE=v)
                        for k,v in fields.items()]),
    }
    def directory(kind, **kw):
        return data[kind]
    bus = SimpleNamespace(call=None, fingerprint=fingerprint, measurements=lambda: SimpleNamespace(binding_atlas=atlas or Mock()), directory_catalog=lambda: SimpleNamespace(directory=directory))
    options = dict(history_object_code="0402", object_ids=[OID], metric_id="00008351",
                   start_time=START, end_time=END, lookup_source=True)
    options.update(kwargs)
    with patch("epri_national_dispatch_bus.history_records.query_sql",
               side_effect=[page([dict(ID=OID)]),page(rows)]) as query:
        result = discover_history(bus, **options)
        return result, query.call_count


def record(**kw):
    return {**dict.fromkeys(SLOTS, "0"), **dict(ID=OID, CREATE_TIME=TS, MEAS_TYPE=8351, DATASOURCE_ID="src"), **kw}


@pytest.mark.parametrize("typ,value", [("INT",8351),("VC(8)","00008351")])
def test_original_metric_type_and_source_separation(typ, value):
    result,calls = read([record(MEAS_TYPE=value, DATASOURCE_ID=s) for s in ("b","a")], typ)
    assert calls == 2 and not result["numeric_coverage_verified"]
    assert result["state"] == "history_keys_observed"
    assert len(result["next_actions"]) == 2
    for action, source in zip(result["next_actions"], ("a","b"), strict=True):
        assert action["tool"] == "prepare_national_query"
        args = action["arguments"]
        assert args["columns"] == KEYS + SLOTS
        assert [f["value"] for f in args["filters"]] == [
            OID,value,"2026-12-01 12:00:00","2026-12-01 13:00:00",source]


@pytest.mark.parametrize("rows,reason", [
    ([], "history_window_empty"),
    ([record(), record()], "history_duplicate_hour"),
    ([record(CREATE_TIME=TS+3600000)], "history_identity_mismatch"),
    ([record(MEAS_TYPE="8352")], "history_identity_mismatch"),
    ([record(ID="04020000000002")], "history_identity_mismatch"),
    ([record(DATASOURCE_ID="")], "history_dimension_unconfirmed"),
])
def test_invalid_or_empty_evidence_never_routes(rows, reason):
    result,_ = read(rows)
    assert result["state"] == reason and not result["next_actions"]


def test_no_scopes_or_foreign_lookups():
    for options in (dict(lookup_source=False), dict(method="PwrgridConMeasure"),
                    dict(history_object_code="0101"),dict(object_ids=["01110000000000"]),
                    dict(start_time="2026-12-01T12:01:00+08:00"),dict(extra=["DCLINEEND_ID"])):
        result,calls = read([], **options)
        assert not result["next_actions"] and calls == 0


def test_grid_missing_and_mixed():
    result,_ = read([record(PG_ID="")],extra=["PG_ID"])
    assert result["grid_dimension"] == "unpopulated_in_requested_window"
    assert "PG_ID" in result["next_actions"][0]["arguments"]["columns"]
    mixed,_ = read([record(PG_ID=""),record(PG_ID="0101000001")],extra=["PG_ID"])
    assert mixed["state"] == "history_dimension_unconfirmed"
    assert not mixed["next_actions"]


def test_hourly_evidence_rechecked_and_isolated(tmp_path):
    path = tmp_path / "queries.sqlite3"
    atlas = BindingAtlas(path)
    rows = [record(V00=None, V01="nan", V02="inf"), record(DATASOURCE_ID="other")]
    result, calls = read(rows, atlas=atlas, end_time="2026-12-01T14:00:00+08:00")
    assert calls == 2
    point, = result["choice_points"]
    assert point["recommended_option_id"] is None
    assert point["user_confirmation_recommended"]
    selected = point["candidates"][1]
    assert selected["numeric_slots"] == 57 and selected["nonnumeric_slots"] == 3
    assert selected["expected_slots"] == 120 and selected["missing_hours"] == 1
    assert selected["observation_count"] == 1
    assert not result["slot_timing_verified"]
    assert result["next_actions"][1]["arguments"]["wait_seconds"] == 15
    reopened = BindingAtlas(path)
    now, _ = read([record(**dict.fromkeys(SLOTS, None))], atlas=reopened)
    current, = now["bindings"]
    assert current["numeric_slots"] == 0
    assert current["observation_count"] == 2 and current["nonempty_observation_count"] == 1
    assert not now["choice_points"]
    other, _ = read(rows, atlas=reopened, fingerprint="new")
    assert other["bindings"][1]["observation_count"] == 1
    assert not reopened.lookup_object_metric_bindings("source", TABLE, OID, "00008351")


def test_hourly_grid_choice_and_rejected_evidence(tmp_path):
    atlas = BindingAtlas(tmp_path / "queries.sqlite3")
    rows = [record(PG_ID=g) for g in ("0101000001", "0101000002")]
    broken = rows[1].copy()
    del broken["V00"]
    failed, _ = read([rows[0], broken], extra=["PG_ID"], atlas=atlas)
    assert failed["state"] == "history_slots_incomplete" and not failed["next_actions"]
    result, _ = read(rows, extra=["PG_ID"], atlas=atlas)
    point, = result["choice_points"]
    assert len({c["option_id"] for c in point["candidates"]}) == 2
    for candidate, action in zip(point["candidates"], result["next_actions"], strict=True):
        assert candidate["observation_count"] == 1
        assert action["arguments"]["filters"][-1]["value"] == candidate["grid_id"]


def test_daily_stat_plan_never_reads_organization():
    table = 'SG_ORG_DCC_H_RUNINDEX_2026'
    cols = ['ID','DATA_DATE','MEAS_TYPE','DATA_VERSION','MAX_VALUE','MIN_VALUE','INTEGRAL_POWER']
    def directory(kind, **kwargs):
        if kind == 'metrics':
            return page([dict(OBJ_ID='0021',MEAS_ID='00001001')])
        assert kind == 'fields' and kwargs['table'] == table
        return page([dict(TABLE_NAME_ENG=table,PROPERTY_NAME_ENG=k) for k in cols])
    bus = SimpleNamespace(directory_catalog=lambda: SimpleNamespace(directory=directory))
    result = discover_history(bus, '0021', ['0021000001'], '00001001',
                              '2026-12-01T00:00:00+08:00','2026-12-02T00:00:00+08:00', True)
    assert result['state'] == 'record_plan_ready' and not result['model_verified']
    assert result['next_actions'][0]['arguments']['columns'] == cols
    assert not result['requested_window_verified']


@pytest.mark.parametrize('fault', [None,'missing','duplicate','wrong_line','wrong_type'])
def test_single_ended_line_requires_unique_link(fault):
    oid, end = '1213'+'0'*14, '1214'+'1'*14
    table = 'SG_DEV_ALACLINE_H1_MEA_2026'
    def directory(kind, **kw):
        if kind == 'metrics':
            return page([dict(OBJ_ID='1213', MEAS_ID='00002001')])
        assert kind == 'fields' and kw['table'] == table
        return page([dict(TABLE_NAME_ENG=table, PROPERTY_NAME_ENG=k) for k in KEYS+SLOTS+['ALACLINEEND_ID']])
    bus = SimpleNamespace(call=None, directory_catalog=lambda: SimpleNamespace(directory=directory))
    link = dict(ID='1210'+'1'*14 if fault=='wrong_type' else end, LINE_ID='other' if fault=='wrong_line' else oid)
    rows = [link] * {'duplicate':2,'missing':0}.get(fault,1)
    with patch('epri_national_dispatch_bus.history_records.query_sql',
               side_effect=[page([dict(ID=oid)]),page(rows)]):
        r = discover_history(bus,'1213',[oid],'00002001',START,END,True)
    if fault:
        assert r['state']=='history_endpoint_unconfirmed' and not r['next_actions']
        return
    assert r['evidence_kind']=='single_ended_line' and r['model_verified'] and not r['requested_window_verified']
    args = r['next_actions'][0]['arguments']
    assert args['table']==table and 'ALACLINEEND_ID' in args['columns']
    assert [(f['field'],f['op'],f['value']) for f in args['filters']] == [
        ('ID','eq',oid),('MEAS_TYPE','eq','00002001'),('CREATE_TIME','gte','2026-12-01 12:00:00'),
        ('CREATE_TIME','lt','2026-12-01 13:00:00'),('ALACLINEEND_ID','eq',end)]
