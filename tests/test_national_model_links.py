from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from epri_national_dispatch_bus.business_map import model_relations, verify_model_targets
from epri_national_dispatch_bus.directory_projection import (
    CODE_TO_CORE, CORE_TABLES, ID_LENGTHS, MODEL_DOMAINS, project_directory_facts,
)
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.source import BridgeError


def page(*rows):
    return dict(rows=list(rows), codes=[{} for _ in rows], reported_count=len(rows), next_page=None)


def links(table, **fields):
    return model_relations(table, page(fields))


def test_domain_and_relation_targets_are_closed():
    assert set(CORE_TABLES) == set(MODEL_DOMAINS)
    assert len(CODE_TO_CORE) == len(CORE_TABLES)
    for spec in CORE_TABLES.values():
        assert spec["object_type"] in ID_LENGTHS
        for rel in spec["relations"]:
            assert set(rel["target_object_types"]) <= CODE_TO_CORE.keys()


def test_different_endpoints_never_imply_aggregation():
    first, last, owner = "0101000001", "0101000002", "0101000003"
    dc = links("SG_CON_HVDCSYS_B", SEND_PG=first, RECEIVE_PG=last, PG_ID=owner)
    assert {x["relation"]: x["target_id"] for x in dc["object_relations"]} == {
        "sending_grid": first, "receiving_grid": last, "grid": owner}
    tie = links("SG_CON_CONNECTIONLINE_B", PG1=first, PG2=last)
    assert [x["relation"] for x in tie["object_relations"]] == ["first_grid", "last_grid"]
    assert "not_aggregation" in tie["relation_scope"]


def test_distinct_tap_nodes_and_storage_groups():
    tap = links("SG_DEV_TLINE_B", TNODE_ID="1203"+"0"*14, END_NODE_ID="0419"+"0"*14)
    assert [x["target_table"] for x in tap["object_relations"]] == ["SG_DEV_TNODE_B", "SG_CON_TNODE_B"]
    invalid = links("SG_DEV_TLINEEND_B", LINE_ID="1212"+"0"*14)
    assert not invalid["object_relations"] and invalid["relation_gaps"]
    unit = links("SG_CON_ESUNIT_B", ST_ID="0111"+"0"*10, EESUNITG_ID="0165"+"0"*14)
    assert [x["relation"] for x in unit["object_relations"]] == ["station", "storage_group"]


def test_live_lookup_deduplicates_and_projection_drops_missing(monkeypatch):
    table = "SG_CON_CONNECTIONLINE_B"
    rows = page(dict(ID="0403"+"0"*10, NAME="联络线", PG1="0101000001", PG2="0101000002"),
                dict(ID="0403"+"1"*10, NAME="联络线二", PG1="0101000001"))
    query = Mock(return_value=page(dict(ID="0101000001")))
    monkeypatch.setattr("epri_national_dispatch_bus.source.query_sql", query)
    bus = SimpleNamespace(call=Mock(), fingerprint="demo",
                          directory_catalog=lambda: SimpleNamespace(model=lambda *a, **kw: rows))
    for mode in ("auto", "cache", "source"):
        result = NationalBus.query_model_records(bus, None, table, list(rows["rows"][0]), access_mode=mode)
        if mode != "source":
            assert not query.called and not any(x["target_verified"] for x in result["object_relations"])
    assert query.call_count == 1 and query.call_args.args[3].count("0101000001") == 1
    assert len(result["object_relations"]) == 2 and all(x["target_verified"] for x in result["object_relations"])
    assert result["relation_gaps"][0]["reason"] == "target_not_found"
    facts = project_directory_facts("query_national_model_records", {"table": table}, result, bus=bus)
    assert [r["field"] for o in facts["objects"] for r in o["relations"]] == ["PG1", "PG1"]


@pytest.mark.parametrize("answer,reason", [
    (page(dict(ID="0101000001"), dict(ID="0101000001")), "target_not_unique"),
    (page(dict(ID="0101000002")), "target_lookup_incomplete"),
    (dict(page(dict(ID="0101000001")), next_page=2), "target_lookup_incomplete"),
    (BridgeError("bridge_unavailable"), "target_lookup_unavailable"),
])
def test_no_false_positive(monkeypatch, answer, reason):
    query = Mock(side_effect=[answer])
    monkeypatch.setattr("epri_national_dispatch_bus.source.query_sql", query)
    result = verify_model_targets(None, links("SG_CON_CONNECTIONLINE_B", PG1="0101000001"))
    assert result["relation_gaps"][0]["reason"] == reason
    assert not result["object_relations"]


def test_no_organization_or_opaque_lookup():
    call = Mock()
    result = verify_model_targets(call, links("SG_CON_PLANT_B", DCC_ID="0021000001", CONNECTIVE_PG_ID="opaque"))
    assert not call.called and not any(x["target_verified"] for x in result["object_relations"])


def test_live_lookup_budget_blocks_unchecked_remainder(monkeypatch):
    rows = [dict(GRID_ID=f"0101{i:06d}", START_ST_ID=f"0111{i:010d}",
                 END_ST_ID=f"0112{i:010d}", START_TOWER_ID=f"1209{i:014d}") for i in range(200)]
    query = Mock(return_value=page())
    monkeypatch.setattr("epri_national_dispatch_bus.source.query_sql", query)
    result = verify_model_targets(None, model_relations("SG_DEV_ACLINE_B", page(*rows)))
    assert query.call_count == result["target_lookup_calls"] == 6
    assert len(result["relation_gaps"]) == 800 and not result["object_relations"]
    assert sum(g["reason"] == "target_lookup_budget" for g in result["relation_gaps"]) == 200
