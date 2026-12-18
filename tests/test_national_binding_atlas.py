from epri_national_dispatch_bus.binding_atlas import BindingAtlas


def test_bindings_are_source_scoped_and_candidates_cannot_erase_evidence(tmp_path):
    atlas = BindingAtlas(tmp_path / "queries.sqlite3")
    key = ("source-a", "method", "object", "metric", "dataset")
    atlas.record_observation(*key, status="verified_non_empty", point_count=3)
    atlas.record_observation(*key, status="history_key_candidate")
    row = atlas.lookup_object_metric_bindings(*key[:4])[0]
    assert row["status"] == "verified_non_empty"
    assert row["last_point_count"] == 3
    assert row["usage_count"] == 1
    assert atlas.lookup_object_metric_bindings("source-b", *key[1:4]) == []
    assert (
        atlas.build_data_source_choice_point(*key[:4])["candidates"][0][
            "data_source_id"
        ]
        == "dataset"
    )


def test_lazy_backfill_multiple_jobs_and_per_object_results(tmp_path):
    import json
    from epri_national_dispatch_bus.measurements import NationalMeasurements

    calls = []

    def call(req, timeout):
        calls.append(req)
        if req["method"] == "getDataListBySQL":
            return {
                "success": True,
                "body": json.dumps(
                    {
                        "code": "200",
                        "data": {
                            "count": 1,
                            "values": [
                                {
                                    "MEAS_ID": {"value": "metric"},
                                    "NAME_CHN": {"value": "metric"},
                                    "DESCR": {"value": ""},
                                }
                            ],
                        },
                    }
                ),
            }
        p = req["params"]
        return {
            "success": True,
            "body": {
                "code": 200,
                "result": {
                    json.dumps({"sgDevId": "object-a"}): [
                        {"time": p["startTime"], "value": 1, "isNull": 1}
                    ],
                    json.dumps({"sgDevId": "object-b"}): [],
                },
            },
        }

    service = NationalMeasurements(call, tmp_path, "source-a")
    for _ in range(2):
        job = service.prepare(
            "PwrgridConMeasure",
            ["object-a", "object-b"],
            "metric",
            "dataset",
            "2021-01-01T00:00:00+08:00",
            "2021-01-01T00:01:00+08:00",
        )
        service.fetch(job["job_id"])
    with service.engine._db() as db:
        db.execute("DELETE FROM observed_metric_atlas")
        db.execute("DELETE FROM atlas_recorded_bindings")
    before = len(calls)
    rows = service.binding_atlas.lookup_object_metric_bindings(
        "source-a", "PwrgridConMeasure", "object-a", "metric"
    )
    assert len(calls) == before
    assert rows[0]["status"] == "verified_non_empty"
    assert rows[0]["usage_count"] == 2
    empty = service.binding_atlas.lookup_object_metric_bindings(
        "source-a", "PwrgridConMeasure", "object-b", "metric"
    )
    assert empty[0]["status"] == "verified_empty"
    assert service.binding_atlas.verified_metric_counts(
        "source-a", "PwrgridConMeasure", "object-a"
    ) == {"metric": 1}
    assert service.binding_atlas.backfill_from_existing_jobs(service) == 0


def test_verified_preference_priority_and_learning(tmp_path):
    atlas = BindingAtlas(tmp_path / "history.sqlite3")
    key = ("fp", "PwrgridConMeasure", "0101340000", "m")

    def use(source):
        atlas.record_observation(
            *key, source, status="verified_non_empty", point_count=2
        )

    use("b")
    use("a")
    choose = atlas.build_data_source_choice_point
    assert choose(*key)["recommended_option_id"] is None
    use("b")
    assert choose(*key)["recommended_option_id"] == "b"
    use("0021340000")
    assert choose(*key)["ranking_basis"] == "province_prefix_preference"
    assert choose(*key)["recommended_option_id"] == "0021340000"
    assert choose(*key, "a")["recommended_option_id"] == "a"
    assert choose(*key, "missing")["recommended_option_id"] is None


def test_candidate_history_restricts_fingerprint_method_and_object(tmp_path):
    atlas = BindingAtlas(tmp_path / "queries.sqlite3")
    for fp, method, obj, count in [
        ("a", "m", "obj1", 3), ("a", "m", "obj2", 4),
        ("b", "m", "obj1", 5), ("a", "other", "obj1", 6)
    ]:
        atlas.record_observation(fp, method, obj, "metric", "src", status="verified_non_empty",
                                 point_count=count)
    row = atlas.candidate_history("a", "m", "metric_scope", ["metric"], "obj1")["metric"]
    assert row["usage_count"] == 1 and row["last_point_count"] == 3
    assert atlas.candidate_history("a", "m", "object_identity", ["obj2"])["obj2"]["last_point_count"] == 4


def test_expiry_boundary_and_invalid_stamps():
    from epri_national_dispatch_bus.binding_atlas import BINDING_MAX_AGE_SECONDS, fresh_verification
    now = 1800000000
    assert fresh_verification(now - BINDING_MAX_AGE_SECONDS + 1, now)
    for stamp in [None, "unparseable", "2026-12-10T12:00:00", now + 1, now - BINDING_MAX_AGE_SECONDS]:
        assert not fresh_verification(stamp, now)


def test_stale_evidence_is_preserved_without_ranking_or_overriding_preference(tmp_path):
    from datetime import datetime, timedelta, timezone
    key = ("fp", "PwrgridConMeasure", "0101340000", "m")
    atlas = BindingAtlas(tmp_path / "hist.sqlite3")
    old = (datetime.now(timezone.utc) - timedelta(days=8)).isoformat()
    for _ in range(3):
        atlas.record_observation(*key, "0021340000", status="verified_non_empty", verified_at=old)
    assert atlas.verified_metric_counts(*key[:3]) == {}
    assert atlas.candidate_history(*key[:2], "metric_scope", ["m"], key[2]) == {}
    assert atlas.candidate_history(*key[:2], "object_identity", [key[2]]) == {}
    assert not atlas.lookup_object_metric_bindings(*key)[0]["verification_fresh"]
    atlas.record_observation(*key, "fresh", status="verified_non_empty")
    assert atlas.verified_metric_counts(*key[:3]) == {"m": 1}
    assert atlas.build_data_source_choice_point(*key)["recommended_option_id"] == "fresh"
    assert atlas.build_data_source_choice_point(*key, "0021340000")["recommended_option_id"] is None
    atlas.record_observation(*key, "0021340000", status="verified_non_empty")
    point = atlas.build_data_source_choice_point(*key)
    assert point["recommended_option_id"] == "0021340000"
    assert point["candidates"][0]["usage_count"] == 4
    assert point["recheck_required_count"] == 0


def test_future_legacy_timestamp_does_not_block_reverification(tmp_path):
    import sqlite3
    key = ("fp", "m", "oid", "mid", "source")
    atlas = BindingAtlas(tmp_path / "hist.sqlite3")
    atlas.record_observation(*key, status="verified_non_empty")
    with sqlite3.connect(atlas.path) as db:
        db.execute("UPDATE observed_metric_atlas SET last_verified_at='2099-01-01T00:00:00+00:00'")
    assert not atlas.build_data_source_choice_point(*key[:4])["candidates"]
    atlas.record_observation(*key, status="verified_non_empty")
    assert atlas.build_data_source_choice_point(*key[:4])["recommended_option_id"] == "source"
