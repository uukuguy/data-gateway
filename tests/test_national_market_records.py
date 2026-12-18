from types import SimpleNamespace
from unittest.mock import Mock, patch

import pytest

from epri_national_dispatch_bus.binding_atlas import BindingAtlas
from epri_national_dispatch_bus.history_records import DAY_AHEAD, DAY_SLOTS, discover_history


def page(rows):
    return dict(rows=rows, codes=[{} for _ in rows], reported_count=len(rows), next_page=None)


def check(code="0429", change=None, atlas=None, outcome="cleared", **kwargs):
    family, suffix, basekey, key, dims = DAY_AHEAD[code]
    base, table = f"SG_CON_{family}_B", f"SG_CON_{family}_F_{suffix}_2026"
    mid, oid = "53142132", code+"1"*14
    model = page([{basekey: oid}])
    fields = {key: "VC(18)" if code == "0421" else "VC(20)", "PDATE": "D", "UPDATE_TIME": "D",
              "DATASOURCE_ID": "VC(18)", "DATA_TYPE": "INT" if code == "0421" else "VC(18)"}
    fields.update({k: "VC(20)" if k == "TLINE_ID" else "INT" for k in dims})
    fields.update(dict.fromkeys(DAY_SLOTS, "N(16,4)"))
    row = {key: oid, "DATA_TYPE": int(mid) if code == "0421" else mid,
           "DATASOURCE_ID": "src", "PDATE": "2026-12-01", **dict.fromkeys(DAY_SLOTS, "0")}
    row.update({k: "0429"+"0"*14 if k == "TLINE_ID" else 1001 for k in dims})
    data = page([row])
    if change:
        change(row, fields, model, data)
    pages = {
        "metrics": page([dict(OBJ_ID=code, MEAS_ID=mid)]),
        "tables": page([dict(OBJECT_CODE=code, TABLE_NAME_ENG=t) for t in (base, table)]),
        "fields": page([dict(TABLE_NAME_ENG=table, PROPERTY_NAME_ENG=k, DATA_TYPE=v)
                        for k, v in fields.items()]),
    }
    responses = [model, data]
    if code == "0421":
        other = table.replace("_CLEARDAM_", "_NOCLEARDAM_")
        pages["tables"] = page(pages["tables"]["rows"] + [dict(OBJECT_CODE=code, TABLE_NAME_ENG=other)])
        pages[other] = page([dict(TABLE_NAME_ENG=other, PROPERTY_NAME_ENG=k, DATA_TYPE=v)
                             for k, v in dict(fields, DATA_TYPE="VC(18)", UPDATE_TIME="T").items()])
        if outcome == "uncleared":
            responses[1] = page([])
        responses.append(page([] if outcome == "cleared" else [dict(row, DATA_TYPE=mid)]))
        if outcome == "partial":
            responses[-1]["next_page"] = 2
    catalog = SimpleNamespace(directory=lambda kind, **kw: pages.get(kw.get("table"), pages[kind]))
    bus = SimpleNamespace(call=None, fingerprint="test", directory_catalog=lambda: catalog,
                          measurements=lambda: SimpleNamespace(binding_atlas=atlas or Mock()))
    params = dict(history_object_code=code, metric_id=mid, object_ids=[oid], lookup_source=True,
                  start_time="2026-12-01T00:00:00+08:00", end_time="2026-12-02T00:00:00+08:00",
                  sample_minutes=15)
    with patch("epri_national_dispatch_bus.history_records.query_sql", side_effect=responses) as query:
        return discover_history(bus, **{**params, **kwargs}), query.call_count


@pytest.mark.parametrize("code", ["0421", "0429", "0430"])
def test_market_key_and_typed_dimensions(code):
    result, calls = check(code)
    assert result["state"] == "day_ahead_records_observed" and calls == (3 if code == "0421" else 2)
    assert not result["native_rpc_equivalence_verified"] and not result["slot_timing_verified"]
    binding, = result["bindings"]
    assert binding["numeric_slots"] == binding["expected_slots"] == 96
    action, = result["next_actions"]
    args = action["arguments"]
    assert args["columns"][-96:] == DAY_SLOTS and DAY_SLOTS[-1] == "V2400"
    filters = {f["field"]: f["value"] for f in args["filters"]}
    assert filters[DAY_AHEAD[code][3]] == code+"1"*14
    assert filters["DATA_TYPE"] == (53142132 if code == "0421" else "53142132")
    assert all(filters[k] == v for k, v in binding["dimensions"].items())


@pytest.mark.parametrize("params", [
    dict(sample_minutes=1), dict(end_time="2026-12-01T23:00:00+08:00"),
    dict(start_time="2026-12-01T00:00:00Z"), dict(object_ids=["0430"+"1"*14]),
    dict(method="PwrgridConMeasure"), dict(lookup_source=False),
])
def test_scope_before_source(params):
    result, calls = check(**params)
    assert calls == 0 and not result["next_actions"]


@pytest.mark.parametrize("change", [
    lambda r,f,m,d: f.update(EXTRA="INT"),
    lambda r,f,m,d: m.update(reported_count=2),
    lambda r,f,m,d: d.update(next_page=2),
    lambda r,f,m,d: r.update(DATA_TYPE=53142132),
    lambda r,f,m,d: r.update(PDATE="2026-12-02"),
    lambda r,f,m,d: r.pop("V2400"),
    lambda r,f,m,d: r.pop("TLINE_DIRECTION"),
    lambda r,f,m,d: d.update(rows=[r,r], codes=[{},{}], reported_count=2),
])
def test_ambiguous_or_wrong_row_never_records_partial_evidence(change):
    atlas = Mock()
    result, _ = check(change=change, atlas=atlas)
    assert result["gaps"] and not result["next_actions"]
    atlas.observe_market.assert_not_called()


def test_direction_choice_and_feedback_isolation(tmp_path):
    def both(r, fields, model, data):
        data.update(rows=[r, dict(r, TLINE_DIRECTION=1002, V0015=None)], codes=[{},{}], reported_count=2)
    path = tmp_path / "atlas.db"
    for count in (1, 2):
        atlas = BindingAtlas(path)
        result, _ = check(change=both, atlas=atlas)
        point, = result["choice_points"]
        assert point["recommended_option_id"] is None
        assert [b["numeric_slots"] for b in point["candidates"]] == [96, 95]
        assert [b["observation_count"] for b in result["bindings"]] == [count, count]
        assert len(result["next_actions"]) == 2
        assert not atlas.lookup_object_metric_bindings("test", "PwrgridConMeasure", result["object_id"], "53142132")


def test_uncleared_node_uses_string_metric_and_exact_partition():
    result, calls = check("0421", outcome="uncleared")
    action, = result["next_actions"]
    assert calls == 3 and result["transaction_outcome"] == "uncleared"
    assert action["arguments"]["table"] == "SG_CON_CPSMNODE_F_NOCLEARDAM_2026"
    assert {f["field"]: f["value"] for f in action["arguments"]["filters"]}["DATA_TYPE"] == "53142132"


@pytest.mark.parametrize("outcome,reason", [("both", "history_partition_ambiguous"),
                                            ("partial", "history_key_scan_incomplete")])
def test_node_partitions_must_be_disjoint_and_complete(outcome, reason):
    atlas = Mock()
    result, _ = check("0421", outcome=outcome, atlas=atlas)
    assert result["state"] == reason and not result["next_actions"]
    atlas.observe_market.assert_not_called()
