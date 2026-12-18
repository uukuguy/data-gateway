import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(
    0,
    str(
        Path(__file__).resolve().parents[1] / "providers/epri-national-dispatch-bus/src"
    ),
)
from epri_national_dispatch_bus.operations import NationalBus
from epri_national_dispatch_bus.directory_catalog import normalized
from epri_national_dispatch_bus.data_atlas import (
    search_atlas_metrics,
    summarize_table_families,
    resolve_object_locally,
)


class DataAtlasTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.bus = NationalBus(
            {
                "url": "http://fixture",
                "source_fingerprint": "test",
                "state_path": self.tmp.name,
            },
            call=lambda *_: self.fail("unexpected source access"),
        )
        self.cat = self.bus.directory_catalog()
        self.cat.clock = lambda: 1000

    def seed(self, key, items, gen="one"):
        with self.cat.db() as db:
            db.execute(
                "INSERT OR REPLACE INTO targets(key,active,updated) VALUES(?,?,?)",
                (key, gen, 1000),
            )
            db.executemany(
                "INSERT INTO records VALUES(?,?,?,?)",
                [
                    (key, gen, str(i), json.dumps(item, ensure_ascii=False))
                    for i, item in enumerate(items)
                ],
            )

    def test_504_mismatched_and_empty_tables_are_included(self):
        rows = [
            normalized(
                "metrics",
                {
                    "MEAS_ID": str(i),
                    "NAME_CHN": "负荷",
                    "OBJ_ID": "0101",
                    "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B" if i < 414 else "",
                },
                {"MEAS_ID": str(i), "OBJ_ID": "0101"},
            )
            for i in range(504)
        ]
        rows.append(
            normalized(
                "metrics",
                {
                    "MEAS_ID": "other",
                    "OBJ_ID": "1101",
                    "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B",
                },
                {},
            )
        )
        self.seed("dictionary:metrics", rows)
        first = self.cat.directory(
            "metrics", table="SG_CON_PWRGRID_B", limit=200, allow_source=False
        )
        self.assertEqual(first["reported_count"], 504)
        for i in range(504):
            definition = self.bus.measurements()._lookup_metric_definition(
                "PwrgridConMeasure", str(i)
            )
            self.assertTrue(definition["catalog_table_mismatch"])
        self.assertTrue(
            all(r["match_basis"] == "object_type_match" for r in first["rows"])
        )

    def test_independent_scopes_and_conflicts(self):
        names = {"16012001": "调度口径风电有功功率", "51112001": "含低压分布式口径光伏有功功率",
                 "51032001": "含低压分布式口径发受电有功功率"}
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID=k, OBJ_ID="0101", NAME_CHN=v),
                       dict(MEAS_ID=k, OBJ_ID="0101")) for k, v in names.items()
        ])
        goals = ["风电", "光伏", "负荷"]
        scopes = ["调度口径", "含低压分布式口径", "含低压分布式口径"]
        rows = self.bus.discover(business_goals=goals, business_scopes=scopes)["business_resolutions"]
        self.assertEqual([r["metric"]["MEAS_ID"] for r in rows], list(names))
        self.assertEqual([r["requested_scope"] for r in rows], scopes)
        for args in [dict(business_goals=goals[:2]), dict(business_goal="风电"),
                     dict(business_goals=goals, business_scope="调度口径")]:
            with self.assertRaisesRegex(ValueError, "business_scopes"):
                self.bus.discover(**args, business_scopes=scopes)
        mismatch = self.bus.discover(business_goals=["16012001"], business_scopes=["全社会口径"])
        self.assertNotIn("metric", mismatch["business_resolutions"][0])
        self.assertFalse(mismatch["next_actions"])

    def test_repository_snapshot_all_grid_metrics_recalled(self):
        path = (
            Path(__file__).resolve().parents[1]
            / "docs/validation/live-operating-inputs-2026-10-26/measure-switch-generator.json"
        )
        snapshot = json.loads(path.read_text())
        rows = [
            normalized(
                "metrics", row, {"MEAS_ID": row["MEAS_ID"], "OBJ_ID": row["OBJ_ID"]}
            )
            for row in snapshot
        ]
        self.seed("dictionary:metrics", rows)
        result = self.cat.directory(
            "metrics", table="SG_CON_PWRGRID_B", limit=200, allow_source=False
        )
        self.assertEqual(
            result["reported_count"], sum(row["OBJ_ID"] == "0101" for row in snapshot)
        )
        self.assertEqual(result["reported_count"], 422)
        ranked = search_atlas_metrics(
            self.cat,
            "负荷",
            method="PwrgridConMeasure",
            business_scope="含低压分布式口径",
        )
        self.assertEqual(ranked[0]["MEAS_ID"], "51032001")
        self.assertFalse(
            any(
                "负荷控制" in row["NAME_CHN"] or "预测" in row["NAME_CHN"]
                for row in ranked
            )
        )
        for row in snapshot:
            if row["OBJ_ID"] == "0101":
                result = self.bus.measurements()._lookup_metric_definition(
                    "PwrgridConMeasure", row["MEAS_ID"]
                )
                self.assertGreater(result["reported_count"], 0)

    def test_lazy_upgrade_and_actual_ranking(self):
        rows = [
            normalized(
                "metrics",
                {"MEAS_ID": str(i), "NAME_CHN": name, "OBJ_ID": "0101"},
                {"OBJ_ID": "0101"},
            )
            for i, name in enumerate(
                ["风电短期预测", "风电有功", "光伏有功", "电网负荷"]
            )
        ]
        self.seed("dictionary:metrics", rows)
        results = search_atlas_metrics(self.cat, "风电", method="PwrgridConMeasure")
        self.assertEqual(results[0]["NAME_CHN"], "风电有功")
        self.assertEqual(self.cat.atlas()["dictionary:metrics"], "one")
        results = search_atlas_metrics(
            self.cat, "新能源渗透率", method="PwrgridConMeasure"
        )
        self.assertIn(
            "analyze_national_measurement_series",
            [x["suggested_tool"] for x in results],
        )

    def test_family_examples_bounded_and_raw_code(self):
        items = [
            normalized(
                "tables",
                {"TABLE_NAME_ENG": "翻译", "TABLE_NAME_CHN": str(i)},
                {"TABLE_NAME_ENG": "SG_TEST_H1_MEA_" + str(i)},
            )
            for i in range(7)
        ]
        self.seed("dictionary:tables", items)
        family = summarize_table_families(self.cat)[0]
        self.assertEqual(
            (family["family"], family["count"], len(family["tables"])),
            ("_H1_MEA_", 7, 3),
        )

    def test_object_alias_ambiguity(self):
        items = [
            normalized(
                "objects",
                {"ID": str(i), "NAME": name},
                {"ID": str(i)},
                "SG_CON_PWRGRID_B",
            )
            for i, name in enumerate(["安徽电网", "安徽省网"])
        ]
        self.seed("model:SG_CON_PWRGRID_B", items)
        result = resolve_object_locally(self.cat, "SG_CON_PWRGRID_B", "安徽")
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(len(result["choice_points"]), 1)

    def test_expired_composites_share_complete_scoped_source_pages(self):
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID="old", NAME_CHN="过期风电", OBJ_ID="0101"), {})
        ])
        self.cat.clock = lambda: 1000 + 86400
        calls = []

        def live(kind, query, table, page_index, limit, *args, **kwargs):
            calls.append((kind, query, table, page_index))
            code, name = [("wind", "调度口径风电有功功率"), ("solar", "调度口径光伏有功功率")][page_index-1]
            return dict(rows=[dict(MEAS_ID=code, NAME_CHN=name, OBJ_ID="电网")],
                        codes=[dict(OBJ_ID="0101")], reported_count=2,
                        next_page=2 if page_index == 1 else None)

        self.bus._live_directory = live
        result = self.bus.discover(business_goals=["调度口径新能源总出力", "新能源渗透率", "净负荷"])
        self.assertEqual(calls, [("metrics", "", "SG_CON_PWRGRID_B", n) for n in (1, 2)])
        for item in result["business_resolutions"]:
            self.assertEqual(item["state"], "needs_component_selection")
            self.assertEqual(item["metric_read_from"], "source")
            self.assertEqual({m["MEAS_ID"] for m in item["atlas_metric_candidates"]}, {"wind", "solar"})
            self.assertFalse(item["next_actions"])
            self.assertNotIn("metric", item)

    def test_incomplete_component_pages_never_select_a_metric(self):
        def live(*args, **kwargs):
            return dict(rows=[dict(MEAS_ID="wind", NAME_CHN="风电有功", OBJ_ID="0101")],
                        codes=[{}], reported_count=2, next_page=None)

        self.bus._live_directory = live
        item = self.bus.discover(business_goal="新能源总出力")["business_resolution"]
        self.assertEqual(item["state"], "metric_catalog_incomplete")
        self.assertFalse(item["next_actions"])
        self.assertNotIn("metric", item)

    def test_metrics_refresh_before_large_field_catalog(self):
        calls = []
        self.cat.request("dictionary:fields")
        self.cat.request("dictionary:metrics")

        def live(kind, **kwargs):
            calls.append(kind)
            return dict(rows=[], codes=[], reported_count=0, next_page=None)

        self.bus._live_directory = live
        self.cat.advance(manual=True)
        self.assertEqual(calls[0], "metrics")

    def test_page_all_matches_and_stable_history(self):
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID=str(i), NAME_CHN=f"风电有功{i}", OBJ_ID="0101"), {})
            for i in range(21)
        ])
        self.seed("model:SG_CON_PWRGRID_B", [
            normalized("objects", dict(ID="g", NAME="甲电网"), {}, "SG_CON_PWRGRID_B")
        ])
        self.bus.measurements().binding_atlas.record_observation(
            self.bus.fingerprint, "PwrgridConMeasure", "g", "19", "s",
            status="verified_non_empty", point_count=7)
        ids = []
        for page in range(1, 4):
            result = self.bus.discover(business_goal="风电", object_name="甲", choice_page=page)
            point = result["choice_points"][0]
            self.assertEqual(point["total_candidates"], 21)
            self.assertEqual(point["next_choice_page"], page+1 if page < 3 else None)
            ids.extend(r["MEAS_ID"] for r in point["candidates"])
            if page == 1:
                self.assertEqual(point["candidates"][0]["history"]["last_point_count"], 7)
        self.assertEqual(len(ids), 21)
        self.assertEqual(set(ids), set(map(str, range(21))))

    def test_dynamic_metric_owner_requires_unique_current_base_table(self):
        self.seed("dictionary:tables", [
            normalized("tables", dict(TABLE_NAME_ENG=name, OBJECT_CODE=code), {})
            for code,name in [("9001","UNIQUE_B"),("9002","A_B"),("9002","B_B")]
        ])
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID="1", NAME_CHN="有功", OBJ_ID=code), {})
            for code in ("9001","9002")
        ])
        result = self.bus.search_directory("metrics", table="UNIQUE_B", access_mode="cache")
        owner = result["rows"][0]["metric_owner"]
        self.assertEqual(owner["object_table"], "UNIQUE_B")
        self.assertEqual(owner["route_status"], "no_native_route")
        result = self.bus.search_directory("metrics", object_code="9002", access_mode="cache")
        self.assertIsNone(result["rows"][0]["metric_owner"]["object_table"])

    def test_staged_pages_never_replace_active_generation_early(self):
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID="1", NAME_CHN="旧风电", OBJ_ID="0101"), {})
        ])
        self.cat.atlas()
        self.cat.request("dictionary:metrics")
        def live(kind, page_index, **kwargs):
            return dict(rows=[dict(MEAS_ID=str(page_index), NAME_CHN="新风电", OBJ_ID="0101")],
                        codes=[{}], reported_count=2, next_page=2 if page_index == 1 else None)
        self.bus._live_directory = live
        policy = self.cat.policy()
        self.cat.policy = lambda: dict(policy, max_pages_per_tick=1)
        self.cat.advance(manual=True)
        self.assertEqual([m["NAME_CHN"] for m in search_atlas_metrics(self.cat,"风电")], ["旧风电"])
        self.cat.advance(manual=True)
        self.assertEqual([m["NAME_CHN"] for m in search_atlas_metrics(self.cat,"风电")], ["新风电"]*2)

    def test_object_source_page_never_converts_last_row_to_unique_choice(self):
        self.seed("dictionary:metrics", [
            normalized("metrics", dict(MEAS_ID="1", NAME_CHN="风电有功", OBJ_ID="0101"), {})
        ])
        def read(*args, page_size, page_index, **kwargs):
            rows = [dict(ID=str(i), NAME="同名") for i in range(3)]
            a = (page_index-1)*page_size
            return dict(rows=rows[a:a+page_size], codes=[{}]*len(rows[a:a+page_size]),
                        reported_count=3, next_page=2 if page_index==1 else None)
        self.bus.query_model_records = read
        result = self.bus.discover(business_goals=["风电有功"], object_name="同名",
                                   choice_page_size=2, choice_page=2)
        point = result["choice_points"][0]
        self.assertEqual(point["total_candidates"], 3)
        self.assertEqual([r["ID"] for r in point["candidates"]], ["2"])
        self.assertNotIn("object", result["business_resolutions"][0])
        self.assertFalse(result["next_actions"])

    def test_retirement_preserves_active_and_paused_pages(self):
        with self.cat.db() as db:
            db.execute("INSERT INTO targets(key,active,staging) VALUES('dictionary:tables','live','next')")
            db.executemany("INSERT INTO atlas_table_families VALUES(?, 'table', '{}')",
                           [('old',), ('live',), ('next',)])
            self.cat._retire_atlas(db, 'dictionary:tables')
            self.assertEqual({r[0] for r in db.execute("SELECT generation FROM atlas_table_families")},
                             {'live','next'})
