import unittest
from types import SimpleNamespace
from data_gateway.cache import ResultCache
from data_gateway.coverage_report import CoverageReport

class CoverageReportTests(unittest.TestCase):
    def setUp(self):
        self.calls=0
        def sources(**kwargs):
            self.calls+=1
            if kwargs['metric_ref']=={'bad':True}:raise ValueError('bad reference')
            return {'status':'ok','data':{'sources':[],'scan_complete':True},'gaps':[],'provenance':{}}
        self.g=SimpleNamespace(catalog=SimpleNamespace(settings=SimpleNamespace(database_series=[])),
            database=SimpleNamespace(source_id='test', snapshot_id='first', binding='sqlite', origin='source', driver=SimpleNamespace(cache_identity=lambda:'v1')),
            metadata_database=None,cache=ResultCache(),discover_metric_sources=sources)
    def test_daily_persistent_reuse_and_per_item_error(self):
        service=CoverageReport(self.g)
        req=[{'metric_ref':{'id':1}},{'metric_ref':{'bad':True}}]
        a=service.query(req,'2025-01-01T00:00:00+08:00','2025-01-03T00:00:00+08:00')
        self.assertEqual(len(a['items']),4);self.assertEqual(a['items'][2]['result']['status'],'error')
        self.assertEqual(a['items'][2]['assessment'], dict(scan_complete=False, sample_status='unverified',
                                                          reported_sources=None, complete_sources=None))
        b=service.query(req[:1],'2025-01-01T00:00:00+08:00','2025-01-03T00:00:00+08:00')
        self.assertTrue(all(x['cache_hit'] for x in b['items']));self.assertEqual(self.calls,4)
    def test_budget_rejects_large_report(self):
        with self.assertRaises(ValueError):CoverageReport(self.g).query([{'metric_ref':{}}]*10,'2025-01-01T00:00:00+08:00','2025-02-01T00:00:00+08:00')

    def test_changed_snapshot_cannot_serve_old_daily_report(self):
        service = CoverageReport(self.g)
        args = ([{'metric_ref': {'id': 1}}], '2025-01-01T00:00:00+08:00', '2025-01-02T00:00:00+08:00')
        service.query(*args)
        self.assertTrue(service.query(*args)['items'][0]['cache_hit'])
        self.g.database.snapshot_id = 'next'
        self.assertFalse(service.query(*args)['items'][0]['cache_hit'])
        self.assertEqual(self.calls, 2)

    def test_incomplete_scan_is_not_a_queried_empty_window(self):
        service = CoverageReport(self.g)
        args = ([{'metric_ref': {'id': 1}}], '2025-01-01T00:00:00+08:00', '2025-01-02T00:00:00+08:00')
        self.assertTrue(service.query(*args)['all_windows_queried'])
        for status, complete, missing in [('partial', False, ['H']), ('ok', True, ['H']), ('ok', False, [])]:
            self.g.discover_metric_sources = lambda **kwargs: {
                'status':status, 'data':{'sources':[], 'scan_complete':complete, 'missing_tables':missing}}
            self.assertFalse(service.query(*args, cache_mode='refresh')['all_windows_queried'])
            self.assertFalse(service.query(*args)['all_windows_queried'])

    def test_assessment_survives_daily_cache_and_historical_reopen(self):
        from pathlib import Path
        from tempfile import TemporaryDirectory
        from data_gateway.coverage_index import CoverageIndex, source_revision

        with TemporaryDirectory() as root:
            self.g.cache = ResultCache(Path(root)/"daily.sqlite")
            service = CoverageReport(self.g)
            complete = {"coverage": {"complete": True}}
            partial = {"coverage": {"complete": False}}
            unknown = {"coverage": {"complete": False, "reason": "native_grid_alignment_unverified"}}
            cases = [
                ([], [], "no_records", 0),
                ([complete, complete], [], "complete", 2),
                ([complete, partial], [], "incomplete", 1),
                ([unknown], [], "unverified", 0),
                ([{}], [], "unverified", 0),
                ([complete], ["H"], "unverified", 1),
                ([], ["H"], "unverified", 0),
            ]
            for i, (sources, missing, status, count) in enumerate(cases):
                ref = {"id":i}
                response = {"status":"partial" if missing else "ok",
                            "data":{"sources":sources, "scan_complete":not missing,"missing_tables":missing}}
                self.g.discover_metric_sources = lambda **kw: response
                expected = dict(scan_complete=not missing, sample_status=status,
                                reported_sources=len(sources), complete_sources=count)
                for mode in ("refresh", "use"):
                    report = service.query([{"metric_ref":ref}], "2025-01-01T00:00:00+08:00",
                                           "2025-01-02T00:00:00+08:00", cache_mode=mode)
                    item, = report["items"]
                    self.assertEqual(item["assessment"], expected)
                    self.assertEqual(item["cache_hit"], mode=="use")
                    self.assertEqual(report["all_windows_queried"], not missing)
                index = CoverageIndex(Path(root)/"daily.coverage.sqlite")
                entry, = index.list(source_revision(self.g), ref)["entries"]
                self.assertEqual(entry["assessment"], expected)
                self.assertEqual(entry["result"], response)

    def test_report_does_not_infer_source_continuity_between_days(self):
        def sources(metric_ref, start_time, **kwargs):
            day = int(start_time[8:10])
            values = [{"source_id": str(day), "coverage": {"complete": True}}]
            if metric_ref["id"] == "empty":
                values = []
            return {"status":"ok", "data":{"scan_complete":True, "missing_tables":[], "sources":values}}

        self.g.discover_metric_sources = sources
        args = ([{"metric_ref":{"id":name}} for name in ("a", "empty")],
                "2025-01-01T23:55:00+08:00", "2025-01-02T00:05:00+08:00")
        service = CoverageReport(self.g)
        for mode in ("refresh", "use"):
            report = service.query(*args, cache_mode=mode)
            self.assertTrue(report["all_windows_queried"])
            self.assertFalse(report["sources_merged"])
            items = report["items"]
            self.assertEqual([item["query_index"] for item in items], [0, 0, 1, 1])
            self.assertEqual([item["assessment"]["sample_status"] for item in items],
                             ["complete", "complete", "no_records", "no_records"])
            self.assertEqual([item["result"]["data"]["sources"][0]["source_id"] for item in items[:2]],
                             ["1", "2"])

    def test_recovery_targets_failed_scans_not_sample_gaps_or_empty_days(self):
        from data_gateway.contracts import result, gap

        def sources(metric_ref, start_time, **kwargs):
            reason = metric_ref["reason"]
            if reason == "invalid_metric_reference":
                raise ValueError("invalid")
            if start_time.startswith("2025-01-01") or not reason:
                return result("ok", {"scan_complete": True, "sources": [
                    {"coverage": {"complete": False}}] if reason else []})
            if reason == "missing_annual_partition":
                return result("partial", {"scan_complete": False, "missing_tables": ["H"],
                                          "sources": []}, [gap(reason, "missing")])
            return result("error", gaps=[gap(reason, "failed")])

        self.g.discover_metric_sources = sources
        reasons = ["", "metric_revision_changed", "source_response_limit", "source_timeout",
                   "missing_annual_partition", "database_read_error", "invalid_metric_reference"]
        queries = [{"metric_ref": {"reason": r}} for r in reasons]
        start, midnight, end = ("2025-01-01T23:50:00+08:00", "2025-01-02T00:00:00+08:00",
                                "2025-01-02T00:10:00+08:00")
        service = CoverageReport(self.g)
        for mode in ("refresh", "use"):
            data = service.query(queries, start, end, cache_mode=mode)
            self.assertFalse(data["all_windows_queried"])
            expected = [(1, "rediscover_metric", midnight, end),
                        (2, "split_window", midnight, end), (3, "split_window", midnight, end),
                        (4, "check_partition", midnight, end), (5, "inspect_gaps", midnight, end),
                        (6, "rediscover_metric", start, midnight), (6, "rediscover_metric", midnight, end)]
            self.assertEqual(data["incomplete_windows"], [
                dict(query_index=i, start_time=left, end_time=right, reason=reasons[i], action=action)
                for i, action, left, right in expected])
            self.assertEqual(data["items"][0]["assessment"]["sample_status"], "no_records")
            self.assertEqual(data["items"][2]["assessment"]["sample_status"], "incomplete")
            self.assertFalse(data["items"][3]["cache_hit"])

    def test_budget_only_retries_windows_that_were_not_scanned(self):
        from unittest.mock import patch
        # Replace only the report clock. Cache and index have separate budgets.
        with patch("grid_database.domain.coverage_report.time") as clock:
            clock.monotonic.side_effect = [0, 1, 61]
            data = CoverageReport(self.g).query([{"metric_ref": {"id": 1}}],
                "2025-01-01T00:00:00+08:00", "2025-01-03T00:00:00+08:00")
        self.assertEqual(self.calls, 1)
        self.assertEqual(data["incomplete_windows"], [dict(query_index=0,
            start_time="2025-01-02T00:00:00+08:00", end_time="2025-01-03T00:00:00+08:00",
            reason="report_budget_exhausted", action="retry_window")])

    def test_mixed_recovery_reads_only_the_corrected_metric(self):
        import asyncio
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from data_gateway.coverage_index import CoverageIndex, source_revision
        from data_gateway.contracts import gap, result
        from scripts.capstone_plant_coverage import observation, verify_mixed_report

        revision = source_revision(self.g)
        calls = []
        def sources(metric_ref, **bounds):
            site = metric_ref["object_ref"]["object_id"]
            calls.append((site, metric_ref["revision"]))
            if metric_ref["revision"] != revision:
                return result("error", gaps=[gap("metric_revision_changed", "Expired")])
            observed = [{"coverage": {"complete": True}}] if site == "good" else []
            return result("ok", {"scan_complete":True, "missing_tables":[], "sources":observed})

        self.g.discover_metric_sources = sources
        service = CoverageReport(self.g)
        with TemporaryDirectory() as directory:
            self.g.cache = ResultCache(Path(directory)/"daily.sqlite")
            index = CoverageIndex(Path(directory)/"daily.coverage.sqlite")
            async def gateway(name, partial=None, **args):
                if name == "list_metric_coverage_index":
                    return index.list(revision, metric=args.pop('metric_ref', None), **args)
                self.assertEqual(name, "get_metric_coverage_report")
                data = service.query(**args)
                self.assertEqual(not data["all_windows_queried"], bool(partial))
                return data

            async def metric(site):
                return dict(object_ref={"object_id": site}, revision=revision)

            good, empty, target = [asyncio.run(metric(k)) for k in ("good", "empty", "target")]
            bounds = dict(start_time="2025-01-01T00:00:00+08:00", end_time="2025-01-01T00:05:00+08:00")
            seed = service.query([dict(metric_ref=r) for r in (good, empty)], **bounds)
            originals = {i*2: observation(item) for i,item in enumerate(seed["items"])}
            calls.clear()
            asyncio.run(verify_mixed_report(gateway, metric, bounds, good, empty, target, originals))
            self.assertEqual(calls, [("target", "expired-fixture")]*2 + [("target", revision)])
