from contextlib import nullcontext
from types import SimpleNamespace
import unittest
from unittest.mock import Mock

from epri_query.database.column_search import filter_columns
from epri_query.database.drivers import Table


class ColumnSearchTests(unittest.TestCase):
    def test_dameng_binds_only_authorized_names_and_separates_owners(self):
        tables = [Table(owner, "same", "") for owner in ("one", "two")]
        tables.extend(Table("one", str(i), "") for i in range(256))
        field = "x' OR 1=1 --"

        def read(sql, params, max_rows):
            self.assertIn("FROM ALL_TAB_COLUMNS", sql)
            self.assertNotIn(field, sql)
            self.assertEqual(sql.count("?"), len(params))
            self.assertEqual(params[-2:], ["ID", field])
            self.assertLessEqual(max_rows, 512)
            self.assertNotIn("hidden", params)
            if "same" not in params:
                return []
            return [
                dict(OWNER=params[0], TABLE_NAME="same", COLUMN_NAME=c)
                for c in (["ID", field] if params[0] == "two" else ["ID"])
            ]

        session = Mock()
        session.read.side_effect = read
        driver = SimpleNamespace(name="dameng", session=lambda: nullcontext(session))
        self.assertEqual(filter_columns(driver, tables, ["ID", field]), [tables[1]])
        self.assertEqual(session.read.call_count, 3)

    def test_snapshot_uses_declared_names_without_opening_records(self):
        driver = SimpleNamespace(name="sqlite", session=lambda: nullcontext(None))
        table = Table(
            "a", "b", "", available=False, stored_schema={"columns": [{"name": "ID"}]}
        )
        self.assertEqual(filter_columns(driver, [table], ["ID"]), [table])
        self.assertEqual(filter_columns(driver, [table], ["id"]), [])

    def test_invalid_names_rejected_even_for_empty_catalog(self):
        for names in (
            [],
            ["a", "a"],
            [""],
            ["x" * 129],
            ["\x00"],
            [" "],
            list("abcdefghi"),
            "ID",
        ):
            with self.subTest(names=names), self.assertRaises(ValueError):
                filter_columns(None, [], names)

    def test_comment_clues_are_bounded_and_isolated_by_owner(self):
        from epri_query.database.column_search import match_terms

        tables = [Table(owner, "T", "") for owner in ("A", "B")]

        def read(sql, params, max_rows):
            self.assertNotIn("库存", sql)
            self.assertEqual(params, [params[0], "T"])
            if "ALL_TAB_COMMENTS" in sql:
                return [dict(TABLE_NAME="T", COMMENTS="库存 私有原文")]
            self.assertIn("ALL_COL_COMMENTS", sql)
            if params[0] == "A":
                return [dict(TABLE_NAME="T", COLUMN_NAME="Q", COMMENTS="数量 私有原文")]
            return [dict(TABLE_NAME="T", COLUMN_NAME="Q", COMMENTS=None)]

        session = Mock()
        session.read.side_effect = read
        driver = SimpleNamespace(name="dameng", session=lambda: nullcontext(session))
        self.assertEqual(
            match_terms(driver, tables, ["库存", "数量"]),
            {
                ("A", "T"): [
                    dict(term_index=0, matched_on="table_comment"),
                    dict(term_index=1, matched_on="column_comment", column="Q"),
                ]
            },
        )

    def test_terms_are_literal_and_normalized(self):
        from epri_query.database.column_search import match_terms

        driver = SimpleNamespace(name="sqlite", session=lambda: nullcontext(None))
        table = Table(
            "owner", "raw", "", stored_schema={"columns": [{"name": "温度_C"}]}
        )
        self.assertFalse(match_terms(driver, [table], ["%"]))
        self.assertTrue(match_terms(driver, [table], [" 温度 ", "_c"]))
        for invalid in (["x", " X"], [], ["  "], ["a" * 65], list("abcdef")):
            with self.assertRaises(ValueError):
                match_terms(driver, [], invalid)
