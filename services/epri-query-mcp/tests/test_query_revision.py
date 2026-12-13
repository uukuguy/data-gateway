"""Changing SQLite evidence must never be returned under the previous query binding."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from epri_query.database.drivers import DBAPISession, SQLiteDriver
from epri_query.service import QueryService
from epri_query.errors import SourceError


class RevisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "measurements.db"
        self.writer = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE readings(ID INTEGER PRIMARY KEY, VALUE INTEGER);
            INSERT INTO readings VALUES(1, 12), (2, 30);
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        self.service = QueryService(
            dict(
                driver="sqlite",
                source_id="synthetic",
                data_path=str(self.path),
                schemas=["main"],
                allowed_tables=["main.readings"],
            )
        )
        self.request = dict(table="main.readings", columns=["t.ID", "t.VALUE"])
        self.ref = self.prepare()

    def prepare(self):
        return self.service.prepare_data_query(self.request)["data"]["query_ref"]

    def update(self):
        before = self.path.stat()
        self.writer.execute("UPDATE readings SET VALUE=VALUE+1 WHERE ID=1")
        self.assertEqual(before.st_mtime_ns, self.path.stat().st_mtime_ns)
        self.assertEqual(before.st_size, self.path.stat().st_size)

    def test_optional_preflight_policy_is_discoverable_and_enforced_before_compilation(
        self,
    ):
        config = self.service.settings.model_dump()
        strict = QueryService({**config, "require_query_ref": True})
        self.assertTrue(strict.describe_service()["data"]["require_query_ref"])
        self.assertFalse(self.service.describe_service()["data"]["require_query_ref"])
        self.assertEqual(self.service.execute_data_query(self.request)["status"], "ok")
        with (
            patch.object(strict.exploration, "query") as query,
            patch.object(strict.backend.driver, "cache_identity") as identity,
        ):
            for kwargs in (
                {},
                {"expected_query_ref": None},
                {"expected_query_ref": "  "},
            ):
                result = strict.execute_data_query(self.request, **kwargs)
                self.assertEqual(result["status"], "error")
                self.assertEqual(result["data"], {})
                self.assertEqual(result["error"]["reason"], "query_ref_required")
                scope = result["error"]["scope"]
                self.assertIs(scope["executed"], False)
                self.assertIs(scope["source_accessed"], False)
                self.assertEqual(scope["next_action"], "prepare_again")
            query.assert_not_called()
            identity.assert_not_called()
        plan = strict.prepare_data_query(self.request)["data"]
        self.assertEqual(
            strict.execute_data_query(self.request, plan["query_ref"])["status"], "ok"
        )
        self.update()
        stale = strict.execute_data_query(self.request, plan["query_ref"])
        self.assertEqual(stale["error"]["reason"], "invalid_request")
        self.assertFalse(stale["error"]["scope"]["executed"])

    def test_wal_commit_invalidates_old_binding_before_read(self):
        self.update()
        result = self.service.execute_data_query(self.request, self.ref)
        self.assertEqual(result["status"], "error")
        self.assertIs(result["error"]["scope"]["executed"], False)
        self.assertEqual(result["data"], {})
        self.assertEqual(result["error"]["reason"], "invalid_request")
        self.assertEqual(
            result["error"]["scope"],
            {
                "path": "/expected_query_ref",
                "executed": False,
                "next_action": "prepare_again",
            },
        )
        new = self.prepare()
        self.assertNotEqual(self.ref, new)
        rows = self.service.execute_data_query(self.request, new)["data"]["rows"]
        self.assertEqual(sum(row["t.VALUE"] for row in rows), 43)
        self.assertEqual(self.prepare(), new)

    def test_queue_exhaustion_rejects_before_read(self):
        with (
            patch.object(self.service, "lock") as lock,
            patch.object(self.service.exploration, "query") as query,
        ):
            lock.acquire.return_value = False
            result = self.service.execute_data_query(self.request, self.ref)
            query.assert_not_called()
            lock.release.assert_not_called()
        self.assertEqual(result["error"]["reason"], "service_busy")
        self.assertIs(result["error"]["scope"]["executed"], False)

    def test_commit_during_preflight_discards_plan(self):
        driver = self.service.backend.driver
        explain = driver.query_plan

        def changing(*args):
            plan = explain(*args)
            self.update()
            return plan

        with patch.object(driver, "query_plan", changing):
            result = self.service.prepare_data_query(self.request)
        self.assertEqual(result["data"], {})
        self.assertEqual(result["error"]["reason"], "source_changed")
        self.assertIs(result["error"]["scope"]["executed"], False)

    def test_commit_during_read_discards_rows(self):
        read = DBAPISession.read

        def changing(session, sql, *args, **kwargs):
            rows = read(session, sql, *args, **kwargs)
            if 'AS "t.VALUE"' in sql:
                self.update()
            return rows

        with patch.object(DBAPISession, "read", changing):
            result = self.service.execute_data_query(self.request, self.ref)
        self.assertEqual(result["data"], {})
        self.assertEqual(result["error"]["reason"], "source_changed")
        self.assertIs(result["error"]["scope"]["executed"], True)

    def test_split_source_tracks_wal_of_both_files(self):
        metadata = self.path.with_name("metadata.db")
        with closing(sqlite3.connect(metadata, isolation_level=None)) as db:
            db.executescript("PRAGMA journal_mode=WAL; CREATE TABLE meta(ID INTEGER);")
            driver = SQLiteDriver(self.path, metadata)
            initial = driver.cache_identity()
            db.execute("INSERT INTO meta VALUES(1)")
            revised = driver.cache_identity()
            self.assertNotEqual(initial, revised)
            self.update()
            self.assertNotEqual(revised, driver.cache_identity())

    def test_different_queries_share_only_the_source_revision(self):
        summary = dict(
            table="main.readings",
            aggregates=[{"op": "sum", "field": "t.VALUE", "as": "total"}],
        )
        raw = self.service.prepare_data_query(self.request)["data"]
        plan = self.service.prepare_data_query(summary)["data"]
        result = self.service.execute_data_query(summary, plan["query_ref"])["data"]
        self.assertNotEqual(raw["query_ref"], plan["query_ref"])
        self.assertRegex(raw["source_revision"], r"^sqlite-v1:[0-9a-f]{64}$")
        self.assertEqual(raw["source_revision"], plan["source_revision"])
        self.assertEqual(result["source_revision"], plan["source_revision"])
        self.writer.execute("UPDATE readings SET VALUE=42-VALUE")
        changed = self.service.execute_data_query(summary)["data"]
        self.assertEqual(result["rows"], changed["rows"])
        self.assertNotEqual(result["source_revision"], changed["source_revision"])

    def test_connection_identity_is_not_a_data_revision(self):
        with patch.object(self.service.backend.driver, "name", "dameng"):
            data = self.service.prepare_data_query(self.request)["data"]
        self.assertIn("query_ref", data)
        self.assertNotIn("source_revision", data)

    def test_catalog_revision_binds_preflight_and_execution(self):
        revision = self.service.search_data_catalog()["data"]["source_revision"]
        guard = dict(expected_source_revision=revision)
        plan = self.service.prepare_data_query(self.request, **guard)["data"]
        result = self.service.execute_data_query(
            self.request, plan["query_ref"], **guard
        )
        self.assertEqual(result["data"]["source_revision"], revision)
        self.update()
        with patch.object(self.service.backend.driver, "session") as session:
            for packet in (
                self.service.prepare_data_query(self.request, **guard),
                self.service.execute_data_query(self.request, **guard),
                self.service.describe_data_table("main.readings", **guard),
            ):
                self.assertEqual(packet["data"], {})
                self.assertEqual(packet["error"]["reason"], "source_revision_mismatch")
                self.assertIs(packet["error"]["scope"]["executed"], False)
            session.assert_not_called()

    def test_unverifiable_revision_stops_before_query_compilation(self):
        driver = self.service.backend.driver
        with (
            patch.object(driver, "name", "dameng"),
            patch.object(driver, "cache_identity") as identity,
        ):
            packet = self.service.prepare_data_query(
                self.request, expected_source_revision="previous"
            )
            identity.assert_not_called()
        self.assertEqual(packet["error"]["reason"], "source_revision_unavailable")

    def test_revision_mode_is_discoverable_without_source_access(self):
        driver = self.service.backend.driver
        with patch.object(driver, "cache_identity", side_effect=AssertionError):
            for name, expected in (("sqlite", "sqlite-v1"), ("dameng", "unavailable")):
                with patch.object(driver, "name", name):
                    data = self.service.describe_service()["data"]
                    self.assertEqual(data["source_revision_mode"], expected)
                    self.assertNotIn("source_revision", data)

    def test_stable_connection_cannot_reuse_plan_after_projection_change(self):
        driver = self.service.backend.driver
        request = {"table": "main.readings"}
        with (
            patch.object(driver, "name", "dameng"),
            patch.object(driver, "cache_identity", return_value={"server": "fixed"}),
            patch.object(driver, "query_plan", None),
        ):
            first = self.service.prepare_data_query(request)["data"]
            self.assertEqual(first["outputs"], ["t.ID", "t.VALUE"])
            self.writer.execute("ALTER TABLE readings ADD COLUMN EXTRA TEXT")
            stale = self.service.execute_data_query(request, first["query_ref"])
            self.assertEqual(stale["data"], {})
            self.assertEqual(stale["error"]["scope"]["next_action"], "prepare_again")
            self.assertIs(stale["error"]["scope"]["executed"], False)
            fresh = self.service.prepare_data_query(request)["data"]
            self.assertEqual(fresh["outputs"], ["t.ID", "t.VALUE", "t.EXTRA"])
            self.assertNotIn("source_revision", fresh)
            self.assertNotEqual(first["query_ref"], fresh["query_ref"])
            self.assertEqual(
                self.service.execute_data_query(request, fresh["query_ref"])["status"],
                "ok",
            )

    def test_joined_table_type_change_invalidates_same_named_output(self):
        self.writer.execute("CREATE TABLE details(ID INTEGER, LABEL TEXT)")
        config = self.service.settings.model_dump()
        service = QueryService({**config, "allowed_tables": ["main.*"]})
        driver = service.backend.driver
        request = dict(
            table="main.readings",
            columns=["t.ID", "d.LABEL"],
            joins=[
                dict(
                    table="main.details",
                    alias="d",
                    left="t.ID",
                    right="d.ID",
                    kind="left",
                )
            ],
        )
        with (
            patch.object(driver, "name", "dameng"),
            patch.object(driver, "cache_identity", return_value={"server": "fixed"}),
            patch.object(driver, "query_plan", None),
        ):
            first = service.prepare_data_query(request)["data"]
            self.writer.executescript(
                "DROP TABLE details; CREATE TABLE details(ID INTEGER, LABEL INTEGER);"
            )
            stale = service.execute_data_query(request, first["query_ref"])
            self.assertEqual(stale["status"], "error")
            self.assertEqual(stale["error"]["scope"]["path"], "/expected_query_ref")
            fresh = service.prepare_data_query(request)["data"]
            self.assertEqual(first["outputs"], fresh["outputs"])
            self.assertNotEqual(first["query_ref"], fresh["query_ref"])

    def test_unversioned_table_replaced_by_view_invalidates_query_ref(self):
        driver = self.service.backend.driver
        with (
            patch.object(driver, "name", "dameng"),
            patch.object(driver, "cache_identity", return_value={"server": "fixed"}),
            patch.object(driver, "query_plan", None),
        ):
            self.writer.executescript(
                "DROP TABLE readings; CREATE TABLE readings(ID INTEGER, VALUE INTEGER);"
            )
            before = self.prepare()
            self.writer.executescript(
                "ALTER TABLE readings RENAME TO old_readings;"
                "CREATE VIEW readings AS SELECT ID, VALUE FROM old_readings;"
            )
            response = self.service.execute_data_query(self.request, before)
            self.assertEqual(response["status"], "error")
            self.assertIs(response["error"]["scope"]["executed"], False)

    def test_missing_field_identifies_request_location_without_guessing(self):
        for changes, path in (
            (dict(columns=["t.ID", "t.OLD"]), "columns/1"),
            (
                dict(filters=[dict(field="t.OLD", op="eq", value="private")]),
                "filters/0/field",
            ),
            (
                dict(aggregates=[{"op": "max", "field": "t.OLD", "as": "n"}]),
                "aggregates/0/field",
            ),
            (
                dict(
                    group_by=["t.OLD"],
                    aggregates=[{"op": "count", "field": "*", "as": "n"}],
                ),
                "group_by/0",
            ),
            (
                dict(
                    joins=[
                        dict(
                            table="main.readings",
                            alias="d",
                            left="t.ID",
                            right="d.OLD",
                            kind="left",
                        )
                    ]
                ),
                "joins/0/right",
            ),
        ):
            with self.subTest(path=path):
                packet = self.service.execute_data_query(
                    dict(table="main.readings", **changes)
                )
                scope = packet["error"]["scope"]
                self.assertEqual(scope["path"], "/request/" + path)
                self.assertFalse(scope["executed"])
                self.assertNotIn("private", str(scope))
                self.assertNotIn("suggestion", scope)
                action = scope["next_action"]
                self.assertEqual(action["tool"], "describe_data_table")
                self.assertEqual(action["arguments"], {"table": "main.readings"})

    def test_unknown_alias_does_not_guess_table(self):
        packet = self.service.prepare_data_query(
            dict(table="main.readings", columns=["other.ID"])
        )
        scope = packet["error"]["scope"]
        self.assertEqual(scope["path"], "/request/columns/0")
        self.assertEqual(scope["next_action"], "review_aliases")


class DamengSchemaTests(unittest.TestCase):
    def test_one_statement_join_check_without_source_revision(self):
        service = QueryService(dict(
            driver="dameng", source_id="synthetic", credentials_file="unused",
            schemas=["DEMO"], allowed_tables=["DEMO.X"], require_query_ref=False,
        ))
        request = dict(table="DEMO.X", joins=[
            dict(table="DEMO.X", alias="p", left="t.A", right="p.A", kind="inner")
        ], filters=[dict(field="p.B", op="eq", value=5), dict(field="t.A", op="gt", value=1)])
        driver = service.backend.driver
        statements = []

        def read(sql, params, max_rows):
            if "FROM ALL_TABLES" in sql:
                return [dict(OWNER="DEMO", TABLE_NAME="X", NUM_ROWS=30)]
            if "FROM ALL_VIEWS" in sql:
                return []
            if "FROM ALL_TAB_COLUMNS" in sql:
                return [dict(COLUMN_NAME=k, DATA_TYPE="NUMBER", NULLABLE="N") for k in "AB"]
            if "FROM ALL_CONSTRAINTS" in sql:
                return [dict(COLUMN_NAME=k) for k in "AB"]
            statements.append((sql, params))
            return [dict(base_rows="3", base_nonnull="3", base_distinct="3",
                         joined_rows="4", t_nonnull="4", t_distinct="2")]

        with (patch.object(driver, "_load_credentials", return_value=dict(server="fixture",port=1234,user="reader")),
              patch.object(driver, "session") as session):
            session.return_value.__enter__.return_value.read.side_effect = read
            hint = service.prepare_data_query(request)["data"]["join_review"]["coverage_projection"]
            probe = {**request, **hint}
            self.assertEqual(service.execute_data_query(probe)["error"]["reason"], "query_ref_required")
            plan = service.prepare_data_query(probe)["data"]
            self.assertNotIn("source_revision", plan)
            self.assertEqual(statements, [])
            result = service.execute_data_query(probe, plan["query_ref"])["data"]
            self.assertEqual(len(statements), 1)
            sql, params = statements[0]
            self.assertIn(" CROSS JOIN ", sql)
            self.assertEqual(sql.count('GROUP BY "t"."A","t"."B"'), 2)
            self.assertEqual(params, [1,5,1,0,2])
            coverage = result["join_review"]["base_key_coverage"]
            self.assertEqual(coverage["missing_base_rows"], 1)
            self.assertFalse(coverage["transaction_snapshot_verified"])
            probe["joins"][0]["additional_pairs"] = [dict(left="t.B", right="p.B")]
            denied = service.execute_data_query(probe, plan["query_ref"])
            self.assertFalse(denied["error"]["scope"]["executed"])
            self.assertEqual(len(statements), 1)
            sql, bound, updated, _ = service.exploration._compile(probe)
            self.assertIn(' ON "t"."A"="p"."A" AND "t"."B"="p"."B" WHERE ', sql)
            self.assertEqual(bound, [1,5,1])
            self.assertEqual(updated["join_review"]["edges"][0]["key_coverage"]["right"]["match"], "full")

    def test_changed_precision_and_missing_metadata_stop_before_data_sql(self):
        service = QueryService(
            dict(
                driver="dameng",
                source_id="synthetic",
                credentials_file="unused",
                schemas=["DEMO"],
                allowed_tables=["DEMO.READINGS"],
            )
        )
        driver = service.backend.driver
        request = dict(table="DEMO.READINGS", columns=["t.AMOUNT"])
        column = dict(
            COLUMN_NAME="AMOUNT",
            DATA_TYPE="NUMBER",
            DATA_PRECISION=12,
            DATA_SCALE=2,
            NULLABLE="Y",
        )
        metadata = [column]
        queries = []

        def read(sql, params, max_rows):
            if "FROM ALL_TABLES" in sql:
                return [dict(OWNER="DEMO", TABLE_NAME="READINGS", NUM_ROWS=100)]
            if "FROM ALL_VIEWS" in sql or "FROM ALL_CONSTRAINTS" in sql:
                return []
            if "FROM ALL_TAB_COLUMNS" in sql:
                self.assertEqual(params, ["DEMO", "READINGS"])
                return metadata
            queries.append(sql)
            return []

        with (
            patch.object(
                driver,
                "_load_credentials",
                return_value=dict(server="fixture", port=1234, user="reader"),
            ),
            patch.object(driver, "session") as session,
        ):
            session.return_value.__enter__.return_value.read.side_effect = read
            first = service.prepare_data_query(request)["data"]
            original = service.describe_data_table("DEMO.READINGS")
            self.assertEqual(original["data"]["columns"][0]["scale"], 2)
            column["DATA_SCALE"] = 4
            refreshed = service.describe_data_table("DEMO.READINGS")
            self.assertEqual(refreshed["data"]["columns"][0]["scale"], 4)
            self.assertEqual(original["data"]["columns"][0]["scale"], 2)
            denied = service.execute_data_query(request, first["query_ref"])
            self.assertEqual(denied["error"]["scope"]["path"], "/expected_query_ref")
            metadata.clear()
            for include_keys in (False, True):
                missing = service.describe_data_table(
                    "DEMO.READINGS", include_foreign_keys=include_keys
                )
                self.assertEqual(missing["error"]["reason"], "schema_unavailable")
                self.assertEqual(missing["data"], {})
                self.assertFalse(missing["error"]["scope"]["executed"])
            unavailable = service.prepare_data_query(
                dict(
                    table="DEMO.READINGS",
                    aggregates=[{"op": "count", "field": "*", "as": "n"}],
                )
            )
            self.assertEqual(unavailable["error"]["reason"], "schema_unavailable")
            self.assertIs(unavailable["error"]["scope"]["executed"], False)
            self.assertEqual(queries, [])

    def test_post_read_verification_never_replays_or_returns_unverified_rows(self):
        for change in ("stable", "scale", "missing", "failure", "timeout"):
            with self.subTest(change=change):
                service = QueryService(
                    dict(
                        driver="dameng",
                        source_id="synthetic",
                        credentials_file="unused",
                        schemas=["DEMO"],
                        allowed_tables=["DEMO.*"],
                    )
                )
                driver = service.backend.driver
                request = dict(
                    table="DEMO.T",
                    columns=["t.ID", "j.ID"],
                    joins=[
                        dict(
                            table="DEMO.J",
                            alias="j",
                            left="t.ID",
                            right="j.ID",
                            kind="left",
                        )
                    ],
                )
                queries = []
                checks = []

                def read(sql, params, max_rows):
                    if "WHERE (OWNER=?" in sql:
                        checks.append((params, max_rows))
                    if "FROM ALL_TABLES" in sql:
                        return [
                            dict(OWNER="DEMO", TABLE_NAME=t, NUM_ROWS=10)
                            for t in ("T", "J")
                        ]
                    if "FROM ALL_VIEWS" in sql or "FROM ALL_CONSTRAINTS" in sql:
                        return []
                    if "FROM ALL_TAB_COLUMNS" in sql:
                        after = queries and params[1] == "J"
                        if after and change == "timeout":
                            raise SourceError("query_timeout", "verification timed out")
                        if after and change == "failure":
                            raise ConnectionError("private details")
                        if after and change == "missing":
                            return []
                        return [
                            dict(
                                COLUMN_NAME="ID",
                                DATA_TYPE="NUMBER",
                                DATA_SCALE=2 if after and change == "scale" else 0,
                            )
                        ]
                    queries.append(sql)
                    return [{"t.ID": 1, "j.ID": 1}]

                with (
                    patch.object(
                        driver, "cache_identity", return_value={"server": "fixed"}
                    ),
                    patch.object(driver, "session") as session,
                ):
                    session.return_value.__enter__.return_value.read.side_effect = read
                    plan = service.prepare_data_query(request)["data"]
                    result = service.execute_data_query(request, plan["query_ref"])
                self.assertEqual(len(queries), 1)
                self.assertEqual(checks, [(["DEMO", "T", "DEMO", "J"], 2)] * 4)
                if change == "stable":
                    self.assertEqual(result["data"]["returned_rows"], 1)
                    self.assertTrue(result["data"]["schema_rechecked"])
                    self.assertFalse(
                        result["provenance"]["transaction_snapshot_verified"]
                    )
                else:
                    self.assertEqual(result["data"], {})
                    self.assertIs(result["error"]["scope"]["executed"], True)
                    self.assertEqual(
                        result["error"]["reason"],
                        "source_changed"
                        if change == "scale"
                        else "schema_recheck_failed",
                    )
                    self.assertTrue(result["error"]["scope"]["rows_discarded"])
                    self.assertNotIn("private details", str(result))
