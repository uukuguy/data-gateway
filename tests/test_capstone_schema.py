import asyncio
from copy import deepcopy
import json
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from scripts.check_capstone_catalog import fingerprint
from scripts.check_capstone_schema import discover, receipt, verified_matches
from test_capstone_pair import fixture


@pytest.mark.parametrize(
    "case,reason,calls",
    [
        ("dameng", None, 3),
        ("foreign_claims", None, 3),
        ("sqlite", None, 3),
        ("ambiguous", "table_not_unique", 2),
        ("exact_unsupported", "exact_table_unsupported", 0),
        ("exact_wrong", "table_mismatch", 2),
        ("empty", "table_not_found", 2),
        ("unreadable", "table_unreadable", 2),
        ("wrong", "table_mismatch", 3),
        ("revoked", "access_view_mismatch", 3),
        ("changed", "source_revision_invalid", 3),
        ("driver", "target_identity_changed", 2),
        ("missing_key", "invalid_schema", 3),
        ("collision", "invalid_schema", 3),
        ("unsafe", "unsafe_tool", 0),
        ("old_search", "unsupported_contract", 0),
        ("no_term_search", "unsupported_contract", 0),
        ("field_disappeared", "required_columns_missing", 3),
        ("missing_refresh", "unsupported_contract", 0),
        ("clue_unsupported", "unsupported_contract", 0),
        ("clue_dameng", None, 4),
        ("clue_changed", "field_evidence_changed", 4),
        ("clue_reworded", "field_evidence_changed", 4),
        ("clue_missing_context", "invalid_field_evidence", 3),
        ("clue_bad_origin", "invalid_field_evidence", 3),
    ],
)
def test_metadata_only(case, reason, calls):
    catalog, baseline = fixture()
    after = deepcopy(catalog)
    if case == "revoked":
        after["progressive"]["access_view_id"] = "changed"
    source = "private-source"
    service = "private-search-service"
    driver = "sqlite" if case in ("sqlite", "changed") else "dameng"
    guards = dict(
        expected_source_sha256=fingerprint(source),
        expected_service_sha256=fingerprint(service),
        expected_data_environment="synthetic",
    )
    keys = list(catalog["tools"])[:3]
    contracts = {}
    for key, fields in zip(
        keys,
        [
            [],
            [*guards, "limit", "query", "refresh"],
            [*guards, "table", "expected_source_revision"],
        ],
        strict=True,
    ):
        contracts[key] = dict(
            annotations=deepcopy(catalog["tools"][key]["annotations"]),
            inputSchema=dict(type="object", properties=dict.fromkeys(fields, {})),
        )
    using_clue = case.startswith("clue_")
    if using_clue and case != "clue_unsupported":
        contracts[keys[2]]["inputSchema"]["properties"]["numeric_terms"] = {}
    columns = ["gone"] if case in ("old_search", "field_disappeared") else None
    if case == "field_disappeared":
        contracts[keys[1]]["inputSchema"]["properties"]["required_columns"] = {}
    if case == "unsafe":
        contracts[keys[2]]["annotations"]["readOnlyHint"] = False
    if case == "missing_refresh":
        del contracts[keys[1]]["inputSchema"]["properties"]["refresh"]
    revision = "sqlite-v1:" + "a" * 64
    ref = "private.Demo"
    exact = "private.demo" if case.startswith("exact_") else None
    if case == "exact_wrong":
        contracts[keys[1]]["inputSchema"]["properties"]["exact_table"] = {
            "type": "boolean"
        }

    async def call(key, args, current):
        assert current is catalog
        origin = dict(
            source_instance=source,
            service_instance=service,
            data_environment="synthetic",
            driver=driver,
        )
        if key == keys[0]:
            assert not args
            data = dict(
                **origin,
                read_only_api=True,
                environment_basis="service_configuration",
                read_constraints=guards,
                source_revision_mode=(
                    "sqlite-v1" if driver == "sqlite" else "unavailable"
                ),
            )
        elif key == keys[1]:
            search = dict(
                guards, query="demo", refresh=True, limit=5 if using_clue else 2
            )
            if exact:
                search.update(query=exact, exact_table=True)
            if columns:
                search["required_columns"] = columns
            assert args == search
            if case == "driver":
                origin["driver"] = "sqlite"
            data = dict(
                tables=[dict(table_ref=ref, readable=case != "unreadable")],
                total=1,
                next_offset=None,
            )
            if case == "empty":
                data.update(tables=[], total=0)
            if case == "ambiguous":
                data.update(total=3, next_offset=2)
            if driver == "sqlite":
                data["source_revision"] = revision
        else:
            assert key == keys[2]
            expected = dict(guards, table=ref)
            data = dict(
                table_ref=ref if case != "wrong" else "other",
                readable=True,
                columns=[
                    dict(name="private_id"),
                    dict(name="PRIVATE_ID" if case == "collision" else "other"),
                ],
                primary_key=["missing" if case == "missing_key" else "private_id"],
            )
            if using_clue:
                expected["numeric_terms"] = ["private-term"]
                data["columns"][0]["data_type"] = "VARCHAR"
                data["columns"][1]["data_type"] = "NUMBER"
                hit = dict(
                    status="unique",
                    count=1,
                    column="other",
                    matched_on=[
                        "column_name" if case == "clue_bad_origin" else "column_comment"
                    ],
                )
                if case == "clue_changed" and client.call.await_count == 4:
                    hit = dict(status="none", count=0)
                if case != "clue_missing_context":
                    data["field_context_sha256"] = fingerprint(
                        case == "clue_reworded" and client.call.await_count == 4
                    )
                data["field_matches"] = dict(
                    numeric=hit, business_semantics_verified=False, missing_type_count=0
                )
            if case == "foreign_claims":
                data.update(
                    field_bindings={"numeric": "private_id"},
                    exact_field_types=["numeric"],
                    candidates_checked=1,
                    foreign_key_preflight={"production_verified": True},
                    recomputation={"same_source_recomputed": True, "raw": "private"},
                )
            if driver == "sqlite":
                expected.update(expected_source_revision=revision)
                data["source_revision"] = (
                    revision if case != "changed" else "sqlite-v1:" + "b" * 64
                )
            assert args == expected
        return dict(structuredContent=dict(status="ok", provenance=origin, data=data))

    client = SimpleNamespace(
        prepare=AsyncMock(side_effect=[catalog, after, after]),
        exact_contracts=AsyncMock(return_value=contracts),
        call=AsyncMock(side_effect=call),
    )
    result = receipt(
        *asyncio.run(
            discover(
                client,
                baseline,
                "synthetic",
                fingerprint(source),
                fingerprint(service),
                driver,
                "" if exact or case == "no_term_search" else "demo",
                numeric_field="amount" if case == "no_term_search" else None,
                numeric_terms=["private-term"] if using_clue else None,
                exact_table=exact,
                required_columns=columns,
            )
        )
    )
    assert result["stop_reason"] == reason
    if case == "foreign_claims":
        assert result["scope"] == "authorized_table_metadata_only"
        assert not {
            "matched_field_types",
            "field_bindings_sha256",
            "query_executed",
        }.intersection(result)
    assert client.call.await_count == calls
    assert "private" not in json.dumps(result)
    assert not result["business_data_verified"] and not result["production_verified"]
    if reason:
        assert "schema_sha256" not in result
    else:
        assert result["columns"] == 2 and result["primary_key_columns"] == 1


def test_schema_refresh_over_capstone_http():
    import sqlite3
    from contextlib import closing

    pytest.importorskip("capstone_agent.data_gateway_mcp")
    pytest.importorskip("epri_query.server")
    pytest.importorskip("epri_catalog.server")
    from scripts.check_capstone_native_grants import run
    from scripts.check_capstone_sources import check_sources

    async def verify(client, path):
        base = await check_sources(client, "synthetic")
        (row,) = [
            r
            for r in base["descriptions"]
            if r["service_sha256"] == fingerprint("fixture-query")
        ]

        async def probe(term="", columns=None, keywords=None, **requirements):
            return receipt(
                *await discover(
                    client,
                    base,
                    "synthetic",
                    row["source_sha256"],
                    row["service_sha256"],
                    "sqlite",
                    term,
                    required_columns=columns,
                    metadata_terms=keywords,
                    **requirements,
                )
            )

        with closing(sqlite3.connect(path)) as db, db:
            db.execute("CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY)")
        absent = await probe("absent")
        assert absent["stop_reason"] == "table_not_found" and absent["next_action"]
        assert (await probe(columns=["ID", "extra"]))[
            "stop_reason"
        ] == "table_not_found"

        async def paired(term, **options):
            return receipt(
                *await discover(
                    client,
                    base,
                    "synthetic",
                    None,
                    None,
                    "sqlite",
                    term,
                    from_pair=True,
                    **options,
                )
            )

        paired_schema = await paired("PWRG")
        assert paired_schema["stop_reason"] is None, paired_schema
        binding = paired_schema["evidence_binding"]
        assert binding["service_sha256"] == row["service_sha256"]
        assert binding["source_sha256"] == row["source_sha256"]
        assert binding["baseline_sha256"] == fingerprint(base)
        assert binding["directory_service_sha256"] == fingerprint("fixture-catalog")
        assert binding["source_revision_bound"] and "revision_sha256" in binding
        assert "fixture" not in json.dumps(paired_schema)
        old = await probe("PWRG")
        assert old["columns"] == 1
        assert old["table_sha256"] == paired_schema["table_sha256"]
        assert old["evidence_binding"]["revision_sha256"] == binding["revision_sha256"]
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE SG_CON_PWRGRID_B ADD COLUMN extra TEXT")
        keyword_result = await probe(keywords=["pwr", "XTR"])
        assert keyword_result["match_sources"] == ["table_name", "column_name"]
        assert keyword_result["business_semantics_verified"] is False
        assert "extra" not in json.dumps(keyword_result)
        new = await probe(columns=["ID", "extra"])
        assert new["columns"] == 2 and new["schema_sha256"] != old["schema_sha256"]
        assert new["evidence_binding"]["revision_sha256"] != binding["revision_sha256"]

        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE candidate_a(measure POINT, stamp TIMESTAMP);
                CREATE TABLE candidate_b(measure DECIMAL(12,2), measurement REAL, stamp TEXT);
                CREATE TABLE candidate_c(measure REAL, stamp DATETIME);
            """)
        requirements = dict(numeric_field="meas", time_field="STAMP")
        by_type = dict(unique_numeric_field=True, unique_time_field=True)
        with pytest.raises(ValueError, match="table search"):
            await probe(**by_type)
        typed = await probe(keywords=["candidate"], **by_type)
        assert typed["inferred_field_positions"] == {"numeric": 0, "time": 1}
        assert typed["candidates_checked"] == 3
        assert typed["table_sha256"] == fingerprint("main.candidate_c")
        mixed = await probe(numeric_field="meas", unique_time_field=True)
        assert mixed["inferred_field_positions"] == {"time": 1}
        assert mixed["field_bindings_sha256"] == typed["field_bindings_sha256"]
        assert (await probe("candidate", unique_numeric_field=True))[
            "stop_reason"
        ] == "field_not_unique"
        chosen = await probe("candidate", **requirements)
        assert chosen["table_sha256"] == fingerprint("main.candidate_c")
        assert chosen["candidates_checked"] == 3
        # Both requirements use the same folded keyword. A table-name match
        # cannot stand in for either declared column.
        duplicate = await probe(numeric_field="CANDIDATE", time_field="candidate")
        assert duplicate["stop_reason"] == "no_matching_fields"
        with pytest.raises(ValueError, match="64 characters"):
            await probe(numeric_field="a" * 65)
        assert chosen["matched_field_types"] == ["numeric", "time"]
        assert "measure" not in json.dumps(chosen)
        from unittest.mock import patch
        from epri_query.database.exploration import Exploration

        bounds = ["2024-01-01", "2024-02-01"]
        real_prepare = Exploration.prepare
        calls = []

        def observe(instance, request, revision):
            calls.append((request, revision))
            return real_prepare(instance, request, revision)

        with (
            patch.object(
                Exploration, "query", side_effect=AssertionError("unexpected execution")
            ) as execute,
            patch.object(Exploration, "prepare", observe),
        ):
            plan = await probe(
                "candidate", **requirements, preflight="avg", window=bounds
            )
            assert plan["stop_reason"] is None, plan
            assert plan["scope"] == "authorized_aggregate_preflight_only"
            assert plan["query_executed"] is False
            assert "candidate_c" not in json.dumps(plan) and "2024" not in json.dumps(
                [v for k, v in plan.items() if not k.endswith("sha256")]
            )
            ((request, revision),) = calls
            assert revision.startswith("sqlite-v1:")
            assert request["table"] == "main.candidate_c"
            assert request["aggregates"] == [
                {"op": "avg", "field": "t.measure", "as": "metric"}
            ]
            assert request["filters"] == [
                dict(field="t.stamp", op="range", value=bounds)
            ]
            assert fingerprint(request) == plan["request_sha256"]

            def change_before_prepare(instance, request, revision):
                with closing(sqlite3.connect(path)) as db, db:
                    db.execute("ALTER TABLE candidate_c ADD COLUMN changed TEXT")
                return real_prepare(instance, request, revision)

            with patch.object(Exploration, "prepare", change_before_prepare):
                changed = await probe(
                    "candidate", **requirements, preflight="avg", window=bounds
                )
                assert changed["stop_reason"] == "source_revision_invalid", changed
                assert "request_sha256" not in changed
            pair_plan = await paired(
                "candidate", **requirements, preflight="avg", window=bounds
            )
            assert pair_plan["stop_reason"] is None, pair_plan
            assert pair_plan["query_executed"] is False
            assert pair_plan["evidence_binding"][
                "directory_service_sha256"
            ] == fingerprint("fixture-catalog")
            execute.assert_not_called()
        with closing(sqlite3.connect(path)) as db, db:
            db.executemany(
                "INSERT INTO candidate_c(measure,stamp) VALUES(?,?)",
                [
                    (-2, "2024-01-01"),
                    (2, "2024-01-15"),
                    (None, "2024-01-20"),
                    (99, "2024-02-01"),
                ],
            )
        from scripts.capstone_sqlite_evidence import watch_sqlite

        with watch_sqlite("synthetic", path) as local:
            reference = dict(
                source_sha256=row["source_sha256"],
                service_sha256=row["service_sha256"],
                source_revision=local.guard()["expected_source_revision"],
                table="main.candidate_c",
                time_field="stamp",
                numeric_field="measure",
                op="avg",
                window=bounds,
                rows=[["2024-01-20", None], ["2024-01-15", 2], ["2024-01-01", -2]],
            )
        verified = await probe(
            "candidate",
            **requirements,
            preflight="avg",
            window=bounds,
            verify_synthetic=True,
            reference=reference,
        )
        assert verified["reference_rows_matched"], verified
        assert verified["stop_reason"] is None, verified
        assert verified["same_source_recomputed"] and verified["query_executed"]
        assert verified["records"] == 3 and verified["observed"] == 2
        assert (
            verified["result_state"] == "zero"
            and not verified["independent_source_verified"]
        )
        assert "metric" not in json.dumps(verified) and "candidate_c" not in json.dumps(
            verified
        )

        query = Exploration.query
        actual = []

        def omit_null(instance, request, *args, **kwargs):
            actual.append("detail" if "columns" in request else "summary")
            result = query(instance, request, *args, **kwargs)
            if "columns" in request:
                result["rows"] = [
                    r for r in result["rows"] if r["t.measure"] is not None
                ]
                result["returned_rows"] = len(result["rows"])
            else:
                result["rows"][0]["records"] = 2
            return result

        with patch.object(Exploration, "query", omit_null):
            options = dict(
                **requirements, preflight="avg", window=bounds, verify_synthetic=True
            )
            unchecked = await probe("candidate", **options)
            assert (
                unchecked["same_source_recomputed"]
                and not unchecked["reference_rows_matched"]
            )
            assert actual == ["detail", "summary"]
            actual.clear()
            rejected = await probe("candidate", **options, reference=reference)
            assert rejected["stop_reason"] == "reference_rows_mismatch", rejected
            assert "records" not in rejected and actual == ["detail"]
            actual.clear()
            stale_ref = await probe(
                "candidate", **options, reference=dict(reference, source_revision="old")
            )
            assert stale_ref["stop_reason"] == "reference_scope_mismatch"
            assert not actual

        dispatched = []

        def change_after_detail(instance, request, *args, **kwargs):
            dispatched.append("detail" if "columns" in request else "summary")
            result = query(instance, request, *args, **kwargs)
            with closing(sqlite3.connect(path)) as db, db:
                db.execute("UPDATE candidate_c SET measure=5 WHERE measure=2")
            return result

        with patch.object(Exploration, "query", change_after_detail):
            stale = await probe(
                "candidate",
                **requirements,
                preflight="avg",
                window=bounds,
                verify_synthetic=True,
            )
            assert stale["stop_reason"] == "source_revision_invalid", stale
            assert "records" not in stale and "request_sha256" not in stale
            assert dispatched == ["detail", "summary"]

        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""
                CREATE TABLE window_clock(measure REAL, stamp TIME(6));
                CREATE TABLE window_calendar(measure REAL, stamp TIMESTAMP(9));
                INSERT INTO window_calendar VALUES (1,'2024-01-01 00:00:00.123456781'),
                                                   (9,'2024-01-01 00:00:00.123456782');
            """)
        precise = await probe(
            "window_",
            **requirements,
            preflight="sum",
            verify_synthetic=True,
            window=["2024-01-01T00:00:00.123456781", "2024-01-01T00:00:00.123456782"],
        )
        assert precise["stop_reason"] is None, precise
        assert precise["records"] == 1
        assert precise["table_sha256"] == fingerprint("main.window_calendar")

        # Follow the advertised checks over the real MCP adapter, preserving the
        # exact nanosecond window, without assuming any sampling cadence.
        from scripts.check_capstone_native_grants import PREPARE, EXECUTE

        status, selected = await discover(
            client,
            base,
            "synthetic",
            row["source_sha256"],
            row["service_sha256"],
            "sqlite",
            "window_",
            **requirements,
            preflight="sum",
            window=["2024-01-01T00:00:00.123456781", "2024-01-01T00:00:00.123456783"],
        )
        assert status == "ok"
        first = selected["prepared_plan"]
        request = deepcopy(selected["prepared_request"])
        request["aggregates"].extend(first["aggregate_review"]["append_counts"])
        catalog = await client.prepare()
        keys = {v["name"]: k for k, v in catalog["tools"].items()}
        args = dict(
            request=request,
            expected_data_environment="synthetic",
            expected_source_revision=first["source_revision"],
            expected_source_sha256=row["source_sha256"],
            expected_service_sha256=row["service_sha256"],
        )
        updated = await client.call(keys[PREPARE], args, catalog)
        ref = updated["structuredContent"]["data"]["query_ref"]
        assert ref != first["query_ref"]
        reply = await client.call(
            keys[EXECUTE], dict(args, expected_query_ref=ref), catalog
        )
        result = reply["structuredContent"]["data"]
        review = result["aggregate_review"]
        (window,) = review["time_windows"]
        assert window["status"] == "observed" and window["repeated_time_rows"] == 0
        assert result["rows"][0][window["distinct_count_output"]] == 2
        assert review["coverage_verified"] is False
        # Without a time requirement, both numeric fields in candidate_b matter.
        assert (await probe("candidate", numeric_field="meas"))[
            "stop_reason"
        ] == "field_not_unique"
        assert (await probe("candidate", exact_numeric_field="measure"))[
            "stop_reason"
        ] == "table_not_unique"
        assert (await probe("candidate", time_field="absent"))[
            "stop_reason"
        ] == "no_matching_fields"
        with closing(sqlite3.connect(path)) as db, db:
            db.execute("ALTER TABLE candidate_c ADD COLUMN measure2 REAL")
        assert (await probe("candidate", **requirements))[
            "stop_reason"
        ] == "field_not_unique"
        # Resolve ambiguity with role-specific terms, then corroborate the
        # suggested names against an independent exact schema selection.
        from scripts.capstone_role_routes import path_from_catalog, QUERY_ROLES

        provider = catalog["tools"][keys[PREPARE]]["progressive"]["provider_id"]
        _, search, describe = path_from_catalog(catalog, provider, QUERY_ROLES[:2])
        contracts = await client.exact_contracts([search, describe], catalog)
        assert {"numeric_terms", "calendar_terms"} <= contracts[describe][
            "inputSchema"
        ]["properties"].keys()
        guards = {
            k: v
            for k, v in args.items()
            if k.startswith("expected_") and k != "expected_source_revision"
        }
        found = await client.call(
            search, dict(guards, metadata_terms=["measure2"], refresh=True), catalog
        )
        page = found["structuredContent"]["data"]
        (table,) = page["tables"]
        description = await client.call(
            describe,
            dict(
                guards,
                table=table["table_ref"],
                expected_source_revision=page["source_revision"],
                numeric_terms=["meas", "2"],
                calendar_terms=["sta"],
            ),
            catalog,
        )
        definition = description["structuredContent"]["data"]
        assert definition["field_candidates"]["numeric"]["status"] == "multiple"
        clues = definition["field_matches"]
        assert clues["numeric"]["matched_on"] == ["column_name", "column_name"]
        assert clues["calendar"]["matched_on"] == ["column_name"]
        verified_fields = await probe(
            exact_table=table["table_ref"],
            exact_numeric_field=clues["numeric"]["column"],
            exact_time_field=clues["calendar"]["column"],
        )
        assert verified_fields["field_bindings_sha256"] == fingerprint(
            dict(numeric="measure2", time="stamp")
        )
        assert verified_fields["evidence_binding"]["revision_sha256"] == fingerprint(
            page["source_revision"]
        )
        with closing(sqlite3.connect(path)) as db, db:
            for i in range(3):
                db.execute(f"CREATE TABLE candidate_{i}(measure REAL, stamp TIMESTAMP)")
        assert (await probe("candidate", **requirements))[
            "stop_reason"
        ] == "candidate_set_incomplete"

        narrowed = await probe(
            columns=["measure2"],
            exact_numeric_field="measure2",
            exact_time_field="stamp",
        )
        assert narrowed["stop_reason"] is None
        assert narrowed["table_sha256"] == fingerprint("main.candidate_c")
        assert narrowed["candidates_checked"] == 1
        assert narrowed["field_bindings_sha256"] == fingerprint(
            dict(numeric="measure2", time="stamp")
        )
        assert (
            await probe(exact_table="main.candidate_c", exact_numeric_field="MEASURE")
        )["stop_reason"] == "no_matching_fields"
        assert (await probe(exact_table="main.candidate_b", exact_time_field="stamp"))[
            "stop_reason"
        ] == "no_matching_fields"
        mixed = await probe(
            exact_table="main.candidate_c",
            exact_numeric_field="measure",
            time_field="TAM",
        )
        assert mixed["exact_field_types"] == ["numeric"]
        assert mixed["field_bindings_sha256"] == fingerprint(
            dict(numeric="measure", time="stamp")
        )

    asyncio.run(
        run(
            evidence_check=verify,
            with_catalog=True,
            extra_query_tables=(
                "main.candidate_*",
                "main.window_clock",
                "main.window_calendar",
            ),
        )
    )


@pytest.mark.parametrize(
    "kind,driver,column,term,ok",
    [
        ("column_comment", "dameng", "K", "业务", True),
        ("column_comment", "sqlite", "K", "业务", False),
        ("column_comment", "dameng", "missing", "业务", False),
        ("column_name", "dameng", "K", "other", False),
        ("table_name", "dameng", None, "other", False),
        ("unknown", "dameng", None, "name", False),
    ],
)
def test_provider_match_evidence(kind, driver, column, term, ok):
    table = dict(
        metadata_matches=[dict(term_index=0, matched_on=kind, column=column)],
        business_semantics_verified=False,
    )
    schema = dict(table="name", columns=[dict(name="K")])
    assert verified_matches(table, schema, [term], driver) is ok
    table["business_semantics_verified"] = True
    assert not verified_matches(table, schema, [term], driver)


@pytest.mark.parametrize(
    "fault",
    [
        "request",
        "columns",
        "primary_key",
        "execution",
        "plan",
        "ref",
        "outputs",
        "risk",
        "missing_permission",
        "numeric_permission",
    ],
)
def test_reject_unbound_plan(fault):
    from scripts.check_capstone_schema import check_plan

    schema = dict(
        table_ref="a.b", columns=[dict(name="n", data_type="REAL")], primary_key=[]
    )
    request = dict(
        table="a.b", aggregates=[{"op": "sum", "field": "t.n", "as": "metric"}], limit=1
    )
    table = dict(
        alias="t",
        table_ref="a.b",
        primary_key=[],
        schema_sha256=fingerprint([schema["columns"], []]),
    )
    plan = dict(
        query_executed=False,
        execution_plan=dict(data_query_executed=False),
        business_semantics_verified=False,
        request_sha256=fingerprint(request),
        outputs=["metric"],
        limit=1,
        execution_allowed=True,
        scan_risk="unknown",
        query_ref="0" * 64,
        tables=[table],
    )
    assert check_plan(schema, request, plan) is None
    if fault == "request":
        request["aggregates"][0]["op"] = "avg"
    elif fault == "columns":
        schema["columns"][0]["data_type"] = "TEXT"
    elif fault == "primary_key":
        table["primary_key"] = ["n"]
    elif fault == "execution":
        plan["query_executed"] = True
    elif fault == "plan":
        plan["execution_plan"] = {}
    elif fault == "ref":
        del plan["query_ref"]
    elif fault == "missing_permission":
        del plan["execution_allowed"]
    elif fault == "numeric_permission":
        plan["execution_allowed"] = 1
    elif fault == "outputs":
        plan["outputs"] = ["different"]
    else:
        plan["scan_risk"] = "private"
    assert check_plan(schema, request, plan) == (
        "preflight_schema_mismatch"
        if fault in ("columns", "primary_key")
        else "preflight_evidence_mismatch"
    )


@pytest.mark.parametrize("reverse", [False, True])
@pytest.mark.parametrize(
    "dtype,stamp,expected",
    [
        ("REAL", "TEXT", "no_matching_fields"),
        (None, "TEXT", "no_matching_fields"),
        ("REAL", "TIMESTAMP", "field_not_unique"),
        (None, "TIMESTAMP", "field_type_unavailable"),
    ],
)
def test_field_conflicts_only_block_viable_tables(reverse, dtype, stamp, expected):
    from scripts.check_capstone_schema import match_fields

    columns = [
        dict(name="value", data_type="REAL"),
        dict(name="value_alt", data_type=dtype),
        dict(name="stamp", data_type=stamp),
    ]
    requirements = [("numeric", "val"), ("time", "stamp")]
    if reverse:
        requirements.reverse()
    assert match_fields({"columns": columns}, dict(requirements)) == (expected, None)


@pytest.mark.parametrize(
    "opts",
    [
        {"require_relation_fk": True},
        {
            "require_relation_fk": True,
            "relation": "r",
            "object_type": "o",
            "from_pair": True,
            "foreign_key_target": "a.b",
        },
        {
            "require_relation_fk": True,
            "relation": "r",
            "object_type": "o",
            "from_pair": True,
            "preflight": "avg",
        },
        {"preflight": "sum"},
        {"with_counts": True},
        {"with_counts": True, "numeric_field": "v", "preflight": "sum"},
        {
            "with_counts": True,
            "numeric_field": "v",
            "time_field": "t",
            "preflight": "sum",
            "window": ["2025-01-01", "2025-01-02"],
            "verify_synthetic": True,
        },
        {"numeric_terms": []},
        {"numeric_terms": ["one", " ONE "]},
        {"calendar_terms": ["d"], "unique_time_field": True},
        {"numeric_terms": ["a"], "numeric_field": "a"},
        {"numeric_field": "amount", "unique_numeric_field": True},
        {"unique_time_field": True, "exact_time_field": "when"},
        {"unique_numeric_field": True, "unique_time_field": True, "preflight": "avg"},
        {
            "unique_numeric_field": True,
            "unique_time_field": True,
            "preflight": "avg",
            "window": ["2024-01-01", "2024-02-01"],
            "verify_synthetic": True,
        },
        {"numeric_field": "amount", "exact_numeric_field": "amount"},
        {"time_field": "stamp", "exact_time_field": "stamp"},
        {"exact_numeric_field": "value", "exact_time_field": "value"},
        {"exact_numeric_field": ""},
        {"exact_time_field": "x" * 129},
        {"exact_numeric_field": "a", "required_columns": list("bcdefghi")},
        {"preflight": "avg", "numeric_field": "a", "time_field": "t"},
        {
            "preflight": "avg",
            "numeric_field": "a",
            "time_field": "t",
            "window": ["2024-02-01", "2024-01-01"],
        },
        {"window": ["2024-01-01", "2024-02-01"]},
    ],
)
def test_invalid_preflight_never_contacts_gateway(opts):
    with pytest.raises(ValueError):
        asyncio.run(
            discover(
                None, None, "synthetic", "source", "service", "sqlite", "x", **opts
            )
        )


@pytest.mark.parametrize(
    "declared,calendar",
    [
        ("TIMESTAMP(6)", True),
        ("datetime ( 9 )", True),
        ("DATE", True),
        ("TIME", False),
        ("TIME(6)", False),
        ("TIMESTAMP WITH TIME ZONE", False),
        ("TIMESTAMP(10)", False),
        ("UPDATE_TIME", False),
        ("TEXT", False),
    ],
)
def test_window_requires_calendar_column(declared, calendar):
    from scripts.check_capstone_schema import match_fields

    schema = {"columns": [dict(name="stamp", data_type=declared)]}
    status, _ = match_fields(schema, {"time": "stamp"}, calendar_window=True)
    assert (status == "ok") is calendar
    if declared in ("TIME", "TIME(6)"):
        assert match_fields(schema, {"time": "stamp"})[0] == "ok"


@pytest.mark.parametrize(
    "case,reason",
    [
        ("ambiguous", "no_unique_pair"),
        ("separate", "source_selection_required"),
        ("revoked", "access_view_mismatch"),
        ("offline", "contracts_mismatch"),
        ("unknown", "no_unique_pair"),
    ],
)
def test_pair_discovery_stops_before_contacting_an_unresolved_source(case, reason):
    catalog, baseline = fixture(extra=case == "ambiguous")
    if case == "separate":
        baseline["descriptions"][0]["source_sha256"] = fingerprint("another")
    elif case == "revoked":
        catalog["progressive"]["access_view_id"] = "revoked"
    elif case == "offline":
        catalog["tools"].pop("key-private-directory-1")
    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        call=AsyncMock(),
        exact_contracts=AsyncMock(),
    )
    status, schema = asyncio.run(
        discover(
            client,
            baseline,
            "synthetic",
            fingerprint("absent") if case == "unknown" else None,
            None,
            "dameng",
            "term",
            from_pair=True,
        )
    )
    assert (status, schema) == (reason, None)
    client.call.assert_not_called()
    client.exact_contracts.assert_not_called()


@pytest.mark.parametrize("service,execute", [(None, True), ("override", False)])
def test_pair_selection_cannot_be_used_to_execute_or_switch_services(service, execute):
    with pytest.raises(ValueError, match="Pair discovery"):
        asyncio.run(
            discover(
                None,
                None,
                "synthetic",
                None,
                service,
                "sqlite",
                "term",
                from_pair=True,
                verify_synthetic=execute,
            )
        )


@pytest.mark.parametrize(
    "change,reason",
    [
        ("ok", None),
        ("driver", "driver_mismatch"),
        ("final_view", "access_view_mismatch"),
    ],
)
def test_paired_dameng_metadata_never_claims_a_snapshot(change, reason):
    catalog, baseline = fixture()
    after = deepcopy(catalog)
    if change == "final_view":
        after["progressive"]["access_view_id"] = "changed"
    contracts = {}
    for key, tool in catalog["tools"].items():
        fields = (
            []
            if key.endswith("-0")
            else [
                "query",
                "limit",
                "refresh",
                "table",
                "request",
                "expected_query_ref",
                "object_type",
                "object_id",
                "expected_source_sha256",
                "expected_service_sha256",
                "expected_data_environment",
            ]
        )
        contracts[key] = dict(
            annotations=tool["annotations"],
            inputSchema=dict(type="object", properties=dict.fromkeys(fields, {})),
        )

    async def call(key, args, current):
        provider = current["tools"][key]["progressive"]["provider_id"]
        service = provider + "-service"
        source = "private-source"
        guards = dict(
            expected_data_environment="synthetic",
            expected_service_sha256=fingerprint(service),
            expected_source_sha256=fingerprint(source),
        )
        origin = dict(
            service_instance=service,
            source_instance=source,
            data_environment="synthetic",
            driver="dameng",
        )
        if key.endswith("-0"):
            assert not args
            if change == "driver" and provider == "private-directory":
                origin["driver"] = "sqlite"
            data = dict(
                **origin,
                read_only_api=True,
                environment_basis="service_configuration",
                read_constraints=guards,
                source_revision_mode="unavailable",
            )
        elif key == "key-private-search-1":
            assert args == dict(query="demo", refresh=True, limit=2, **guards)
            data = dict(
                tables=[dict(table_ref="private.demo", readable=True)],
                total=1,
                next_offset=None,
            )
        else:
            assert key == "key-private-search-2"
            assert args == dict(table="private.demo", **guards)
            data = dict(
                table_ref="private.demo",
                readable=True,
                columns=[dict(name="id")],
                primary_key=[],
            )
        return dict(structuredContent=dict(status="ok", provenance=origin, data=data))

    client = SimpleNamespace(
        prepare=AsyncMock(side_effect=[catalog, catalog, after]),
        exact_contracts=AsyncMock(return_value=contracts),
        call=AsyncMock(side_effect=call),
    )
    report = receipt(
        *asyncio.run(
            discover(
                client,
                baseline,
                "synthetic",
                None,
                None,
                "dameng",
                "demo",
                from_pair=True,
            )
        )
    )
    assert report["stop_reason"] == reason
    assert "private" not in json.dumps(report)
    assert client.call.await_count == (1 if change == "driver" else 4)
    if reason:
        assert "evidence_binding" not in report
    else:
        binding = report["evidence_binding"]
        assert binding["driver"] == "dameng"
        assert binding["source_revision_bound"] is False
        assert "revision_sha256" not in binding


@pytest.mark.parametrize(
    "case,reason",
    [
        ("ok", "ok"),
        ("partial", "relation_schema_unavailable"),
        ("bad_target", "relation_schema_unavailable"),
        ("wrong_key", "relation_key_unavailable"),
        ("null_key", "relation_key_unavailable"),
        ("partial_key", "relation_key_unavailable"),
        ("shared_key", "ok"),
        ("missing", "relation_schema_unavailable"),
        ("duplicate", "no_unique_relation"),
        ("no_fields", "invalid_object_mapping"),
        ("offline", "object_type_unavailable"),
        ("duplicate_type", "no_unique_object_type"),
        ("contradiction", "invalid_object_mapping"),
    ],
)
def test_object_mapping_requires_consistent_directory_evidence(case, reason):
    from scripts.check_capstone_schema import object_mapping

    edge = dict(
        relation="edge",
        source_field="FK",
        source_field_present=True,
        target_object_types=["target"],
        unavailable_target_types=[],
        schema_status="schema_ready",
    )
    item = dict(
        object_type="source",
        identity_fields=["key", "label"],
        queryable=True,
        exploration=dict(table="dynamic.DATA"),
        direct_relations=[edge],
    )
    target = dict(
        object_type="target",
        queryable=True,
        identity_fields=["code"],
        exploration=dict(table="dynamic.OTHER"),
    )
    types = [item, target]
    if case == "partial":
        edge["schema_status"] = "targets_incomplete"
    elif case == "bad_target":
        target["queryable"] = False
    elif case == "wrong_key":
        edge["target_field"] = "CODE"
    elif case == "null_key":
        edge["target_field"] = None
    elif case == "partial_key":
        edge["target_field"] = "code"
        edge["target_object_types"].append("source")
    elif case == "shared_key":
        edge.update(source_field="key", target_field="code")
    elif case == "missing":
        edge["source_field_present"] = False
    elif case == "duplicate":
        item["direct_relations"].append(edge)
    elif case == "no_fields":
        del item["identity_fields"]
    elif case == "offline":
        item["queryable"] = False
    elif case == "duplicate_type":
        types.append(item)
    elif case == "contradiction":
        item["reason"] = "source_not_connected"
    status, mapping = object_mapping(dict(object_types=types), "source", "edge")
    assert status == reason
    if case == "ok":
        assert mapping == (
            "dynamic.DATA",
            ["key", "label", "FK"],
            {"target": ("dynamic.OTHER", ["code"])},
            None,
        )
    elif case == "shared_key":
        assert mapping[1] == ["key", "label"]
        assert mapping[3] == dict(source_column="key", target_column="code")
    else:
        assert mapping is None


@pytest.mark.parametrize(
    "case, reason",
    [
        ("ok", "ok"),
        ("invalid_identity", "target_identity_changed"),
        ("hidden", "relation_target_unavailable"),
        ("stale", "source_revision_invalid"),
        ("missing", "relation_target_fields_missing"),
        ("substitute", "relation_target_unavailable"),
    ],
)
def test_verify_all_relation_targets_before_accepting_evidence(case, reason):
    from scripts.check_capstone_schema import check_relation_targets

    source = dict(table_ref="dynamic.S", columns=[dict(name="id")], primary_key=["id"])
    targets = {
        "self": ("dynamic.S", ["id"]),
        "one": ("dynamic.T", ["key"]),
        "two": ("dynamic.T", ["label"]),
    }

    async def read(tool, table):
        assert tool == "describe" and table == "dynamic.T"
        if case in ("invalid_identity", "stale"):
            return reason, None
        return "ok", dict(
            table_ref="dynamic.X" if case == "substitute" else table,
            readable=case != "hidden",
            columns=[
                dict(name="key"),
                dict(name="other" if case == "missing" else "label"),
            ],
            primary_key=["key"],
        )

    fetch = AsyncMock(side_effect=read)
    status, digest = asyncio.run(
        check_relation_targets(fetch, "describe", source, targets)
    )
    assert status == reason
    fetch.assert_awaited_once_with("describe", table="dynamic.T")
    if reason == "ok":
        assert len(digest) == 64
        reversed_targets = dict(reversed(list(targets.items())))
        assert (
            asyncio.run(
                check_relation_targets(read, "describe", source, reversed_targets)
            )[1]
            == digest
        )
    else:
        assert digest is None


def reviewed_directory(baseline):
    return dict(
        scope="authorized_directory_metadata_only",
        expected_driver="dameng",
        pair_found=True,
        stop_reason=None,
        evidence_binding=dict(
            baseline_sha256=fingerprint(baseline),
            source_sha256=fingerprint("private-source"),
            directory_service_sha256=fingerprint("private-directory-service"),
            service_sha256=fingerprint("private-search-service"),
            driver="dameng",
            data_environment="synthetic",
        ),
    )


@pytest.mark.parametrize(
    "change, reason",
    [
        ("unknown_service", "schema_receipt_mismatch"),
        ("same_service", "schema_receipt_mismatch"),
        ("split_source", "schema_receipt_mismatch"),
        ("different_directory_receipt", "directory_receipt_mismatch"),
        ("multiple_sources", "source_selection_required"),
    ],
)
def test_reviewed_schema_binds_both_services_before_dispatch(change, reason):
    catalog, baseline = fixture(extra=True)
    alternative, directory, query = baseline["descriptions"]
    if change == "split_source":
        query["source_sha256"] = fingerprint("other")
    elif change == "multiple_sources":
        alternative["source_sha256"] = fingerprint("other")
    saved = reviewed_directory(baseline)
    binding = deepcopy(saved["evidence_binding"])
    if change == "unknown_service":
        binding["service_sha256"] = fingerprint("other")
    elif change == "same_service":
        binding["service_sha256"] = directory["service_sha256"]
    elif change == "different_directory_receipt":
        saved["evidence_binding"]["service_sha256"] = alternative["service_sha256"]
    schema = dict(
        scope="authorized_table_metadata_only",
        stop_reason=None,
        evidence_binding=binding,
    )
    client = SimpleNamespace(prepare=AsyncMock(return_value=catalog), call=AsyncMock())
    assert asyncio.run(
        discover(
            client,
            baseline,
            "synthetic",
            None,
            None,
            "dameng",
            from_pair=True,
            object_type="selected",
            preflight="max",
            numeric_field="amount",
            schema_receipt=schema,
            directory_receipt=saved
            if change == "different_directory_receipt"
            else None,
        )
    ) == (reason, None)
    client.call.assert_not_called()
    if change != "multiple_sources":
        client.prepare.assert_not_called()


def test_directory_receipt_does_not_choose_between_sources():
    catalog, baseline = fixture(extra=True)
    baseline["descriptions"][0]["source_sha256"] = fingerprint("another-source")
    saved = reviewed_directory(baseline)
    client = SimpleNamespace(prepare=AsyncMock(return_value=catalog), call=AsyncMock())
    assert asyncio.run(
        discover(
            client,
            baseline,
            "synthetic",
            None,
            None,
            "dameng",
            from_pair=True,
            object_type="selected",
            directory_receipt=saved,
        )
    ) == ("source_selection_required", None)
    client.call.assert_not_called()


@pytest.mark.parametrize(
    "case",
    [
        "partial",
        "wrong_driver",
        "wrong_baseline",
        "failed",
        "bad_scope",
        "wrong_source",
        "explicit_source",
        "wrong_environment",
        "binding_driver",
        "unknown_service",
        "missing_directory",
        "same_service",
    ],
)
def test_directory_receipt_rejected_before_any_dispatch(case):
    catalog, baseline = fixture()
    client = SimpleNamespace(prepare=AsyncMock(return_value=catalog))
    saved = reviewed_directory(baseline)
    binding = saved["evidence_binding"]
    source = None
    if case == "wrong_source":
        binding["source_sha256"] = fingerprint("other")
    elif case == "explicit_source":
        source = fingerprint("other")
    elif case == "wrong_environment":
        binding["data_environment"] = "historical"
    elif case == "binding_driver":
        binding["driver"] = "sqlite"
    elif case == "unknown_service":
        binding["service_sha256"] = fingerprint("unknown")
    elif case == "missing_directory":
        del binding["directory_service_sha256"]
    elif case == "same_service":
        binding["service_sha256"] = binding["directory_service_sha256"]
    elif case == "partial":
        del saved["stop_reason"]
    elif case == "wrong_driver":
        saved["expected_driver"] = "sqlite"
    elif case == "wrong_baseline":
        saved["evidence_binding"]["baseline_sha256"] = fingerprint("other")
    elif case == "failed":
        saved["stop_reason"] = "revoked"
    elif case == "bad_scope":
        saved["scope"] = "declared_service_pair_only"
    assert asyncio.run(
        discover(
            client,
            baseline,
            "synthetic",
            source,
            None,
            "dameng",
            from_pair=True,
            object_type="selected",
            directory_receipt=saved,
        )
    ) == ("directory_receipt_mismatch", None)
    client.prepare.assert_not_called()


@pytest.mark.parametrize("preflight", [None, "max"])
@pytest.mark.parametrize(
    "change,reason",
    [
        ("stable", None),
        ("denied", "execution_risk"),
        ("missing", "preflight_evidence_mismatch"),
        ("remap", "directory_mapping_changed"),
        ("legacy_relation", None),
        ("column_drift", "mapped_schema_changed"),
        ("target_drift", "mapped_schema_changed"),
        ("target_stable", None),
        ("late_revocation", "access_view_mismatch"),
        ("service", "target_identity_changed"),
        ("revoked", "access_view_mismatch"),
    ],
)
def test_unversioned_mapping_checked_at_end(monkeypatch, preflight, change, reason):
    from scripts import check_capstone_schema as checker

    if not preflight and change in ("denied", "missing"):
        reason = None
    catalog, baseline = fixture()
    guards = {"expected_data_environment": "synthetic"}
    pair = [
        (["info", "directory"], "private-source", "private-directory-service", guards),
        (
            ["info", "search", "describe", "plan"],
            "private-source",
            "private-search-service",
            guards,
        ),
    ]
    monkeypatch.setattr(checker, "resolve_pair", AsyncMock(return_value=("ok", pair)))
    # Older search contracts do not support exact_table. Keep the unique result check.
    guard_fields = [
        "expected_data_environment",
        "expected_service_sha256",
        "expected_source_sha256",
    ]
    contracts = {
        key: dict(
            annotations=dict(
                readOnlyHint=True, destructiveHint=False, openWorldHint=False
            ),
            inputSchema=dict(type="object", properties=dict.fromkeys(fields, {})),
        )
        for key, fields in {
            "info": [],
            "search": [*guard_fields, "query", "limit", "refresh"],
            "describe": [*guard_fields, "table"],
            "plan": [*guard_fields, "request"],
        }.items()
    }
    table = "private.demo"
    external = change in ("target_drift", "target_stable")
    related = external or change == "legacy_relation"
    columns = [dict(name="id"), dict(name="value", data_type="NUMBER")]
    events = []

    async def call(key, args, current):
        assert args["expected_data_environment"] == "synthetic"
        events.append(key)
        service = "private-search-service"
        if key == "directory":
            service = "private-directory-service"
            second = len(events) > 1
            if second and change == "service":
                service = "other"
            if second and change == "revoked":
                current["progressive"]["access_view_id"] = "changed"
            ref = "private.other" if second and change == "remap" else table
            data = dict(
                object_types=[
                    dict(
                        object_type="entry",
                        queryable=True,
                        identity_fields=["id"],
                        exploration=dict(table=ref),
                    )
                ]
            )
            if external:
                data["object_types"].append(
                    dict(
                        object_type="other",
                        queryable=True,
                        identity_fields=["id"],
                        exploration=dict(table="private.other"),
                    )
                )
            if related:
                data["object_types"][0]["direct_relations"] = [
                    dict(
                        relation="self",
                        source_field="id",
                        source_field_present=True,
                        target_object_types=["other" if external else "entry"],
                        unavailable_target_types=[],
                        schema_status="schema_ready",
                    )
                ]
        elif key == "search":
            assert args["query"] == table and args["refresh"]
            assert "exact_table" not in args
            data = dict(
                total=1, next_offset=None, tables=[dict(table_ref=table, readable=True)]
            )
        elif key == "describe":
            final = events.count("directory") == 2
            data = dict(
                table_ref=args["table"], readable=True, columns=columns, primary_key=[]
            )
            if final and change == "column_drift":
                data["columns"] = [
                    dict(name="id"),
                    dict(name="value", data_type="TEXT"),
                ]
            if final and change == "target_drift" and args["table"] == "private.other":
                data["primary_key"] = ["id"]
            if final and change == "late_revocation":
                current["progressive"]["access_view_id"] = "changed"
        else:
            assert key == "plan"
            data = dict(
                query_executed=False,
                execution_plan=dict(data_query_executed=False),
                business_semantics_verified=False,
                request_sha256=fingerprint(args["request"]),
                outputs=["metric"],
                limit=1,
                scan_risk="unknown",
                query_ref="0" * 64,
                tables=[
                    dict(
                        alias="t",
                        table_ref=table,
                        primary_key=[],
                        schema_sha256=fingerprint([columns, []]),
                    )
                ],
            )
            if change != "missing":
                data["execution_allowed"] = change != "denied"
        origin = dict(
            source_instance="private-source",
            service_instance=service,
            data_environment="synthetic",
            driver="dameng",
        )
        return dict(structuredContent=dict(status="ok", provenance=origin, data=data))

    client = SimpleNamespace(
        prepare=AsyncMock(return_value=catalog),
        call=call,
        exact_contracts=AsyncMock(return_value=contracts),
    )

    def discover_entry(**options):
        return asyncio.run(
            discover(
                client,
                baseline,
                "synthetic",
                None,
                None,
                "dameng",
                from_pair=True,
                object_type="entry",
                relation="self" if related else None,
                **options,
            )
        )

    reviewed = None
    if preflight and change == "stable":
        reviewed = receipt(*discover_entry(numeric_field="value"))
        assert reviewed["stop_reason"] is None
        original = table
        table = "private.replacement"
        events.clear()
        assert discover_entry(
            preflight=preflight, numeric_field="value", schema_receipt=reviewed
        ) == ("schema_receipt_mismatch", None)
        assert events == ["directory", "search", "describe"]
        table = original
        events.clear()
    status, schema = discover_entry(
        preflight=preflight,
        numeric_field="value" if preflight else None,
        schema_receipt=reviewed,
    )
    report = receipt(status, schema, preflight=bool(preflight))
    expected_events = ["directory", "search", "describe"]
    if external:
        expected_events.append("describe")
    if preflight:
        expected_events.append("plan")
    if preflight and change in ("denied", "missing"):
        assert report["next_action"]
    else:
        expected_events.append("directory")
        if change not in ("remap", "service", "revoked"):
            expected_events.append("describe")
            if external:
                expected_events.append("describe")
    assert events == expected_events
    assert report["stop_reason"] == reason
    assert "private" not in json.dumps(report)
    if reason:
        assert schema is None and "request_sha256" not in report
    else:
        binding = report["evidence_binding"]
        if change == "legacy_relation":
            assert binding["target_field_checked"] is False
            assert binding["relationship_verified"] is False
        assert binding["directory_mapping_rechecked"] is True
        assert binding["mapped_schemas_rechecked"] is True
        assert binding["source_revision_bound"] is False


@pytest.mark.parametrize(
    "change,reason",
    [
        ("stable", "ok"),
        ("direction", "preflight_evidence_mismatch"),
        ("changed_target", "preflight_schema_mismatch"),
        ("changed_mapping", "foreign_key_mismatch"),
        ("duplicate", "foreign_key_ambiguous"),
        ("unbound", "preflight_schema_mismatch"),
    ],
)
def test_unversioned_foreign_key_recheck(change, reason):
    from scripts.check_capstone_schema import preflight_foreign_key

    source = dict(
        table_ref="d.x",
        columns=[dict(name="a"), dict(name="b")],
        primary_key=[],
        readable=True,
    )
    target = dict(
        table_ref="d.y", columns=[dict(name="z")], primary_key=["z"], readable=True
    )
    calls = []

    async def read(tool, **kw):
        calls.append(tool)
        if tool == "describe":
            if kw["table"] == "d.x":
                assert kw["include_foreign_keys"]
                name = "b" if change == "changed_mapping" and len(calls) > 3 else "a"
                relation = dict(
                    target_table="d.y",
                    pairs=[dict(source_column=name, target_column="z")],
                )
                return "ok", dict(
                    source,
                    foreign_key_scope="visible_outgoing_primary_keys",
                    foreign_keys=[relation]
                    * (2 if change == "duplicate" and len(calls) > 3 else 1),
                )
            assert kw["table"] == "d.y"
            if change == "changed_target" and len(calls) > 3:
                return "ok", dict(target, columns=[dict(name="z", data_type="VARCHAR")])
            return "ok", target
        assert tool == "prepare"
        (join,) = kw["request"]["joins"]
        assert (
            join["left"] == "t.a"
            and join["right"] == "r.z"
            and "additional_pairs" not in join
        )
        tables = [
            dict(
                alias=a,
                table_ref=t["table_ref"],
                primary_key=t["primary_key"],
                schema_sha256=fingerprint([t["columns"], t["primary_key"]]),
            )
            for a, t in (("t", source), ("r", target))
        ]
        if change == "unbound":
            tables[1]["schema_sha256"] = "0" * 64
        return "ok", dict(
            request_sha256=fingerprint(kw["request"]),
            query_executed=False,
            execution_plan=dict(data_query_executed=False),
            execution_allowed=True,
            outputs=["joined_rows"],
            business_semantics_verified=False,
            limit=1,
            scan_risk="unknown",
            query_ref="1" * 64,
            tables=tables,
            join_review=dict(
                cardinality_verified=False,
                edges=[
                    dict(
                        confirmed_foreign_key_direction=None
                        if change == "direction"
                        else "left_to_right",
                        key_coverage=dict(right=dict(match="full")),
                    )
                ],
            ),
        )

    status, proof = asyncio.run(
        preflight_foreign_key(read, "describe", "prepare", source, "d.y", recheck=True)
    )
    assert status == reason
    if reason == "ok":
        assert proof["mapping_rechecked"] and proof["field_pairs"] == 1
        assert calls == ["describe", "describe", "prepare", "describe", "describe"]
        assert "d.y" not in json.dumps(proof) and "query_ref" not in proof
    else:
        assert proof is None


@pytest.mark.parametrize(
    "reason",
    [
        "source_table_not_discovered",
        "source_table_ambiguous",
        "source_not_connected",
        "object_schema_not_supported",
        "private_driver_message",
    ],
)
def test_unavailable_object_preserves_safe_recovery_guidance(reason):
    from scripts.capstone_metadata import object_mapping

    data = dict(
        object_types=[dict(object_type="entry", queryable=False, reason=reason)]
    )
    status, mapping = object_mapping(data, "entry", None)
    assert mapping is None
    assert status == (
        "object_type_unavailable" if reason.startswith("private") else reason
    )
    report = receipt(status, mapping)
    assert report["next_action"] and "private" not in json.dumps(report)
    assert "table_sha256" not in report


@pytest.mark.parametrize(
    "types,keys,reason",
    [
        (["DECIMAL(18,2)", "DATE", "TIME"], [], "ok"),
        (["NUMBER", "TIMESTAMP(6)"], ["x0"], "numeric_identity_requires_review"),
        (["INT", "REAL", "DATETIME"], ["x0"], "field_not_unique"),
        (["INT", "DATE", "TIMESTAMP"], [], "field_not_unique"),
        (["INT", "TIME"], [], "no_matching_fields"),
        (["INT", "DATE", None], [], "field_type_unavailable"),
    ],
)
def test_selection_by_declared_type(types, keys, reason):
    from scripts.check_capstone_schema import match_fields

    schema = dict(
        columns=[dict(name=f"x{i}", data_type=t) for i, t in enumerate(types)],
        primary_key=keys,
    )
    status, fields = match_fields(schema, dict(numeric=None, time=None))
    assert status == reason
    assert fields == ({"numeric": "x0", "time": "x1"} if reason == "ok" else None)


@pytest.mark.parametrize(
    "types,keys",
    [
        (["NUMBER(18,2)", "TIMESTAMP(9)", "TIME"], []),
        (["BIGINT", "DATE"], ["x0"]),
        (["REAL", "FLOAT", "DATE", "DATETIME"], []),
        (["TEXT", "TIME(3)"], []),
        (["DECIMAL", "TIMESTAMP", ""], []),
    ],
)
def test_native_hints_agree_with_independent_field_selection(types, keys):
    native = pytest.importorskip("epri_query.database.field_candidates")
    from scripts.check_capstone_schema import match_fields

    schema = dict(
        columns=[dict(name=f"x{i}", data_type=t) for i, t in enumerate(types)],
        primary_key=keys,
        readable=True,
    )
    hints = native.field_candidates(schema)
    for kind, role in (("numeric", "numeric"), ("time", "calendar")):
        status, fields = match_fields(schema, {kind: None})
        assert (
            hints[role]["status"]
            == {
                "ok": "unique",
                "field_type_unavailable": "incomplete_types",
                "no_matching_fields": "none",
                "field_not_unique": "multiple",
                "numeric_identity_requires_review": "primary_key",
            }[status]
        )
        assert hints[role].get("column") == (fields and fields[kind])


@pytest.mark.parametrize(
    "terms,driver,change",
    [
        (["x"], "sqlite", {}),
        (["x"], "dameng", {}),
        (["x1"], "sqlite", {"count": True}),
        (["x1"], "sqlite", {"column": "x2"}),
        (["x1"], "dameng", {"matched_on": ["column_comment"]}),
        (["x1", "extra"], "sqlite", {"matched_on": ["column_name", "column_comment"]}),
        (["extra"], "dameng", {"column": "label", "matched_on": ["column_comment"]}),
        (["extra"], "dameng", {"column": "key", "matched_on": ["column_comment"]}),
    ],
)
def test_reject_unsubstantiated_unique_hint(terms, driver, change):
    from scripts.capstone_field_terms import verified_hints

    hit = dict(status="unique", count=1, column="x1", matched_on=["column_name"])
    hit.update(change)
    schema = dict(
        columns=[
            dict(name="x1", data_type="REAL"),
            dict(name="x2", data_type="INTEGER"),
            dict(name="key", data_type="INT"),
            dict(name="label", data_type="TEXT"),
        ],
        primary_key=["key"],
        field_matches=dict(
            numeric=hit, missing_type_count=0, business_semantics_verified=False
        ),
    )
    assert verified_hints(schema, {"numeric": terms}, driver) is None
