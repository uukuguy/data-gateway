import pytest

from epri_national_dispatch_bus.measurements import METHOD_OBJECT_CODE, ROUTES
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.source import BridgeError


METHOD = "PwrgridConMeasure"
TABLE = ROUTES[METHOD][1]
CODE = METHOD_OBJECT_CODE[METHOD]


@pytest.fixture
def setup(tmp_path):
    bus = NationalBus(dict(url="http://fixture", state_path=str(tmp_path), source_fingerprint="test"),
                      call=lambda *a: pytest.fail("unexpected source call"))
    catalog = bus.directory_catalog()

    def publish(key, rows, mismatch=False):
        def live(*args, **kwargs):
            return dict(rows=rows, codes=[{} for _ in rows], reported_count=len(rows)+int(mismatch),
                        next_page=None)
        bus._live_directory = bus._live_model = live
        catalog.request(key)
        catalog.advance(manual=True)
        with catalog.db() as db:
            state = db.execute("SELECT state FROM targets WHERE key=?", (key,)).fetchone()[0]
            assert state == ("blocked" if mismatch else "idle")

    return bus.measurements(), publish, bus.fingerprint


def test_only_published_declaration_changes_invalidate_and_require_new_plan(setup, monkeypatch):
    service, publish, fp = setup
    atlas = service.binding_atlas
    key = "dictionary:metrics"
    row = dict(OBJ_ID=CODE, MEAS_ID="51032001", TABLE_NAME_ENG=TABLE, NAME_CHN="a")
    publish(key, [row])
    scope = fp, METHOD, "grid", "51032001"
    query = dict(method=METHOD, object_ids=["grid"], metric_id="51032001")
    atlas.record_observation(*scope, "src", status="verified_non_empty", point_count=6)
    publish(key, [row])
    publish(key, [dict(row, NAME_CHN="b")], mismatch=True)
    assert atlas.verified_metric_counts(*scope[:3]) == {"51032001": 1}
    assert not service._binding_changed(query)
    publish(key, [dict(row, NAME_CHN="b")])
    assert service._binding_changed(query)
    assert not atlas.verified_metric_counts(*scope[:3])
    assert not atlas.candidate_history(fp, METHOD, "metric", ["51032001"], "grid")
    choice = atlas.build_data_source_choice_point(*scope)
    assert choice["catalog_changed_count"] == 1 and not choice["candidates"]
    assert not atlas.catalog_revision(METHOD, ["grid"], "other")
    monkeypatch.setattr(service, "_plan", lambda job: (None, query))
    monkeypatch.setattr(service.engine, "summary", lambda job: {"state": "paused"})
    with pytest.raises(BridgeError) as error:
        service.fetch("old")
    assert error.value.reason == "measurement_catalog_changed"
    query["binding_revision"] = atlas.catalog_revision(METHOD, ["grid"], "51032001")
    atlas.record_observation(*scope, "src", status="verified_non_empty", point_count=6)
    assert atlas.verified_metric_counts(*scope[:3]) == {"51032001": 1}
    assert not service._binding_changed(query)
    publish(key, [])
    assert service._binding_changed(query)


def test_model_and_table_owner_changes_have_different_scopes(setup):
    service, publish, _ = setup
    revision = service.binding_atlas.catalog_revision
    row = dict(ID="grid", NAME="a")
    publish("model:"+TABLE, [row])
    publish("model:"+TABLE, [dict(row, NAME="b")])
    assert revision(METHOD, ["grid"], "mid")
    assert not revision(METHOD, ["other"], "mid")
    base = dict(TABLE_NAME_ENG=TABLE, OBJECT_CODE=CODE)
    publish("dictionary:tables", [base])
    publish("dictionary:tables", [dict(base, OBJECT_CODE="other")])
    assert revision(METHOD, ["other"], "mid")
