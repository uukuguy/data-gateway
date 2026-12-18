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
