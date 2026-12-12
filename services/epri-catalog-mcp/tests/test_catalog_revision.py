"""SQLite-backed directory responses carry comparable source evidence."""

from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from epri_catalog.service import CatalogService


class CatalogRevisionTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "source.db"
        self.writer = sqlite3.connect(self.path, isolation_level=None)
        self.addCleanup(self.writer.close)
        self.writer.executescript("""
            PRAGMA journal_mode=WAL;
            PRAGMA wal_autocheckpoint=0;
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT PRIMARY KEY, NAME TEXT, PARENT_ID TEXT);
            INSERT INTO SG_CON_PWRGRID_B VALUES('g1','North',NULL),('g2','South','g1');
            PRAGMA wal_checkpoint(TRUNCATE);
        """)
        self.service = CatalogService(
            dict(
                driver="sqlite",
                source_id="fixture",
                schemas=["main"],
                catalog_schema="main",
                data_path=str(self.path),
                allowed_tables=["main.SG_CON_PWRGRID_B"],
            )
        )

    def update(self):
        before = self.path.stat()
        self.writer.execute("UPDATE SG_CON_PWRGRID_B SET NAME='East' WHERE ID='g2'")
        self.assertEqual(before.st_mtime_ns, self.path.stat().st_mtime_ns)

    def test_wal_invalidates_object_and_table_evidence(self):
        first = self.service.find_business_objects("grid")["data"]
        schema = self.service.describe_data_table("main.SG_CON_PWRGRID_B")["data"]
        self.assertRegex(first["source_revision"], r"^sqlite-v1:[0-9a-f]{64}$")
        self.assertEqual(first["source_revision"], schema["source_revision"])
        self.update()
        current = self.service.find_business_objects("grid")["data"]
        self.assertNotEqual(first["source_revision"], current["source_revision"])
        self.assertNotIn(str(self.path), str(current))

    def test_change_during_read_discards_results(self):
        find = self.service.objects.find

        def changing(*args):
            result = find(*args)
            self.update()
            return result

        with patch.object(self.service.objects, "find", changing):
            packet = self.service.find_business_objects("grid")
        self.assertEqual(packet["data"], {})
        self.assertEqual(packet["error"]["reason"], "source_changed")

    def test_static_information_does_not_claim_a_source_revision(self):
        with patch.object(
            self.service.backend.driver, "cache_identity", side_effect=AssertionError
        ):
            for packet in (
                self.service.describe_service(),
                self.service.discover_region_scopes(),
                self.service.resolve_region_scope("华北"),
            ):
                self.assertEqual(packet["status"], "ok")
                self.assertNotIn("source_revision", packet["data"])

    def test_next_page_requires_same_revision_before_search(self):
        first = self.service.search_data_catalog(limit=1)["data"]
        guard = dict(expected_source_revision=first["source_revision"])
        current = self.service.search_data_catalog(limit=1, offset=1, **guard)
        self.assertEqual(current["status"], "ok", current)
        self.update()
        with patch.object(self.service.semantic, "search") as search:
            stale = self.service.search_data_catalog(limit=1, offset=1, **guard)
            search.assert_not_called()
        self.assertEqual(stale["data"], {})
        self.assertEqual(stale["error"]["reason"], "source_revision_mismatch")
        self.assertEqual(stale["error"]["scope"]["next_action"], "restart_evidence")

    def test_unsupported_revision_cannot_silently_downgrade(self):
        driver = self.service.backend.driver
        with (
            patch.object(driver, "name", "dameng"),
            patch.object(driver, "cache_identity") as identity,
        ):
            packet = self.service.search_data_catalog(
                expected_source_revision="previous"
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
