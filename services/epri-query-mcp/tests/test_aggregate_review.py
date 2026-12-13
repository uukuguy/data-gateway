"""A null aggregate alone does not establish whether any records matched."""

from copy import deepcopy
from pathlib import Path
import sqlite3
import tempfile
import unittest

from epri_query.database.aggregate_review import aggregate_review, observe_aggregates
from epri_query.service import QueryService


def agg(op, field, output):
    return {"op": op, "field": field, "as": output}


class AggregateReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "input.db"
        db = sqlite3.connect(path, isolation_level=None)
        self.addCleanup(db.close)
        db.executescript("""
            CREATE TABLE entries(k TEXT, v INTEGER);
            INSERT INTO entries VALUES ('a',NULL),('b',0),('c',NULL),('c',1);
        """)
        self.service = QueryService(
            dict(
                driver="sqlite",
                data_path=str(path),
                source_id="fixture",
                schemas=["main"],
                allowed_tables=["main.entries"],
            )
        )
        self.request = dict(
            table="main.entries",
            aggregates=[
                agg("sum", "t.v", "DG_COUNT_1"),
                agg("avg", "t.v", "mean"),
                agg("count_distinct", "t.v", "distinct_values"),
            ],
        )

    def run_checked(self, request):
        original = deepcopy(request)
        plan = self.service.prepare_data_query(request)["data"]
        self.assertFalse(plan["query_executed"])
        result = self.service.execute_data_query(request, plan["query_ref"])["data"]
        self.assertEqual(result["outputs"], plan["outputs"])
        self.assertEqual(request, original)
        return plan, result

    def test_same_request_counts_distinguish_empty_all_null_and_zero(self):
        plan, result = self.run_checked(self.request)
        review = plan["aggregate_review"]
        self.assertEqual(review["count_status"], "append_counts")
        self.assertEqual(
            review["append_counts"],
            [agg("count", "*", "dg_count_2"), agg("count", "t.v", "dg_count_3")],
        )
        self.assertEqual(
            result["aggregate_review"]["fields"][0]["result_rows_by_input_state"],
            {"unknown": 1},
        )
        self.assertEqual(len(result["rows"][0]), 3)
        for key, state, value in [
            ("absent", "empty_input", None),
            ("a", "all_null", None),
            ("b", "no_null", 0),
            ("c", "some_null", 1),
        ]:
            with self.subTest(key=key):
                request = dict(
                    self.request,
                    filters=[dict(field="t.k", op="eq", value=key)],
                    aggregates=self.request["aggregates"] + review["append_counts"],
                )
                new, result = self.run_checked(request)
                self.assertNotEqual(new["query_ref"], plan["query_ref"])
                self.assertEqual(result["rows"][0]["DG_COUNT_1"], value)
                observed = result["aggregate_review"]
                self.assertFalse(observed["coverage_verified"])
                self.assertEqual(observed["count_status"], "ready")
                self.assertEqual(
                    observed["fields"][0]["result_rows_by_input_state"], {state: 1}
                )

    def test_group_scope_excludes_omitted_groups(self):
        request = dict(
            self.request,
            group_by=["t.k"],
            limit=2,
            aggregates=[
                agg("min", "t.v", "lo"),
                agg("max", "t.v", "hi"),
                agg("count", "*", "n"),
            ],
        )
        plan, _ = self.run_checked(request)
        extra = plan["aggregate_review"]["append_counts"]
        self.assertEqual(extra, [agg("count", "t.v", "dg_count_1")])
        request["aggregates"].extend(extra)
        _, result = self.run_checked(request)
        review = result["aggregate_review"]
        self.assertTrue(result["truncated"])
        self.assertEqual(review["scope"], "returned_groups_only")
        self.assertEqual(
            review["fields"][0]["result_rows_by_input_state"],
            {"all_null": 1, "no_null": 1},
        )

    def test_refuse_inconsistent_counts_and_missing_output(self):
        review = aggregate_review(
            [agg("count", "*", "n"), agg("count", "t.v", "k"), agg("max", "t.v", "v")],
            [],
        )
        for row in [
            dict(n=1, k=True, v=0),
            dict(n=1, k=2, v=1),
            dict(n=2, k=1),
            dict(n=2, k=1, v=None),
            dict(n=0, k=0, v=1),
        ]:
            observe_aggregates(review, [row], False)
            self.assertEqual(
                review["fields"][0]["result_rows_by_input_state"], {"inconsistent": 1}
            )
        observe_aggregates(review, [dict(n="2", k="1", v="0.00")], False)
        self.assertEqual(
            review["fields"][0]["result_rows_by_input_state"], {"some_null": 1}
        )

    def test_no_invalid_suggestion_when_projection_is_full(self):
        review = aggregate_review(
            [agg("max", "t.v", f"m{i}") for i in range(39)], ["t.k"]
        )
        self.assertEqual(review["count_status"], "output_limit")
        self.assertEqual(review["append_counts"], [])
