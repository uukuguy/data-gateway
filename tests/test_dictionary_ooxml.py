import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from scripts.build_dictionary_ooxml import extract


class DictionaryOoxmlTests(unittest.TestCase):
    def test_markdown_verification_keeps_cells_and_paragraph_order(self):
        from scripts.validate_dictionary_markdown import validate_content

        records = [
            {"kind": "paragraph", "block": 1, "text": "开头"},
            {"kind": "table_row", "table": 2, "row": 3, "cells": ["01", "容量\n字段", "", "a|b"]},
            {"kind": "paragraph", "block": 3, "text": "结尾"},
        ]
        markdown = "# 标题\n\n开头\n\n| 01 | 容量 / 字段 |  | a\\|b |\n\n结尾\n"
        self.assertEqual(validate_content("例.docx", records, markdown), (1, 2))
        with self.assertRaisesRegex(ValueError, "table 2 row 3"):
            validate_content("例.docx", records, markdown.replace(" |  | ", " | "))
        with self.assertRaisesRegex(ValueError, "paragraph at block 3"):
            validate_content("例.docx", records, markdown.replace("结尾", ""))

    def test_rows_preserve_codes_empty_cells_and_coordinates(self):
        document = """<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body><w:p><w:r><w:t>对象清单</w:t></w:r></w:p><w:tbl><w:tr>
          <w:tc><w:p><w:r><w:t>0101</w:t><w:br/><w:t>电网</w:t></w:r></w:p></w:tc>
          <w:tc><w:p/></w:tc></w:tr></w:tbl></w:body></w:document>"""
        with TemporaryDirectory() as temp:
            source = Path(temp) / "模型.doc"
            with ZipFile(source, "w") as archive:
                archive.writestr("word/document.xml", document)
            records = list(extract(source))
        self.assertEqual([record["kind"] for record in records], ["document", "paragraph", "table_row"])
        self.assertEqual(records[2]["cells"], ["0101\n电网", ""])
        self.assertEqual((records[2]["block"], records[2]["table"], records[2]["row"]), (2, 1, 1))
        self.assertEqual(len(records[0]["sha256"]), 64)

    def test_index_keeps_distinct_enum_scopes(self):
        from scripts.build_dictionary_index import semantic_rows

        def row(table, row_number, cells):
            return {"kind": "table_row", "source": "字典", "table": table,
                    "row": row_number, "cells": cells}

        records = []
        for table, name in enumerate(("SG_DIC_FIRST", "SG_DIC_SECOND"), 1):
            records.extend([
                {"kind": "paragraph", "text": f"表名：{name}"},
                row(table, 1, ["CODE", "NAME", "NOTES"]),
                row(table, 2, ["01", "可用", ""]),
            ])
        entries = list(semantic_rows(records))
        self.assertEqual([(e["scope"], e["code"]) for e in entries],
                         [("SG_DIC_FIRST", "01"), ("SG_DIC_SECOND", "01")])

    def test_relation_targets_preserve_ambiguity(self):
        from scripts.build_dictionary_index import declared_relations

        entry = {"kind": "field", "scope": "SG_SOURCE", "code": "DEV_ID", "attributes": {
            "备注": "引用SG_DEV_A_B.ID、SG_DEV_C_B.ID；状态见 SG_DIC_STATE.CODE",
        }}
        relations = list(declared_relations(entry))
        self.assertEqual(relations, [
            ("field_reference", "SG_DEV_A_B", "ID"),
            ("field_reference", "SG_DEV_C_B", "ID"),
            ("enum_reference", "SG_DIC_STATE", "CODE"),
        ])


class NationalSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_incomplete_page_preserves_previous_snapshot(self):
        from types import SimpleNamespace
        from scripts.snapshot_dictionary_national import capture

        class Session:
            async def call_tool(self, name, args):
                self.args = args
                return SimpleNamespace(isError=False, structuredContent={
                    "status": "ok", "data": {
                        "rows": [{"CODE": "0101"}], "codes": [{"CODE": "0101"}],
                        "reported_count": 2, "next_page": None,
                        "source_accessed": not getattr(self, "cached", False),
                        "read_from": "cache" if getattr(self, "cached", False) else "source",
                    },
                })

        with TemporaryDirectory() as temp:
            output = Path(temp) / "catalog.jsonl"
            output.write_text("previous snapshot")
            session = Session()
            with self.assertRaisesRegex(ValueError, "Incomplete national types"):
                await capture(session, output)
            self.assertEqual(output.read_text(), "previous snapshot")
            self.assertEqual(session.args["access_mode"], "source")
            session.cached = True
            with self.assertRaisesRegex(ValueError, "has no live source receipt"):
                await capture(session, output)
            self.assertEqual(output.read_text(), "previous snapshot")

    async def test_search_matches_literal_scope_and_returns_revision(self):
        import json
        from scripts.build_dictionary_index import build
        from data_gateway.dictionary_tools import search_standard

        records = [
            {"kind": "document"},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 1,
             "cells": ["编码", "对象类型", "中文名称", "英文名称", "序列长度", "备注"]},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 2,
             "cells": ["0101", "", "电网", "", "", ""]},
        ]
        with TemporaryDirectory() as temp:
            source = Path(temp) / "source.jsonl"
            source.write_text("\n".join(map(json.dumps, records)))
            index = Path(temp) / "index.sqlite"
            build(source, index)
            result = search_standard(index, "0101", None, None, 0, 10)
            self.assertEqual(result["rows"][0]["code"], "0101")
            self.assertEqual(len(result["revision"]), 64)
            self.assertEqual(search_standard(index, "%", None, None, 0, 10)["rows"], [])

    async def test_gateway_stdio_publishes_dictionary_and_rejects_stale_revision(self):
        import os
        import sys
        from mcp import ClientSession, StdioServerParameters
        from mcp.client.stdio import stdio_client
        from scripts.build_dictionary_index import build

        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "source.jsonl"
            source.write_text("")
            index = root / "index.sqlite"
            build(source, index)
            config = root / "gateway.json"
            config.write_text('{"toolset_sources":[],"limits":{"cache_path":null}}')
            params = StdioServerParameters(
                command=sys.executable, args=["-m", "data_gateway", "--config", str(config), "--transport", "stdio"],
                env={**os.environ, "DATA_GATEWAY_STATE_DIR": str(root / "state"),
                     "DATA_GATEWAY_STANDARD_DICTIONARY": str(index)},
            )
            async with stdio_client(params) as (reader, writer), ClientSession(reader, writer) as session:
                await session.initialize()
                tools = await session.list_tools()
                self.assertIn("search_gateway_dictionary", {tool.name for tool in tools.tools})
                response = await session.call_tool("search_gateway_dictionary", {"expected_revision": "old"})
                self.assertEqual(response.structuredContent["gaps"][0]["reason"], "dictionary_revision_changed")
                denied = await session.call_tool("search_gateway_national_catalog", {"kind": "metrics"})
                self.assertEqual(denied.structuredContent["gaps"][0]["reason"], "dictionary_source_unavailable")
                batch = await session.call_tool("search_gateway_dictionary", {"queries": ["A", "B"]})
                self.assertEqual([item["query"] for item in batch.structuredContent["data"]["query_hits"]], ["A", "B"])
                joined = await session.call_tool("resolve_gateway_metadata", {
                    "queries": ["A"], "include_metric_bindings": False,
                })
                self.assertFalse(joined.isError, joined.content)
                sections = joined.structuredContent["data"]["sections"]
                self.assertIn("dictionary", sections)
                self.assertEqual(sections["national_catalog_metrics"]["gaps"][0]["reason"],
                                 "dictionary_source_unavailable")


    def test_standard_search_points_to_metrics_only_with_authorized_catalog(self):
        from data_gateway.dictionary_tools import metric_dictionary_navigation

        args = (" S02 ", None, None)
        self.assertEqual(metric_dictionary_navigation(*args, set()), [])
        visible = {"search_national_directory"}
        actions = metric_dictionary_navigation(*args, visible)
        self.assertEqual(actions[0]["tool"], "search_gateway_metric_bindings")
        self.assertEqual(actions[0]["arguments"], {"query": "S02"})
        self.assertFalse(actions[0]["requested_window_verified"])
        self.assertEqual(metric_dictionary_navigation("ID", "field", "SG_CON_PLANT_B", visible), [])
        self.assertEqual(metric_dictionary_navigation("", None, None, visible), [])
        from data_gateway.dictionary_tools import annual_field_navigation

        partition = "SG_CON_PWRGRID_H_ISOTHERMALRATE_RESULT_2026"
        self.assertEqual(annual_field_navigation("COOLING_LOAD_MAX", "field", partition, False, visible), [{
            "tool": "search_gateway_national_catalog",
            "arguments": {"kind": "fields", "table": partition, "query": "COOLING_LOAD_MAX"},
            "purpose": "inspect_exact_partition_fields",
            "requested_window_verified": False,
        }])
        self.assertEqual(annual_field_navigation("", "field", partition, False, set()), [])
        self.assertEqual(annual_field_navigation("", "field", partition, True, visible), [])

    def test_binding_hides_unpublished_routes_and_preserves_ambiguity(self):
        from data_gateway.dictionary_tools import find_metric_bindings

        self.assertEqual(find_metric_bindings("13052001", set()), [])
        visible = {"prepare_national_query"}
        rows = find_metric_bindings("13052001", visible)
        self.assertEqual(rows[0]["table"], "SG_CON_PWRGRID_H1_MEA_2026")
        self.assertEqual(rows[0]["resolution"]["arguments"], {"metric_id": "13052001"})
        self.assertEqual(rows[0]["resolution"]["metric_value"], "13052001")
        for query in ("风电 实际 接入电网", "接入电网口径风电实际", "吉林电网 风电 接入电网口径 实际 出力"):
            self.assertEqual(find_metric_bindings(query, visible)[0]["code"], "13052001")
        rows = find_metric_bindings("00002026", visible)
        self.assertEqual({row["object_scope"] for row in rows}, {"grid", "section"})
        self.assertTrue(any(row["status"] == "binding_unverified" for row in rows))

    def test_physical_search_keeps_schema_and_standard_evidence_separate(self):
        import json
        from data_gateway.dictionary_tools import search_physical
        from scripts.build_dictionary_index import build

        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "standards.jsonl"
            source.write_text("\n".join(map(json.dumps, [
                {"kind": "paragraph", "text": "表名：POWER"},
                {"kind": "table_row", "source": "标准", "table": 1, "row": 1,
                 "cells": ["序号", "属性名", "英文属性名", "数据类型", "约束条件", "备注"]},
                {"kind": "table_row", "source": "标准", "table": 1, "row": 2,
                 "cells": ["1", "标识", "ID", "VC(18)", "PK", ""]},
            ])))
            snapshot = root / "dameng.jsonl"
            snapshot.write_text("\n".join(map(json.dumps, [
                {"kind": "columns", "schema": "A", "attributes": {
                    "TABLE_NAME": "POWER", "COLUMN_NAME": "ID", "DATA_TYPE": "VARCHAR", "DATA_LENGTH": 32,
                }},
                {"kind": "columns", "schema": "B", "attributes": {
                    "TABLE_NAME": "POWER", "COLUMN_NAME": "ID", "DATA_TYPE": "VARCHAR", "DATA_LENGTH": 32,
                }},
                {"kind": "metric_declarations", "schema": "A", "attributes": {
                    "OBJ_ID": "0101", "MEAS_ID": "00002026", "TABLE_NAME_ENG": None,
                    "NAME_CHN": "受阻电力",
                }},
                {"kind": "manifest", "source": "epri-dameng", "schemas": ["A", "B"],
                 "finished_at": "2026-12-07", "counts": {"columns": 2, "metric_declarations": 1}},
            ])))
            index = root / "index.sqlite"
            build(source, index, dameng=snapshot)
            chinese = search_physical(index, "标识", "A", None, 0, 20)
            match, = chinese["rows"]
            self.assertEqual(match["schema"], "A")
            self.assertEqual(match["column_name"], "ID")
            self.assertEqual(match["standard_declarations"][0]["label"], "标识")
            result = search_physical(index, "ID", "A", "POWER", 0, 10)
            self.assertEqual([row["schema"] for row in result["rows"]], ["A"])
            self.assertEqual(result["evidence_scope"], "dameng_catalog_visibility")
            self.assertEqual(result["rows"][0]["standard_declarations"][0]["type_comparison"],
                             "catalog_length_differs")
            metric = search_physical(index, "00002026", "A", None, 0, 10)["rows"][0]
            self.assertEqual(metric["attributes"]["OBJ_ID"], "0101")
            self.assertIsNone(metric["table_name"])
            self.assertEqual(search_physical(index, "受阻电力", "A", None, 0, 10)["rows"], [metric])

    def test_national_snapshot_preserves_original_codes(self):
        import json
        from scripts.build_dictionary_index import build
        from data_gateway.dictionary_tools import search_national
        from scripts.compare_dictionary_national import compare

        with TemporaryDirectory() as temp:
            root = Path(temp)
            standard = root / "standards.jsonl"
            standard.write_text("")
            national = root / "national.jsonl"
            national.write_text("\n".join(map(json.dumps, [
                {"kind": "metrics", "page": 1, "position": 1,
                 "attributes": {"MEAS_ID": "风电", "NAME_CHN": "风电"},
                 "source_codes": {"MEAS_ID": "00123456"}},
                *[
                    {"kind": "fields", "page": 1, "position": position,
                     "attributes": {"TABLE_NAME_ENG": table, "PROPERTY_NAME_ENG": "TEMPERATURE"},
                     "source_codes": {"TABLE_NAME_ENG": None}}
                    for position, table in enumerate(("SG_WEATHER_2025", "SG_WEATHER_2026"), 1)
                ],
                {"kind": "manifest", "source": "epri-national-dispatch-bus",
                 "counts": {"types": 0, "tables": 0, "fields": 2, "metrics": 1}},
            ])))
            index = root / "index.sqlite"
            build(standard, index, national=national)
            result = search_national(index, "00123456", "metrics", 0, 10)
            self.assertEqual(result["rows"][0]["source_codes"]["MEAS_ID"], "00123456")
            self.assertEqual(result["rows"][0]["attributes"]["MEAS_ID"], "风电")
            scoped = search_national(index, "TEMPERATURE", "fields", 0, 10, table="SG_WEATHER_2026")
            field, = scoped["rows"]
            self.assertEqual(field["attributes"]["TABLE_NAME_ENG"], "SG_WEATHER_2026")
            dameng = root / "dameng.jsonl"
            dameng.write_text("\n".join(map(json.dumps, [
                {"kind": "metric_declarations", "schema": "A", "attributes": {
                    "MEAS_ID": "00123456", "OBJ_ID": "0101", "TABLE_NAME_ENG": "SG_CON_PWRGRID_B",
                }},
                {"kind": "manifest", "source": "epri-dameng", "schemas": ["A"],
                 "counts": {"metric_declarations": 1}},
            ])))
            build(standard, index, national=national, dameng=dameng)
            comparison, = compare(index, "A")
            self.assertEqual(comparison["status"], "same_code_scope_differs_or_unresolved")
            self.assertFalse(comparison["business_equivalence_verified"])

    def test_wide_table_query_keeps_source_and_half_open_window(self):
        from data_gateway.dictionary_tools import historical_metric_arguments

        args = historical_metric_arguments(
            "13052001", "0101220000", "0021220000",
            "2026-06-15T12:00:00+08:00", "2026-06-15T13:00:00+08:00",
        )
        filters = {row["field"] + ":" + row["op"]: row["value"] for row in args["filters"]}
        self.assertEqual(filters["DATASOURCE_ID:eq"], "0021220000")
        self.assertEqual(filters["CREATE_TIME:lt"], "2026-06-15 13:00:00")
        self.assertEqual(args["columns"][-1], "V59")
        with self.assertRaises(ValueError):
            historical_metric_arguments("00002026", "0101220000", "0021220000",
                                        "2026-06-15T12:00:00+08:00", "2026-06-15T13:00:00+08:00")

    async def test_national_multi_page_capture_can_be_imported_and_searched(self):
        import json
        from types import SimpleNamespace
        from data_gateway.dictionary_tools import search_national
        from scripts.build_dictionary_index import build
        from scripts.snapshot_dictionary_national import capture

        class Session:
            async def call_tool(self, name, args):
                self.calls.append((name, args["kind"], args["page_index"]))
                kind, page = args["kind"], args["page_index"]
                data = {"rows": [], "codes": [], "reported_count": 0, "next_page": None}
                if kind == "metrics":
                    data = {
                        "rows": [{"NAME_CHN": "省网负荷"}],
                        "codes": [{"MEAS_ID": f"{page:08d}"}],
                        "reported_count": 2, "next_page": 2 if page == 1 else None,
                    }
                data.update(source_accessed=True, read_from="source")
                return SimpleNamespace(isError=False, structuredContent={"status": "ok", "data": data})

        with TemporaryDirectory() as temp:
            root = Path(temp)
            national = root / "national.jsonl"
            session = Session()
            session.calls = []
            counts = await capture(session, national)
            self.assertEqual(counts, {"types": 0, "tables": 0, "fields": 0, "metrics": 2})
            self.assertEqual(session.calls[-1], ("search_national_directory", "metrics", 2))
            manifest = json.loads(national.read_text().splitlines()[-1])
            self.assertEqual(manifest["transaction_snapshot_verified"], False)
            stand = root / "standards.jsonl"
            stand.write_text("")
            index = root / "catalog.sqlite"
            build(stand, index, national=national)
            first = search_national(index, "省网负荷", "metrics", 0, 1)
            second = search_national(index, "省网负荷", "metrics", first["next_offset"], 1, first["revision"])
            self.assertEqual(second["rows"][0]["source_codes"]["MEAS_ID"], "00000002")
            self.assertIsNone(second["next_offset"])

    def test_standard_detail_follows_enum_reference(self):
        import json
        from data_gateway.dictionary_tools import describe_standard
        from scripts.build_dictionary_index import build

        records = [
            {"kind": "paragraph", "text": "表名：SG_SOURCE"},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 1,
             "cells": ["序号", "属性名", "英文属性名", "数据类型", "约束条件", "备注"]},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 2,
             "cells": ["1", "状态", "STATE", "INT", "", "SG_DIC_STATE.CODE；SG_DIC_MISSING.CODE"]},
            {"kind": "paragraph", "text": "表名：SG_DIC_STATE"},
            {"kind": "table_row", "source": "标准", "table": 2, "row": 1,
             "cells": ["CODE", "NAME", "NOTES"]},
            {"kind": "table_row", "source": "标准", "table": 2, "row": 2,
             "cells": ["01", "可用", ""]},
        ]
        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "standards.jsonl"
            source.write_text("\n".join(map(json.dumps, records)))
            index = root / "index.sqlite"
            build(source, index)
            detail = describe_standard(index, "标准", 1, 2)
            relations = {row["target"]: row for row in detail["entry"]["relations"]}
            relation = relations["SG_DIC_STATE"]
            self.assertEqual(relation["search"], {"kind": "enum_value", "scope": "SG_DIC_STATE"})
            self.assertEqual(relation["target_status"], "present_in_standard")
            self.assertEqual(relations["SG_DIC_MISSING"]["target_status"], "missing_in_standard")
            self.assertEqual(describe_standard(index, "标准", 1, 2, "old")["changed"], True)

    def test_standard_index_preserves_raw_identifier_and_original_hash(self):
        from scripts.build_dictionary_index import semantic_rows

        records = [
            {"kind": "document", "sha256": "a" * 64},
            {"kind": "paragraph", "text": "表名：SG_CON_PWRGRID_B"},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 1,
             "cells": ["序号", "属性名", "英文属性名", "数据类型", "约束条件", "备注"]},
            {"kind": "table_row", "source": "标准", "table": 1, "row": 2,
             "cells": ["1", "容量", "MAXPOWER_CAPACI\nTY", "INT", "", ""]},
        ]
        row, = semantic_rows(records)
        self.assertEqual(row["code"], "MAXPOWER_CAPACITY")
        self.assertEqual(row["attributes"]["英文属性名"], "MAXPOWER_CAPACI\nTY")
        self.assertEqual(row["source_sha256"], "a" * 64)

    def test_dameng_type_comparison_distinguishes_decimal_scale(self):
        from scripts.compare_dictionary_dameng import compare_type

        column = {"DATA_TYPE": "DEC", "DATA_PRECISION": "16", "DATA_SCALE": "4"}
        self.assertEqual(compare_type("N(16,4)", column), "declared_type_matched")
        self.assertEqual(compare_type("N(16,2)", column), "type_parameters_differ")
        self.assertEqual(compare_type("VC(18)", column), "type_family_differs")
        self.assertEqual(compare_type("UNSPECIFIED", column), "standard_type_unmapped")

    async def test_route_replay_checks_native_source_and_samples(self):
        from types import SimpleNamespace
        from scripts.validate_dictionary_metric_route import replay
        from data_gateway.dictionary_tools import historical_metric_arguments

        case = {
            "metric_id": "13052001", "object_id": "0101220000", "source_id": "0021220000",
            "start_time": "2026-06-15T12:00:00+08:00", "end_time": "2026-06-15T13:00:00+08:00",
        }
        row = {"ID": case["object_id"], "DATASOURCE_ID": case["source_id"],
               "MEAS_TYPE": case["metric_id"], "CREATE_TIME": 1781496000000, "V00": "1.5"}

        class Session:
            async def call_tool(self, name, arguments):
                if name == "resolve_gateway_metric_query":
                    data = {"tool": "prepare_national_query", "arguments": historical_metric_arguments(**arguments),
                            "requested_window_verified": False}
                elif name == "prepare_national_query":
                    assert arguments["table"] == "SG_CON_PWRGRID_H1_MEA_2026"
                    data = {"job_id": "fixture"}
                elif name == "advance_national_query":
                    data = {"state": "succeeded"}
                elif name == "read_national_result":
                    data = {"rows": [row], "source_codes": [{}]}
                else:
                    raise AssertionError(name)
                return SimpleNamespace(isError=False, structuredContent={"status": "ok", "data": data})

        self.assertEqual((await replay(Session(), case))["finite_minute_slots"], 1)
        row["DATASOURCE_ID"] = "0021330000"
        with self.assertRaisesRegex(ValueError, "DATASOURCE_ID"):
            await replay(Session(), case)

    def test_metric_navigation_preserves_intent_and_visible_tools(self):
        from data_gateway.dictionary_tools import metric_navigation

        self.assertEqual(metric_navigation("抽蓄利用率", set()), [])
        actions = metric_navigation("抽蓄利用率", {"discover_national_bus"})
        self.assertEqual(actions[0]["tool"], "discover_national_bus")
        self.assertEqual(actions[0]["arguments"], {"business_goal": "抽蓄利用率"})
        self.assertFalse(actions[0]["requested_window_verified"])
        actions = metric_navigation("00002026", {"search_national_directory"})
        self.assertEqual(actions[0]["arguments"], {"kind": "metrics", "query": "00002026"})
        self.assertEqual(actions[0]["requires"], ["object_table"])

    def test_standard_navigation_from_object_to_table_to_field(self):
        import json
        from scripts.build_dictionary_index import build
        from data_gateway.dictionary_tools import search_standard

        headers = [
            ["编码", "对象类型", "中文名称", "英文名称", "序列长度", "备注"],
            ["对象编码", "英文表名", "中文表名", "备注"],
            ["序号", "属性名", "英文属性名", "数据类型", "约束条件", "备注"],
        ]
        data = [
            ["0101", "", "电网", "", "", ""],
            ["0101", "SG_CON_PWRGRID_B", "电网基本信息", ""],
            ["1", "电网 ID", "ID", "VC(18)", "PK", ""],
        ]
        records = []
        for table, (header, cells) in enumerate(zip(headers, data), 1):
            if table == 3:
                records.append({"kind": "paragraph", "text": "表名：SG_CON_PWRGRID_B"})
            records.extend({"kind": "table_row", "source": "标准", "table": table,
                            "row": row, "cells": values}
                           for row, values in enumerate((header, cells), 1))
        with TemporaryDirectory() as temp:
            source = Path(temp) / "standards.jsonl"
            source.write_text("\n".join(map(json.dumps, records)))
            index = Path(temp) / "dictionary.sqlite"
            build(source, index)
            obj = search_standard(index, "0101", "object_type", None, 0, 20)["rows"][0]
            table = search_standard(index, offset=0, limit=20, **obj["children_search"])["rows"][0]
            field = search_standard(index, offset=0, limit=20, **table["children_search"])["rows"][0]
            self.assertEqual(field["code"], "ID")

    def test_full_metric_catalog_keeps_code_distinct_from_physical_quantity(self):
        import json
        from data_gateway.dictionary_tools import search_metric_declarations
        from scripts.build_dictionary_index import build

        with TemporaryDirectory() as temp:
            root = Path(temp)
            source = root / "standards.jsonl"
            source.write_text("")
            national = root / "national.jsonl"
            national.write_text("\n".join(map(json.dumps, [
                {"kind": "metrics", "page": 1, "position": 1, "attributes": {
                    "MEAS_ID": "13052001", "MEAS_TYPE": 2001, "OBJ_ID": "0101",
                    "NAME_CHN": "接入电网口径风电电力", "TABLE_NAME_ENG": "SG_DEV_GENERATOR_B",
                }, "source_codes": {"MEAS_ID": None}},
                {"kind": "manifest", "source": "epri-national-dispatch-bus",
                 "counts": {"types": 0, "tables": 0, "fields": 0, "metrics": 1}},
            ])))
            index = root / "index.sqlite"
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps({"S06": {"case": "S06", "metric_mentions": ["13052001"]}}))
            build(source, index, national=national, business_evidence=evidence)
            row, = search_metric_declarations(index, "接入电网 风电", [], 0, 20)["rows"]
            self.assertEqual(row["metric_id"], "13052001")
            self.assertEqual(search_metric_declarations(index, "s06", [], 0, 20)["rows"], [row])
            self.assertEqual(search_metric_declarations(index, "S07", [], 0, 20)["rows"], [])
            self.assertEqual(row["physical_quantity_code"], 2001)
            self.assertFalse(row["requested_window_verified"])
            self.assertEqual(search_metric_declarations(index, "2001", [], 0, 20)["rows"], [])
            self.assertTrue(search_metric_declarations(index, "13052001", [], 0, 20, "old")["changed"])

    def test_metric_scope_reconciliation_blocks_cross_object_native_route(self):
        from scripts.audit_dictionary_metric_coverage import preflight_route

        methods = {"SG_DEV_GENERATOR_B": "GeneratorDevMeasure"}
        scopes = {"SG_DEV_GENERATOR_B": {"1101"}}
        reason, action = preflight_route("13052001", "0101", "SG_DEV_GENERATOR_B", methods, scopes)
        self.assertEqual(reason, "declared_table_object_conflict")
        self.assertIsNone(action)
        methods["SG_CON_PWRGRID_B"] = "PwrgridConMeasure"
        for table in ("SG_DEV_GENERATOR_B", ""):
            reason, action = preflight_route("13052001", "0101", table, methods, scopes)
            self.assertEqual(reason, "source_scope_window_not_verified_with_table_mismatch")
            self.assertEqual(action["arguments"]["method"], "PwrgridConMeasure")
        reason, action = preflight_route("00002001", "1101", "SG_DEV_GENERATOR_B", methods, scopes)
        self.assertEqual(reason, "source_scope_window_not_verified")
        self.assertEqual(action["arguments"]["metric_id"], "00002001")
        self.assertTrue(action["catalog_only"])

    def test_business_evidence_follows_metric_codes_found_from_business_terms(self):
        import json
        from data_gateway.dictionary_tools import find_business_evidence, find_metric_bindings
        from scripts.build_dictionary_index import build

        with TemporaryDirectory() as temp:
            root = Path(temp)
            standard = root / "standards.jsonl"
            standard.write_text("")
            evidence = root / "evidence.json"
            evidence.write_text(json.dumps({
                "S06": {"case": "S06", "metric_mentions": ["13052001"]},
                "Q08": {"case": "Q08", "metric_mentions": ["00002001"]},
                "Q10": {"case": "Q10", "metric_mentions": ["11032001"],
                        "route_evidence": "降温负荷：历史案例说明"},
            }))
            index = root / "index.sqlite"
            build(standard, index, business_evidence=evidence)
            query = "吉林电网 风电 接入电网口径 实际 出力"
            codes = {row["code"] for row in find_metric_bindings(query, {"prepare_national_query"})}
            self.assertEqual([row["case"] for row in find_business_evidence(index, query, codes)], ["S06"])
            self.assertEqual([row["case"] for row in find_business_evidence(index, "降温负荷")], ["Q10"])
            self.assertEqual(find_business_evidence(index, "负荷"), [])

    def test_business_table_navigation_checks_exact_catalog_identity(self):
        from data_gateway.dictionary_tools import business_table_navigation

        evidence = [{"case": "Q10", "table_mentions": ["SG_COOLING_2026", "SG_COOLING_2027", "SG_META_TABLE"]}]
        rows = business_table_navigation(evidence, {"SG_COOLING_2026"}, "rev")
        visible, missing = rows
        self.assertEqual(visible["case"], "Q10")
        self.assertEqual(visible["navigation"]["arguments"], {
            "kind": "fields", "table": "SG_COOLING_2026", "expected_revision": "rev",
        })
        self.assertFalse(visible["requested_window_verified"])
        self.assertEqual(missing["status"], "not_listed_in_catalog_snapshot")
        self.assertIsNone(missing["navigation"])
