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

    def test_exact_catalog_reference_is_authorized_and_filtered_before_paging(self):
        self.tables.extend([Table("A", "t", ""), Table("A", "T_ARCHIVE", "")])
        search = self.service.search_data_catalog
        self.assertEqual(search(query="A.T")["data"]["total"], 3)
        for ref in ("A.t", "A.T"):
            data = search(query=ref, exact_table=True, limit=1)["data"]
            self.assertEqual(data["total"], 1)
            self.assertIsNone(data["next_offset"])
            self.assertEqual(data["tables"][0]["table_ref"], ref)
        for ref in ("PRIVATE.T", "a.t", "A.MISSING"):
            self.assertEqual(search(query=ref, exact_table=True)["data"]["total"], 0)
        for ref in ("", "T", ".T", "A."):
            self.assertEqual(search(query=ref, exact_table=True)["status"], "error")
        self.describe.assert_not_called()

    def test_description_rechecks_visibility_and_short_name_before_cache_expiry(self):
        self.tables[:] = [Table("A", "T", "")]
        describe = self.service.describe_data_table
        self.assertEqual(describe("A.T")["status"], "ok")
        self.tables.append(Table("B", "T", ""))
        ambiguous = describe("T")
        self.assertEqual(ambiguous["error"]["scope"]["example"], ["A.T", "B.T"])
        self.tables.pop(0)
        with patch.object(self.service.backend.driver, "session") as session:
            read = session.return_value.__enter__.return_value.read
            read.side_effect = [[], []]
            removed = describe("A.T")
            self.assertEqual(read.call_count, 2)
        self.assertEqual(removed["status"], "error")
        self.assertEqual(removed["data"], {})
        self.describe.assert_called_once()

    def test_exact_qualified_spelling_resolves_case_collision(self):
        self.tables.append(Table("A", "t", ""))
        with patch.object(self.service.backend.driver, "session") as session:
            read = session.return_value.__enter__.return_value.read
            read.side_effect = [[{"OWNER": "A", "TABLE_NAME": "t"}], []]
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

    def test_newly_ambiguous_short_name_stops_old_plan(self):
        self.tables[:] = [Table("A", "T", '"A"."T"')]
        request = dict(table="T", columns=["t.ID"])
        ref = self.service.prepare_data_query(request)["data"]["query_ref"]
        self.tables.append(Table("B", "T", '"B"."T"'))
        with patch.object(self.service.backend.driver, "session") as session:
            reply = self.service.execute_data_query(request, ref)
            session.assert_not_called()
        self.assertEqual(reply["error"]["scope"]["example"], ["A.T", "B.T"])
        self.assertIs(reply["error"]["scope"]["executed"], False)

    def test_exact_name_kind_change_reloads_catalog_before_dispatch(self):
        self.tables[:] = [Table("A", "T", '"A"."T"')]
        request = dict(table="A.T", columns=["t.ID"])
        ref = self.service.prepare_data_query(request)["data"]["query_ref"]
        self.tables[:] = [Table("A", "T", '"A"."T"', kind="view")]
        with patch.object(self.service.backend.driver, "session") as session:
            read = session.return_value.__enter__.return_value.read
            read.side_effect = [[], [{"OWNER": "A", "VIEW_NAME": "T"}]]
            reply = self.service.execute_data_query(request, ref)
            self.assertEqual(read.call_count, 2)
        self.assertEqual(reply["error"]["scope"]["path"], "/expected_query_ref")
        self.assertIs(reply["error"]["scope"]["executed"], False)


class ColumnClueTests(unittest.TestCase):
    def setUp(self):
        self.service = QueryService(
            dict(
                driver="dameng",
                source_id="synthetic",
                credentials_file="unused",
                schemas=["A", "B"],
                allowed_tables=["A.T"],
            )
        )
        driver = self.service.backend.driver
        self.enterContext(patch.object(driver, "cache_identity", return_value="test"))
        self.enterContext(patch.object(driver, "catalog_matches", return_value=True))
        self.tables = self.enterContext(
            patch.object(
                driver,
                "tables",
                return_value=[Table("A", "T", ""), Table("B", "T", "")],
            )
        )
        self.rows = [
            dict(COLUMN_NAME=name, DATA_TYPE=dtype, COMMENTS=comment)
            for name, dtype, comment in [
                ("ID", "INT", "编号"),
                ("X1", "NUMBER", "期末 数量 私有原文"),
                ("X2", "REAL", "期初 数量 私有原文"),
                ("D1", "DATE", "入库 时间"),
                ("D2", "TIMESTAMP", "出库 时间"),
                ("X3", "TEXT", "期末 数量"),
            ]
        ]
        self.enterContext(
            patch.object(
                driver,
                "describe",
                return_value={
                    "columns": [
                        dict(name=r["COLUMN_NAME"], data_type=r["DATA_TYPE"])
                        for r in self.rows
                    ],
                    "primary_key": ["ID"],
                },
            )
        )
        self.session = self.enterContext(patch.object(driver, "session"))
        self.read = self.session.return_value.__enter__.return_value.read
        self.read.return_value = self.rows

    def test_column_and_comment_clues_per_role(self):
        describe = self.service.describe_data_table
        plain = describe("A.T")["data"]
        self.assertNotIn("field_matches", plain)
        self.session.assert_not_called()
        result = describe(
            "A.T", numeric_terms=[" x1 ", "数量"], calendar_terms=["时间", "入库"]
        )
        self.assertEqual(result["status"], "ok", result)
        self.read.assert_called_once()
        sql, params = self.read.call_args.args
        self.assertEqual(params, ["A", "T"])
        self.assertIn("ALL_COL_COMMENTS", sql)
        self.assertNotIn("数量", sql)
        self.assertNotIn("私有原文", str(result))
        self.assertEqual(plain["field_candidates"], result["data"]["field_candidates"])
        matches = result["data"]["field_matches"]
        self.assertEqual(
            matches["numeric"],
            dict(
                status="unique",
                count=1,
                column="X1",
                matched_on=["column_name", "column_comment"],
            ),
        )
        self.assertEqual(
            matches["calendar"],
            dict(
                status="unique",
                count=1,
                column="D1",
                matched_on=["column_comment", "column_comment"],
            ),
        )
        self.assertFalse(matches["business_semantics_verified"])

    def test_no_first_match_or_cross_column_inference(self):
        for terms, status, count in [
            (["期初", "期末"], "none", 0),
            (["数量"], "multiple", 2),
            (["编号"], "primary_key", 1),
            (["%"], "none", 0),
        ]:
            result = self.service.describe_data_table("A.T", numeric_terms=terms)
            matches = result["data"]["field_matches"]
            self.assertNotIn("calendar", matches)
            self.assertEqual(matches["numeric"], dict(count=count, status=status))

    def test_invalid_or_invisible_table_never_reads_comments(self):
        for terms in ([], ["a", " A "], [" "], ["n" * 65], list("abcdef")):
            self.assertEqual(
                self.service.describe_data_table("A.T", numeric_terms=terms)["status"],
                "error",
            )
        self.tables.assert_not_called()
        self.assertEqual(
            self.service.describe_data_table("B.T", calendar_terms=["d"])["status"],
            "error",
        )
        self.session.assert_not_called()

    def test_reject_mixed_schema(self):
        self.rows[1]["DATA_TYPE"] = "TEXT"
        reply = self.service.describe_data_table("A.T", numeric_terms=["期末"])
        self.assertEqual(reply["error"]["reason"], "schema_changed")
        self.assertEqual(reply["data"], {})

    def test_comment_rewrite_rejects_old_plan_even_with_same_keyword(self):
        service = self.service
        args = dict(numeric_terms=["期末"])
        evidence = service.describe_data_table("A.T", **args)["data"]
        context = evidence["field_context_sha256"]
        request = dict(
            table="A.T", columns=["t.X1"], expected_field_context_sha256=context
        )
        plan = service.prepare_data_query(request)["data"]
        self.assertEqual(plan["field_context_sha256"], context)
        self.assertNotIn("私有原文", str(plan))
        self.rows[1]["COMMENTS"] = "期末 数量 不同单位"
        revised = service.describe_data_table("A.T", **args)["data"]
        self.assertEqual(evidence["field_matches"], revised["field_matches"])
        self.assertNotEqual(context, revised["field_context_sha256"])
        for reply in (
            service.prepare_data_query(request),
            service.execute_data_query(request, plan["query_ref"]),
        ):
            self.assertEqual(reply["error"]["reason"], "field_context_changed")
            self.assertFalse(reply["error"]["scope"]["executed"])
        self.assertTrue(
            all("ALL_COL_COMMENTS" in c.args[0] for c in self.read.call_args_list)
        )

    def test_change_after_dispatch_discards_rows_without_repeating(self):
        service = self.service
        desc = service.describe_data_table("A.T", numeric_terms=["期末"])["data"]
        request = dict(
            table="A.T",
            columns=["t.X1"],
            expected_field_context_sha256=desc["field_context_sha256"],
        )
        ref = service.prepare_data_query(request)["data"]["query_ref"]
        queries = []

        def read(sql, *args, **kwargs):
            if "ALL_COL_COMMENTS" in sql:
                return self.rows
            queries.append(sql)
            self.rows[2]["COMMENTS"] = "期末 数量"
            return [{"t.X1": 3}]

        self.read.side_effect = read
        result = service.execute_data_query(request, ref)
        self.assertEqual(len(queries), 1)
        self.assertEqual(result["data"], {})
        self.assertTrue(result["error"]["scope"]["rows_discarded"])
        self.assertTrue(result["error"]["scope"]["executed"])
