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
        self.assertEqual(start["target_field"], "ID")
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
            self.assertEqual(self.service.semantic.search(types["line"]["label"])["tables"], [])
            self.assertTrue(types["substation"]["queryable"])

    def test_semantic_search_and_links_follow_configured_object_schema(self):
        backend = self.service.backend
        types, revision = self.discover()
        line = types["line"]
        table = line["exploration"]["table"]
        catalog = backend._catalog()
        physical = next(t for t in catalog if t.key == table)
        other = replace(physical, schema="SG_DATACENTER", name=physical.name.upper())
        with patch.object(backend, "_catalog", return_value=[*catalog, other]), patch.object(
            backend, "query_records", side_effect=AssertionError("row access")
        ):
            results = self.service.search_data_catalog(
                query=line["label"], expected_source_revision=revision
            )["data"]["tables"]
            self.assertEqual([item["table_ref"] for item in results], [table])
            detail = self.service.describe_data_table(
                table=table, expected_source_revision=revision
            )["data"]
            self.assertEqual(detail["registered_business_objects"], results[0]["registered_business_objects"])
            self.assertEqual(detail["registered_business_objects"][0]["object_type"], "line")
            start = next(c for c in detail["columns"] if c["name"] == "START_ST_ID")
            edge, = start["gateway_relations"]
            self.assertEqual(edge["relation"], "start_station")
            self.assertEqual(edge["target_field"], line["direct_relations"][0]["target_field"])
            self.assertEqual(edge["target_object_types"], line["direct_relations"][0]["target_object_types"])
            self.assertTrue(all(t.startswith("main.") for t in edge["target_tables"]))
            self.assertFalse(edge["cardinality_verified"])
            self.assertFalse(detail["business_semantics_verified"])

    def test_evidence_preserves_physical_spelling_across_object_reads(self):
        self.db.execute("INSERT INTO sg_dev_acline_b VALUES ('a','A','b')")
        self.db.execute("INSERT INTO SG_CON_SUBSTATION_B VALUES ('b','B',NULL)")
        table = self.discover()[0]["line"]["exploration"]["table"]
        found, = self.service.find_business_objects("line")["data"]["objects"]
        detail = self.service.get_business_object(found["object_ref"])["data"]
        edge, = detail["relations"]
        reverse = self.service.find_related_objects(
            edge["targets"][0]["object_ref"], "line", "start_station"
        )["data"]
        for item in (found, detail["object"], reverse["objects"][0]):
            self.assertEqual(item["exploration"]["table"], table)
            self.assertEqual(item["source_evidence"]["table"], table)
        for link in (edge, reverse):
            self.assertEqual(link["source_evidence"]["table"], table)

    def test_unversioned_discovery_refreshes_cached_columns(self):
        driver = self.service.backend.driver
        # Model a driver whose cache identity names a connection, not a snapshot.
        with patch.object(driver, "name", "dameng"), patch.object(
            driver, "cache_identity", return_value={"server": "fixture"}
        ):
            def status():
                packet = self.service.discover_business_objects()
                self.assertEqual(packet["status"], "ok", packet["error"])
                self.assertNotIn("source_revision", packet["data"])
                types = {t["object_type"]: t for t in packet["data"]["object_types"]}
                return types["substation"]["direct_relations"][0]["schema_status"]

            self.assertEqual(status(), "targets_unavailable")
            self.db.execute("ALTER TABLE SG_CON_PWRGRID_B ADD COLUMN NAME TEXT")
            self.assertEqual(status(), "schema_ready")
            self.db.execute("DROP TABLE SG_CON_PWRGRID_B")
            self.assertEqual(status(), "targets_unavailable")
