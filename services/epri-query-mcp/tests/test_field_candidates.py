import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from epri_query.database.field_candidates import field_candidates
from epri_query.service import QueryService


class FieldCandidates(unittest.TestCase):
    def test_current_definition_with_and_without_foreign_keys(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "schema.db"
            with closing(sqlite3.connect(path)) as db:
                db.execute(
                    "CREATE TABLE x(k TEXT PRIMARY KEY, n REAL, at_date DATE, clock TIME)"
                )
                service = QueryService(
                    dict(
                        driver="sqlite",
                        data_path=str(path),
                        source_id="synthetic",
                        schemas=["main"],
                        allowed_tables=["main.x"],
                    )
                )
                with patch.object(
                    service.exploration, "query", side_effect=AssertionError
                ):
                    for include in (False, True):
                        result = service.describe_data_table(
                            "main.x", include_foreign_keys=include
                        )
                        hints = result["data"]["field_candidates"]
                        self.assertEqual(
                            hints["numeric"], dict(count=1, status="unique", column="n")
                        )
                        self.assertEqual(
                            hints["calendar"],
                            dict(count=1, status="unique", column="at_date"),
                        )
                        self.assertEqual("foreign_keys" in result["data"], include)
                    db.execute("ALTER TABLE x ADD COLUMN n2 INTEGER")
                    fresh = service.describe_data_table("main.x")["data"]
                    self.assertNotEqual(
                        fresh["source_revision"], result["data"]["source_revision"]
                    )
                    self.assertEqual(
                        fresh["field_candidates"]["numeric"],
                        dict(count=2, status="multiple"),
                    )

    def test_uncertain_metadata_does_not_recommend_a_column(self):
        for readable, extra, status in (
            (False, [], "unavailable"),
            (True, [("x", "")], "incomplete_types"),
            (True, [("N", "TEXT")], "ambiguous_names"),
        ):
            with self.subTest(status=status):
                fields = [("n", "NUMBER(16,3)"), ("d", "TIMESTAMP(6)"), *extra]
                result = field_candidates(
                    dict(
                        columns=[dict(name=n, data_type=t) for n, t in fields],
                        primary_key=[],
                        readable=readable,
                    )
                )
                for kind in ("numeric", "calendar"):
                    self.assertEqual(result[kind], dict(count=1, status=status))
                self.assertEqual(
                    result["missing_type_count"], int(status == "incomplete_types")
                )
