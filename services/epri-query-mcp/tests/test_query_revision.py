"""Changing SQLite evidence must never be returned under the previous query binding."""

from contextlib import closing
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from epri_query.database.drivers import DBAPISession, SQLiteDriver
from epri_query.service import QueryService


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
