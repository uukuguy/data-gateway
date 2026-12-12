import unittest

from data_gateway.dictionary_tools import merged_search_pages


class DictionaryBatchRegressionTests(unittest.TestCase):
    def test_every_keyword_page_is_recoverable_after_merge(self):
        pages = [
            ("A", {"rows": [{"id": "a"}, {"id": "shared"}], "next_offset": 2}),
            ("B", {"rows": [{"id": "shared"}, {"id": "b"}], "next_offset": None}),
        ]
        result = merged_search_pages(pages, 2)
        self.assertEqual({row["id"] for row in result["rows"]}, {"a", "shared", "b"})
        self.assertEqual(result["query_hits"][0]["next_offset"], 2)
        self.assertEqual(result["query_hits"][1]["rows"], pages[1][1]["rows"])
        self.assertTrue(result["truncated"])


class SnapshotRevisionTests(unittest.TestCase):
    def test_evidence_rejects_changed_snapshot(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        import sqlite3
        from data_gateway.dictionary_tools import find_business_evidence

        with TemporaryDirectory() as temporary:
            path = Path(temporary) / "index.sqlite"
            with sqlite3.connect(path) as db:
                db.execute("CREATE TABLE snapshot(revision TEXT)")
                db.execute("INSERT INTO snapshot VALUES ('new')")
            with self.assertRaisesRegex(ValueError, "dictionary_revision_changed"):
                find_business_evidence(path, "S01", expected_revision="old")


class NationalBatchRegressionTests(unittest.TestCase):
    def test_keyword_pages_and_continuations_are_preserved(self):
        from unittest.mock import Mock
        from epri_national_dispatch_bus.operations import NationalBus

        bus = object.__new__(NationalBus)
        catalog = Mock()
        catalog.directory.side_effect = [
            {"rows": [{"NAME": "a"}, {"NAME": "shared"}],
             "codes": [{"ID": "a"}, {"ID": "shared"}], "next_page": 2, "reported_count": 3},
            {"rows": [{"NAME": "shared"}, {"NAME": "b"}],
             "codes": [{"ID": "shared"}, {"ID": "b"}], "next_page": None, "reported_count": 2},
        ]
        bus.directory_catalog = lambda: catalog
        page = bus.search_directory("tables", limit=2, queries=["a", "b"])
        self.assertEqual([row["NAME"] for row in page["rows"]], ["a", "shared", "b"])
        self.assertEqual(page["query_hits"][0]["next_page"], 2)
        self.assertEqual(page["query_hits"][1]["rows"][-1]["NAME"], "b")
        self.assertTrue(page["truncated"])


def test_random_union_and_matching_terms_survive_paging():
    from random import Random
    rng = Random(97)
    for _ in range(100):
        base = {word: rng.sample(range(30), rng.randint(0, 30)) for word in "abcd"}
        limit = rng.randint(1, 7)
        delivered = set()
        for offset in range(0, 30, limit):
            pages = [(word, {"rows": [{"id": i} for i in ids[offset:offset+limit]],
                             "next_offset": offset+limit if offset+limit < len(ids) else None})
                     for word, ids in base.items()]
            merged = merged_search_pages(pages, limit)
            for row, words in zip(merged["rows"], merged["matched_queries"]):
                assert words == [word for word, page in pages if row in page["rows"]]
                delivered.add(row["id"])
        assert delivered == set().union(*base.values())


def test_joint_receipt_preserves_binding_pages_and_evidence(tmp_path):
    import asyncio
    import sqlite3
    from types import SimpleNamespace
    from mcp.server.fastmcp import FastMCP
    from data_gateway.contracts import result
    from data_gateway.dictionary_tools import register_dictionary_tools, NATIONAL_PROVIDER, NATIONAL_QUERY
    from data_gateway.toolset_runtime import as_result

    index = tmp_path / 'index.sqlite'
    with sqlite3.connect(index) as db:
        db.executescript("""
            CREATE TABLE snapshot(revision TEXT);
            INSERT INTO snapshot VALUES ('v1');
            CREATE TABLE business_evidence(case_id TEXT, payload TEXT);
            INSERT INTO business_evidence VALUES ('S06', '{"metric_mentions":["00002026"]}');
        """)
    mcp = FastMCP('test')
    runtime = SimpleNamespace(published={NATIONAL_QUERY}, tools={
        NATIONAL_QUERY: SimpleNamespace(provider_metadata={'provider_id': NATIONAL_PROVIDER})})
    register_dictionary_tools(mcp, index=index, annotations=None,
                              platform_response=lambda data: as_result(result('ok', data)),
                              get_visible_runtime=lambda: runtime)

    async def check():
        response = await mcp.call_tool('resolve_gateway_metadata', {
            'queries': ['00002026'], 'include_national_catalog': False, 'include_dictionary': False,
            'include_slice_views': False, 'limit_per_section': 1})
        packet = response.structuredContent
        assert packet['status'] == 'ok'
        section = packet['data']['sections']['metric_bindings']
        receipt = section['receipts'][0]['data']
        assert receipt['revision'] == 'v1' and receipt['historical_evidence'] == [{'metric_mentions': ['00002026']}]
        assert receipt['evidence_scope']['live_data_verified'] is False
        assert receipt['evidence_scope']['current_window_complete'] is None
        assert receipt['declarations']['scope_unavailable'] and receipt['structured_tables'] == []
        assert len(section['rows']) == 1 and section['query_hits'][0]['next_offset'] == 1
        page = await mcp.call_tool('search_gateway_metric_bindings', {
            'query': '00002026', 'limit': 1, 'offset': 1, 'expected_revision': 'v1'})
        second = page.structuredContent['data']
        assert second['next_offset'] is None
        assert [r['object_scope'] for r in section['rows'] + second['rows']] == ['grid', 'section']
        mixed = await mcp.call_tool('resolve_gateway_metadata', {
            'queries': ['00002026'], 'include_dictionary': False, 'include_slice_views': False})
        assert mixed.structuredContent['status'] == 'partial'

    asyncio.run(check())
