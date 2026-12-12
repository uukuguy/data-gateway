"""Exercise catalog resolution without a database or business records."""

import unittest
from unittest.mock import patch

from epri_query.database.drivers import Table
from epri_query.service import QueryService


class TableResolutionTests(unittest.TestCase):
    def setUp(self):
        self.service = QueryService(
            dict(
                driver="dameng",
                source_id="synthetic",
                credentials_file="unused",
                schemas=["A", "B", "PRIVATE"],
                allowed_tables=["A.*", "B.*"],
            )
        )
        self.tables = [Table(owner, "T", "") for owner in ["PRIVATE", "B", "A"]]
        driver = self.service.backend.driver
        self.enterContext(patch.object(driver, "cache_identity", return_value="test"))
        self.enterContext(patch.object(driver, "tables", return_value=self.tables))
        self.describe = self.enterContext(
            patch.object(
                driver,
                "describe",
                return_value={
                    "columns": [{"name": "ID", "data_type": "INTEGER"}],
                    "primary_key": [],
                },
            )
        )

    def test_same_authorized_choices_for_description_and_preflight(self):
        for reply, path in [
            (self.service.describe_data_table("T"), "/table"),
            (
                self.service.prepare_data_query(dict(table="T", columns=["t.ID"])),
                "/request/table",
            ),
        ]:
            self.assertEqual(reply["error"]["reason"], "invalid_request")
            scope = reply["error"]["scope"]
            self.assertEqual(scope["path"], path)
            self.assertFalse(scope["executed"])
            self.assertFalse(scope["correctable"])
            self.assertEqual(scope["example"], ["A.T", "B.T"])
            self.assertNotIn("PRIVATE", str(reply))
            self.assertNotIn("physical_registered", scope["legal_value_source"])
            action = scope["next_action"]
            self.assertEqual(action["tool"], "search_data_catalog")
            page = self.service.search_data_catalog(**action["arguments"])["data"]
            self.assertEqual([t["table_ref"] for t in page["tables"]], scope["example"])
        self.describe.assert_not_called()

    def test_exact_qualified_spelling_resolves_case_collision(self):
        self.tables.append(Table("A", "t", ""))
        for name in ["A.T", "A.t"]:
            reply = self.service.describe_data_table(name)
            self.assertEqual(reply["data"]["table_ref"], name)
        self.assertEqual(self.service.describe_data_table("a.t")["status"], "error")

    def test_typo_never_suggests_switching_schema_or_unreadable_table(self):
        self.tables.extend(
            [Table("B", "ONLY", ""), Table("A", "OFF", "", available=False)]
        )
        for ref in ["A.ONLY", "A.OFFX"]:
            scope = self.service.describe_data_table(ref)["error"]["scope"]
            self.assertNotIn("suggestion", scope)
            self.assertFalse(scope["correctable"])
        self.describe.assert_not_called()

    def test_one_readable_near_match_is_only_a_suggestion(self):
        reply = self.service.describe_data_table("A.TX")
        self.assertEqual(reply["status"], "error")
        self.assertEqual(reply["error"]["scope"]["suggestion"], "A.T")
        self.describe.assert_not_called()

    def test_large_ambiguity_is_bounded_and_searchable(self):
        self.service.backend.allowed_tables = ("S*.*",)
        self.tables.extend(Table(f"S{i}", "T", "") for i in range(60))
        scope = self.service.describe_data_table("T")["error"]["scope"]
        self.assertEqual(scope["candidate_count"], 60)
        self.assertEqual(len(scope["example"]), 8)
        self.assertTrue(scope["examples_truncated"])
        self.assertNotIn("S59.T", str(scope))
