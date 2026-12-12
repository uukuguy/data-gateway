"""Relation availability follows the authorized schema, without sampling rows."""

from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from dataclasses import replace

from epri_catalog.service import CatalogService


class RelationDiscoveryTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = Path(directory.name) / "schema.sqlite"
        self.db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(self.db.close)
        self.db.executescript("""
            CREATE TABLE sg_dev_acline_b(ID TEXT, NAME TEXT, START_ST_ID TEXT);
            CREATE TABLE SG_CON_SUBSTATION_B(ID TEXT, NAME TEXT, PG_ID TEXT);
            CREATE TABLE SG_CON_PLANT_B(ID TEXT, NAME TEXT);
            CREATE TABLE SG_CON_PWRGRID_B(ID TEXT);
        """)
        self.service = CatalogService(
            dict(
                driver="sqlite",
                source_id="fixture",
                data_path=str(path),
                schemas=["main"],
                catalog_schema="main",
                allowed_tables=[
                    "main.SG_DEV_ACLINE_B",
                    "main.SG_CON_SUBSTATION_B",
                    "main.SG_CON_PWRGRID_B",
                ],
            )
        )

    def discover(self):
        backend = self.service.backend
        with patch.object(
            backend, "query_records", side_effect=AssertionError("row access")
        ) as read:
            response = self.service.discover_business_objects()
        read.assert_not_called()
        self.assertEqual(response["status"], "ok", response["error"])
        data = response["data"]
        self.assertFalse(data["measurement_availability_verified"])
        types = {t["object_type"]: t for t in data["object_types"]}
        return types, data["source_revision"]

    def test_partial_targets_missing_fields_and_schema_change(self):
        types, before = self.discover()
        self.assertTrue(types["line"]["queryable"])
        self.assertEqual(types["line"]["exploration"]["table"], "main.sg_dev_acline_b")
        start, end = types["line"]["direct_relations"]
        self.assertEqual(start["schema_status"], "targets_incomplete")
        self.assertEqual(
            start["unavailable_target_types"],
            [dict(object_type="plant", reason="source_table_not_discovered")],
        )
        self.assertEqual(end["schema_status"], "relation_field_missing")
        self.assertFalse(end["source_field_present"])
        edge = types["substation"]["direct_relations"][0]
        self.assertEqual(edge["schema_status"], "targets_unavailable")
        self.assertEqual(
            edge["unavailable_target_types"][0]["reason"], "object_schema_not_supported"
        )
        self.db.execute("ALTER TABLE SG_CON_PWRGRID_B ADD COLUMN NAME TEXT")
        current, after = self.discover()
        self.assertNotEqual(before, after)
        edge = current["substation"]["direct_relations"][0]
        self.assertEqual(edge["schema_status"], "schema_ready")
        self.assertFalse(edge["relationship_verified"])
        self.assertEqual(
            self.service.discover_business_objects(expected_source_revision=before)[
                "error"
            ]["reason"],
            "source_revision_mismatch",
        )

    def test_ambiguous_mapping_is_local_to_affected_type(self):
        backend = self.service.backend
        tables = backend._catalog()
        line = next(t for t in tables if t.name == "sg_dev_acline_b")
        with patch.object(
            backend,
            "_catalog",
            return_value=[*tables, replace(line, name=line.name.upper())],
        ):
            types, _ = self.discover()
            self.assertFalse(types["line"]["queryable"])
            self.assertEqual(types["line"]["reason"], "source_table_ambiguous")
            self.assertTrue(types["substation"]["queryable"])
