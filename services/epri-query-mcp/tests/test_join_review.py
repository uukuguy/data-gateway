"""Exercise join review against disposable, unrelated tables."""

import sqlite3
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from epri_query.database.join_review import observe_keys
from epri_query.service import QueryService


class JoinReviewTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = Path(folder.name) / "join.db"
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE parent (k INTEGER PRIMARY KEY, amount INTEGER);
                CREATE TABLE child (seq INTEGER PRIMARY KEY, p INTEGER, tag TEXT);
                CREATE TABLE labels (seq TEXT, lang TEXT, PRIMARY KEY(seq,lang));
                INSERT INTO parent VALUES (1,20),(2,30),(3,40);
                INSERT INTO child VALUES (10,1,'include'),(11,1,'include'),(12,2,'other');
                INSERT INTO labels VALUES ('10','en'),('10','de'),('11','en');
            """)
        self.service = QueryService(
            dict(
                driver="sqlite",
                data_path=str(path),
                source_id="fixture",
                schemas=["main"],
                allowed_tables=["main.*"],
                require_query_ref=True,
            )
        )
        self.request = dict(
            table="main.parent",
            joins=[
                dict(
                    table="main.child", alias="c", left="t.k", right="c.p", kind="left"
                )
            ],
            aggregates=[
                {"op": "sum", "field": "t.amount", "as": "total"},
                {"op": "count_distinct", "field": "t.k", "as": "entities"},
            ],
        )

    def prepare(self, request):
        packet = self.service.prepare_data_query(request)
        self.assertEqual(packet["status"], "ok", packet)
        return packet["data"]

    def check_keys(self, request):
        original = deepcopy(request)
        plan = self.prepare(request)
        review = plan["join_review"]
        self.assertFalse(plan["query_executed"])
        self.assertFalse(review["cardinality_verified"])
        self.assertNotIn("observed_key_counts", review)
        check = {**request, **review["key_check_projection"]}
        self.assertEqual(request, original)
        new = self.prepare(check)
        self.assertNotEqual(new["query_ref"], plan["query_ref"])
        self.assertIsNone(new["join_review"]["key_check_projection"])
        refused = self.service.execute_data_query(check, plan["query_ref"])
        self.assertFalse(refused["error"]["scope"]["executed"])
        response = self.service.execute_data_query(
            check, new["query_ref"], expected_source_revision=plan["source_revision"]
        )
        self.assertEqual(response["status"], "ok", response)
        result = response["data"]
        self.assertFalse(result["join_review"]["cardinality_verified"])
        return review, result["join_review"]["observed_key_counts"]

    def test_complete_pairs_remove_multiplication_and_bind_preflight(self):
        edge = dict(table="main.labels", alias="r", left="t.seq", right="r.seq", kind="left")
        request = dict(table="main.labels", joins=[edge], columns=["t.seq","t.lang","r.lang"])
        partial = self.prepare(request)
        coverage = partial["join_review"]["edges"][0]["key_coverage"]
        self.assertEqual(coverage["right"], dict(match="partial", missing_fields=["r.lang"]))
        self.assertEqual(len(self.service.execute_data_query(request,partial["query_ref"])["data"]["rows"]),5)
        edge["additional_pairs"] = [dict(left="t.lang",right="r.lang")]
        stale = self.service.execute_data_query(request, partial["query_ref"])
        self.assertFalse(stale["error"]["scope"]["executed"])
        full = self.prepare(request)
        review = full["join_review"]
        self.assertFalse(review["cardinality_verified"])
        for side in ("left", "right"):
            self.assertEqual(review["edges"][0]["key_coverage"][side],dict(match="full",missing_fields=[]))
        rows = self.service.execute_data_query(request, full["query_ref"])["data"]["rows"]
        self.assertEqual(len(rows),3)
        self.assertTrue(all(row["t.lang"] == row["r.lang"] for row in rows))

    def test_additional_pairs_preserve_unmatched_left_rows(self):
        request = dict(table="main.labels", columns=["t.seq","r.seq"], joins=[
            dict(table="main.labels", alias="r", left="t.seq", right="r.lang", kind="left",
                 additional_pairs=[dict(left="t.lang", right="r.seq")])
        ])
        plan = self.prepare(request)
        rows = self.service.execute_data_query(request,plan["query_ref"])["data"]["rows"]
        self.assertEqual(len(rows),3)
        self.assertTrue(all(row["r.seq"] is None for row in rows))
        self.assertFalse(plan["join_review"]["cardinality_verified"])

    def test_extra_pair_cannot_change_endpoints_repeat_fields_or_inject_expressions(self):
        for left, right, side in [
            ("t.k","c.seq","left"), ("t.amount","c.p","right"),
            ("c.seq","c.tag","left"), ("t.amount","t.k","right"),
            ("t.missing","c.tag","left"), ("t.amount","c.seq OR 1=1","right"),
        ]:
            with self.subTest(left=left, right=right):
                self.request["joins"][0]["additional_pairs"] = [dict(left=left,right=right)]
                error = self.service.prepare_data_query(self.request)["error"]["scope"]
                self.assertFalse(error["executed"])
                self.assertEqual(error["path"],"/request/joins/0/additional_pairs/0/"+side)

    def test_coverage_uses_only_base_predicates_for_baseline(self):
        self.request["filters"] = [
            dict(field="c.tag", op="eq", value="include"),
            dict(field="t.k", op="in", value=[1,2,3]),
            dict(field="c.seq", op="ne", value=None),
            dict(field="t.amount", op="range", value=[20,40]),
        ]
        review = self.prepare(self.request)["join_review"]
        self.assertEqual(review["base_count_check"]["omit_filter_indexes"], [0,2])
        probe = {**self.request, **review["coverage_projection"]}
        plan = self.prepare(probe)
        self.assertNotIn("base_key_coverage", plan["join_review"])
        result = self.service.execute_data_query(probe, plan["query_ref"])["data"]
        self.assertEqual(result["rows"], [dict(base_rows=2, base_nonnull=2, base_distinct=2,
                                                joined_rows=2, t_nonnull=2, t_distinct=1)])
        report = result["join_review"]
        self.assertEqual(report["base_key_coverage"]["missing_base_rows"], 1)
        self.assertEqual(report["observed_key_counts"]["t"]["repeated_nonnull_rows"], 1)
        self.assertEqual(report["unchecked_aliases"], ["c"])
        self.assertEqual(report["count_status"], "compared")
        self.assertIsNone(report["coverage_projection"])
        self.assertFalse(report["cardinality_verified"])
        probe["filters"][0]["value"] = "other"
        denied = self.service.execute_data_query(probe, plan["query_ref"])
        self.assertFalse(denied["error"]["scope"]["executed"])

    def test_one_statement_empty_branch_preserves_zero_counts(self):
        for field, expected in (("t.k", 0), ("c.seq", 3)):
            request = dict(self.request, filters=[dict(field=field, op="lt", value=0)])
            hint = self.prepare(request)["join_review"]["coverage_projection"]
            probe = {**request, **hint}
            result = self.service.execute_data_query(probe, self.prepare(probe)["query_ref"])["data"]
            self.assertEqual(result["rows"], [dict(
                base_rows=expected, base_nonnull=expected, base_distinct=expected,
                joined_rows=0, t_nonnull=0, t_distinct=0,
            )])
            self.assertEqual(result["join_review"]["base_key_coverage"]["missing_base_rows"], expected)

    def test_coverage_rejects_wrong_key_or_mixed_projection(self):
        hint = self.prepare(self.request)["join_review"]["coverage_projection"]
        for changes in (dict(joins=[]), dict(join_coverage_check=["c.seq"]),
                        dict(join_coverage_check=["t.amount"]), dict(columns=["t.k"]),
                        dict(base_key_check=["t.k","t.amount"]), dict(join_key_check=["t.k","t.amount"])):
            error = self.service.prepare_data_query({**self.request, **hint, **changes})["error"]
            self.assertFalse(error["scope"]["executed"])
            self.assertEqual(error["scope"]["path"], "/request/join_coverage_check")

    def test_impossible_left_join_loss_is_not_evidence(self):
        hint = self.prepare(self.request)["join_review"]["coverage_projection"]
        report = self.prepare({**self.request, **hint})["join_review"]
        observe_keys(report, [dict(base_rows=2, base_nonnull=2, base_distinct=2,
                                    joined_rows=2, t_nonnull=2, t_distinct=1)], False)
        self.assertEqual(report["count_status"], "inconsistent")
        self.assertNotIn("base_key_coverage", report)
        self.assertNotIn("observed_key_counts", report)

    def test_equal_row_totals_hide_a_lost_and_a_repeated_base_key(self):
        self.request["joins"][0]["kind"] = "inner"
        self.request["filters"] = [
            dict(field="t.amount", op="gte", value=20),
            dict(field="c.tag", op="ne", value="private"),
            dict(field="t.k", op="lt", value=4),
        ]
        plan = self.prepare(self.request)
        review = plan["join_review"]
        hint = review["base_count_check"]
        self.assertEqual(hint["scope"], "single_base_key")
        self.assertEqual(hint["keep_filter_indexes"], [0, 2])
        self.assertEqual(hint["omit_filter_indexes"], [1])
        self.assertNotIn("private", str(review))
        base = dict(hint["projection"], table=hint["table"],
                    filters=[self.request["filters"][i] for i in hint["keep_filter_indexes"]])
        before = self.prepare(base)
        self.assertEqual(before["request_sha256"], hint["request_sha256"])
        self.assertNotEqual(self.prepare(dict(base, filters=[]))["request_sha256"], hint["request_sha256"])

        def read(request, ref):
            data = self.service.execute_data_query(
                request, ref, expected_source_revision=plan["source_revision"]
            )["data"]
            self.assertTrue(data["whole_result_returned"])
            return data["rows"][0]

        counts = read(base, before["query_ref"])
        self.assertEqual(counts, dict(base_rows=3, base_nonnull=3, base_distinct=3))
        probe = {**self.request, **review["key_check_projection"]}
        joined = read(probe, self.prepare(probe)["query_ref"])
        self.assertEqual(counts["base_rows"], joined["joined_rows"])
        self.assertEqual(counts["base_distinct"] - joined["t_distinct"], 1)
        self.assertEqual(joined["t_nonnull"] - joined["t_distinct"], 1)

    def test_one_to_many_repeats_parent_and_left_join_has_missing_child(self):
        with patch.object(
            self.service.exploration, "query", side_effect=AssertionError
        ):
            plan = self.prepare(self.request)
        self.assertEqual(plan["outputs"], ["total", "entities"])
        result = self.service.execute_data_query(self.request, plan["query_ref"])[
            "data"
        ]
        self.assertEqual(result["rows"], [{"total": 110, "entities": 3}])
        self.assertNotIn("observed_key_counts", result["join_review"])
        review, counts = self.check_keys(self.request)
        self.assertEqual(review["duplicate_sensitive_outputs"], ["total"])
        edge = review["edges"][0]
        self.assertEqual(edge["left"]["primary_key_match"], "full")
        self.assertEqual(edge["right"]["primary_key_match"], "none")
        self.assertEqual(counts["t"], dict(null_key_rows=0, repeated_nonnull_rows=1))
        self.assertEqual(counts["c"], dict(null_key_rows=1, repeated_nonnull_rows=0))

    def test_filtered_chain_keeps_predicates_and_does_not_infer_composite_identity(
        self,
    ):
        self.request["joins"].append(
            dict(
                table="main.labels",
                alias="l",
                left="c.seq",
                right="l.seq",
                kind="inner",
            )
        )
        self.request.update(
            filters=[dict(field="c.tag", op="eq", value="include")], group_by=["t.k"]
        )
        review, counts = self.check_keys(self.request)
        self.assertNotIn("include", str(review))
        self.assertEqual(review["edges"][0]["right_filter_indexes"], [0])
        self.assertTrue(review["edges"][1]["declared_types_differ"])
        self.assertEqual(review["edges"][1]["right"]["primary_key_match"], "partial")
        self.assertEqual(review["unchecked_aliases"], ["l"])
        self.assertNotIn("l", counts)
        self.assertEqual(counts["t"]["repeated_nonnull_rows"], 2)
        self.assertEqual(counts["c"]["repeated_nonnull_rows"], 1)

    def test_incomplete_or_inconsistent_counts_never_create_evidence(self):
        review = dict(is_key_check=True, single_key_fields={"t": "t.id"})
        row = dict(joined_rows="3", t_nonnull="2", t_distinct="1")
        for rows, truncated in [
            ([], False),
            ([row], True),
            ([row, row], False),
            ([{}], False),
            ([dict(row, t_distinct=3)], False),
            ([dict(row, t_distinct=0)], False),
            ([dict(row, t_nonnull=False)], False),
        ]:
            observe_keys(review, rows, truncated)
            self.assertNotIn("observed_key_counts", review)
        observe_keys(review, [row], False)
        self.assertEqual(
            review["observed_key_counts"]["t"],
            dict(null_key_rows=1, repeated_nonnull_rows=1),
        )

    def test_no_single_key_never_proposes_partial_composite_count(self):
        request = dict(
            table="main.labels",
            joins=[
                dict(
                    table="main.labels",
                    alias="other",
                    left="t.seq",
                    right="other.seq",
                    kind="inner",
                )
            ],
        )
        review = self.prepare(request)["join_review"]
        self.assertIsNone(review["key_check_projection"])
        self.assertEqual(review["unchecked_aliases"], ["t", "other"])
        hint = review["base_count_check"]
        self.assertEqual(hint["scope"], "composite_base_key")
        self.assertEqual(hint["projection"]["base_key_check"], ["t.seq", "t.lang"])
        self.assertFalse(review["is_key_check"])

    def test_missing_key_limits_baseline_to_rows(self):
        with sqlite3.connect(self.service.backend.driver.data_path) as db:
            db.execute("CREATE TABLE unkeyed (k TEXT)")
        request = dict(table="main.unkeyed", joins=self.request["joins"])
        review = self.prepare(request)["join_review"]
        hint = review["base_count_check"]
        self.assertIsNone(review["coverage_projection"])
        self.assertEqual(hint["scope"], "row_count_only")
        self.assertEqual(hint["projection"]["aggregates"], [
            {"op": "count", "field": "*", "as": "base_rows"}
        ])
        self.assertFalse(review["is_key_check"])

    def test_no_matches_do_not_invent_null_keys(self):
        self.request["filters"] = [dict(field="t.k", op="eq", value=-1)]
        _, counts = self.check_keys(self.request)
        for item in counts.values():
            self.assertEqual(item, dict(null_key_rows=0, repeated_nonnull_rows=0))

    def test_composite_count_groups_tuples_before_limit_without_key_values(self):
        with sqlite3.connect(self.service.backend.driver.data_path) as db:
            db.executescript("""
                DELETE FROM labels;
                INSERT INTO labels VALUES ('a','bc'), ('ab','c'), ('a',NULL), ('a','de');
            """)
        request = dict(
            table="main.labels",
            joins=[
                dict(
                    table="main.labels",
                    alias="other",
                    left="t.seq",
                    right="other.seq",
                    kind="left",
                )
            ],
        )
        review = self.prepare(request)["join_review"]
        hint = review["base_count_check"]
        base = dict(hint["projection"], table=hint["table"], filters=[])
        before = self.prepare(base)
        self.assertEqual(before["request_sha256"], hint["request_sha256"])
        result = self.service.execute_data_query(base, before["query_ref"])["data"]
        self.assertEqual(result["rows"], [dict(base_rows=4, base_nonnull=3, base_distinct=3)])
        for value, expected in [("a", (3, 2, 2)), ("missing", (0, 0, 0))]:
            scoped = dict(base, filters=[dict(field="t.seq", op="eq", value=value)])
            ref = self.prepare(scoped)["query_ref"]
            self.assertNotEqual(before["query_ref"], ref)
            rows = self.service.execute_data_query(scoped, ref)["data"]["rows"]
            self.assertEqual(rows, [dict(zip(("base_rows", "base_nonnull", "base_distinct"), expected))])
        for invalid in (
            dict(joins=request["joins"]), dict(join_key_check=base["base_key_check"]),
            dict(base_key_check=["t.lang", "t.seq"]), dict(columns=["t.seq"]),
            dict(group_by=["t.seq"]), dict(aggregates=[dict(op="count", field="*", **{"as":"n"})]),
        ):
            error = self.service.prepare_data_query({**base, **invalid})["error"]
            self.assertEqual(error["scope"]["path"], "/request/base_key_check")
            self.assertFalse(error["scope"]["executed"])
        projection = review["composite_key_projections"]["other"]
        self.assertEqual(projection["join_key_check"], ["other.seq", "other.lang"])
        probe = {**request, **projection}
        plan = self.prepare(probe)
        self.assertTrue(plan["join_review"]["is_key_check"])
        self.assertEqual(plan["join_review"]["unchecked_aliases"], ["t"])
        result = self.service.execute_data_query(probe, plan["query_ref"])["data"]
        self.assertFalse(result["truncated"])
        self.assertEqual(
            result["rows"],
            [{"joined_rows": 10, "other_nonnull": 7, "other_distinct": 3}],
        )
        self.assertEqual(
            result["join_review"]["observed_key_counts"],
            {"other": {"null_key_rows": 3, "repeated_nonnull_rows": 4}},
        )
        self.assertFalse(result["join_review"]["cardinality_verified"])
        self.assertFalse(result["join_review"]["composite_key_projections"])
        probe["filters"] = [dict(field="t.seq", op="eq", value="ab")]
        self.assertFalse(
            self.service.execute_data_query(probe, plan["query_ref"])["error"]["scope"][
                "executed"
            ]
        )
        plan = self.prepare(probe)
        self.assertEqual(
            self.service.execute_data_query(probe, plan["query_ref"])["data"]["rows"],
            [{"joined_rows": 1, "other_nonnull": 1, "other_distinct": 1}],
        )

    def test_composite_check_rejects_mixed_keys_and_projection_conflicts(self):
        request = dict(
            table="main.labels",
            joins=[
                dict(
                    table="main.labels",
                    alias="d",
                    left="t.seq",
                    right="d.seq",
                    kind="inner",
                )
            ],
            join_key_check=["t.seq", "t.lang"],
        )
        for change in (
            dict(joins=[]),
            dict(columns=["t.seq"]),
            dict(group_by=["d.seq"]),
            dict(join_key_check=["t.lang", "t.seq"]),
            dict(join_key_check=["t.seq", "d.lang"]),
            dict(join_key_check=["t.seq", "t.seq"]),
            dict(join_key_check=["t.seq"]),
            dict(aggregates=[{"op": "count", "field": "*", "as": "n"}]),
        ):
            packet = self.service.prepare_data_query({**request, **change})
            self.assertEqual(packet["status"], "error", change)
            self.assertIs(packet["error"]["scope"]["executed"], False)
