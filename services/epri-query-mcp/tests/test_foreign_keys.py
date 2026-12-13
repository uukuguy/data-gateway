import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from epri_query.service import QueryService


class ForeignKeys(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(tmp.name) / "data.db"
        with sqlite3.connect(path) as db:
            db.executescript("""
                CREATE TABLE parent (a TEXT,b TEXT, PRIMARY KEY(a,b));
                CREATE TABLE hidden (private_id TEXT PRIMARY KEY);
                CREATE TABLE child (x TEXT,y TEXT,
                    FOREIGN KEY(x,y) REFERENCES parent(b,a),
                    FOREIGN KEY(x) REFERENCES hidden(private_id));
                CREATE TABLE implicit_fk (x TEXT,y TEXT, FOREIGN KEY(y,x) REFERENCES parent);
                INSERT INTO parent VALUES ('abc','def');
                INSERT INTO child VALUES ('def','abc');
            """)
        self.service = QueryService(
            dict(
                driver="sqlite",
                data_path=str(path),
                source_id="test",
                schemas=["main"],
                allowed_tables=["main.child", "main.parent", "main.implicit_fk"],
            )
        )
        self.join = dict(
            table="main.parent",
            alias="p",
            left="t.x",
            right="p.b",
            kind="inner",
            additional_pairs=[dict(left="t.y", right="p.a")],
            foreign_key_direction="left_to_right",
        )

    def test_authorization_and_implicit_target_order(self):
        service = self.service
        self.assertNotIn(
            "foreign_keys", service.describe_data_table("main.child")["data"]
        )
        with patch.object(
            service.backend.driver, "describe", wraps=service.backend.driver.describe
        ) as read:
            packet = service.describe_data_table(
                "main.child", include_foreign_keys=True
            )
            self.assertEqual(
                [c.args[0].name for c in read.call_args_list], ["child", "parent"]
            )
        self.assertNotIn("hidden", str(packet))
        self.assertNotIn("private_id", str(packet))
        self.assertEqual(
            packet["data"]["foreign_keys"],
            [
                dict(
                    target_table="main.parent",
                    pairs=[
                        dict(source_column="x", target_column="b"),
                        dict(source_column="y", target_column="a"),
                    ],
                )
            ],
        )
        implicit = service.describe_data_table(
            "main.implicit_fk", include_foreign_keys=True
        )["data"]
        self.assertEqual(
            implicit["foreign_keys"][0]["pairs"],
            [
                dict(source_column="y", target_column="a"),
                dict(source_column="x", target_column="b"),
            ],
        )

    def test_both_directions_and_mismatched_pairs(self):
        for table, join in [
            ("main.child", self.join),
            (
                "main.parent",
                dict(
                    self.join,
                    table="main.child",
                    left="t.b",
                    right="p.x",
                    additional_pairs=[dict(left="t.a", right="p.y")],
                    foreign_key_direction="right_to_left",
                ),
            ),
        ]:
            req = dict(table=table, joins=[join])
            plan = self.service.prepare_data_query(req)["data"]
            self.assertEqual(
                plan["join_review"]["edges"][0]["confirmed_foreign_key_direction"],
                join["foreign_key_direction"],
            )
            self.assertEqual(
                self.service.execute_data_query(req, plan["query_ref"])["data"][
                    "returned_rows"
                ],
                1,
            )
        for change in [
            dict(additional_pairs=[]),
            dict(foreign_key_direction="right_to_left"),
            dict(right="p.a", additional_pairs=[dict(left="t.y", right="p.b")]),
            dict(
                left="t.y",
                right="p.a",
                additional_pairs=[dict(left="t.x", right="p.b")],
            ),
        ]:
            error = self.service.prepare_data_query(
                dict(table="main.child", joins=[{**self.join, **change}])
            )["error"]
            self.assertEqual(
                error["scope"]["path"], "/request/joins/0/foreign_key_direction"
            )
            self.assertFalse(error["scope"]["executed"])

    def test_dameng_relationship_disappears_after_read(self):
        service = QueryService(
            dict(
                driver="dameng",
                source_id="test",
                credentials_file="unused",
                schemas=["D"],
                allowed_tables=["D.X"],
            )
        )
        driver = service.backend.driver
        req = dict(
            table="D.X",
            joins=[
                dict(
                    table="D.X",
                    alias="p",
                    left="t.B",
                    right="p.A",
                    kind="inner",
                    foreign_key_direction="left_to_right",
                )
            ],
        )
        statements = []

        def read(sql, params, max_rows):
            if "FROM ALL_TABLES" in sql:
                return [dict(OWNER="D", TABLE_NAME="X", NUM_ROWS=1)]
            if "FROM ALL_VIEWS" in sql or "FROM ALL_IND_COLUMNS" in sql:
                return []
            if "FROM ALL_TAB_COLUMNS" in sql:
                return [
                    dict(COLUMN_NAME=k, DATA_TYPE="NUMBER", NULLABLE="N") for k in "AB"
                ]
            if "C.CONSTRAINT_TYPE='R'" in sql:
                self.assertEqual(params, ["D", "X"])
                self.assertIn("K.POSITION=F.POSITION", sql)
                return (
                    []
                    if statements
                    else [
                        dict(
                            FK_ID="fk",
                            ORDINAL_NO=1,
                            CHILD_COL="B",
                            PARENT_SCHEMA="D",
                            PARENT_TABLE="X",
                            PARENT_COL="A",
                        )
                    ]
                )
            if "FROM ALL_CONSTRAINTS" in sql:
                return [dict(COLUMN_NAME="A")]
            statements.append(sql)
            return [{"t.A": 1, "t.B": 1}]

        with (
            patch.object(
                driver,
                "_load_credentials",
                return_value=dict(server="fixture", port=1234, user="reader"),
            ),
            patch.object(driver, "session") as session,
        ):
            session.return_value.__enter__.return_value.read.side_effect = read
            plan = service.prepare_data_query(req)["data"]
            packet = service.execute_data_query(req, plan["query_ref"])
            self.assertEqual(packet["data"], {})
            self.assertTrue(packet["error"]["scope"]["rows_discarded"])
            self.assertEqual(len(statements), 1)
