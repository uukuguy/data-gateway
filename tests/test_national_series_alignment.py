import json
from pathlib import Path
import tempfile
import unittest

from epri_national_dispatch_bus.measurements import NationalMeasurements


def _ms(iso_str):
    from datetime import datetime
    return int(datetime.fromisoformat(iso_str).timestamp() * 1000)


class NationalSeriesAlignmentTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)

    def _seed_service(self, series_payloads, *, verify_shards=True):
        """Seed completed measurement jobs driven by deterministic point fixtures."""
        def call(req, timeout):
            if req.get('method') == 'getDataListBySQL':
                sql = req['params'].get('sql', '')
                mid = sql.split("MEAS_ID='")[-1].split("'")[0] if "MEAS_ID='" in sql else 'm'
                return {'success': True, 'body': json.dumps({'code': '200', 'data': {'count': 1, 'values': [
                    {'MEAS_ID': {'value': mid}, 'NAME_CHN': {'value': mid}, 'DESCR': {'value': ''}},
                ]}})}
            p = req['params']
            obj_id = p['ids'][0]['sgDevId']
            key = (p['measType'], (obj_id,))
            spec = series_payloads[key]
            start_ms, end_ms = p['startTime'], p['endTime']
            rows = []
            for iso_t, val, flag in spec['points']:
                ms = _ms(iso_t)
                if start_ms <= ms < end_ms:
                    rows.append({'time': ms, 'value': val, 'isNull': flag, 'collectTime': iso_t[:19].replace('T', ' ')})
            return {'success': True, 'body': {'code': 200, 'result': {json.dumps({'sgDevId': obj_id}): rows}}}

        svc = NationalMeasurements(call, self.root, 'fixture-align-fp')
        jobs = {}
        for alias, spec in series_payloads.items():
            method, obj_ids = spec['method'], spec['object_ids']
            metric_id = alias[0]
            ds = spec.get('data_source_id', 'src-1')
            start_t = spec['start_time']
            end_t = spec['end_time']
            sample_m = spec.get('sample_minutes', 15)
            prep = svc.prepare(method, obj_ids, metric_id, ds, start_t, end_t, sample_minutes=sample_m)
            svc.fetch(prep['job_id'], max_calls=10)
            if not verify_shards:
                with svc.engine._db() as db:
                    db.execute('UPDATE shards SET coverage=0 WHERE job=?', (prep['job_id'],))
            jobs[spec['name']] = prep['job_id']
        return svc, jobs

    def test_async_peaks_ratio_linear_product_diff_and_top_extremes(self):
        # Load peaks at 00:15 (200), wind peaks at 00:30 (90), ratio (wind+pv)/load peaks at 00:45 ((40+80)/100 = 120%)
        svc, jobs = self._seed_service({
            ('m-load', ('obj-a',)): {
                'name': 'load', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T01:00:00+08:00',
                'points': [
                    ('2026-06-15T00:00:00+08:00', 100, 1),
                    ('2026-06-15T00:15:00+08:00', 200, 1),
                    ('2026-06-15T00:30:00+08:00', 150, 1),
                    ('2026-06-15T00:45:00+08:00', 100, 1),
                ],
            },
            ('m-wind', ('obj-a',)): {
                'name': 'wind', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T01:00:00+08:00',
                'points': [
                    ('2026-06-15T00:00:00+08:00', 20, 1),
                    ('2026-06-15T00:15:00+08:00', 40, 1),
                    ('2026-06-15T00:30:00+08:00', 90, 1),
                    ('2026-06-15T00:45:00+08:00', 40, 1),
                ],
            },
            ('m-pv', ('obj-a',)): {
                'name': 'pv', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T01:00:00+08:00',
                'points': [
                    ('2026-06-15T00:00:00+08:00', 10, 1),
                    ('2026-06-15T00:15:00+08:00', 20, 1),
                    ('2026-06-15T00:30:00+08:00', 60, 1),
                    ('2026-06-15T00:45:00+08:00', 80, 1),
                ],
            },
        })
        out = svc.analyze_series(
            inputs=[
                {'alias': 'load', 'job_id': jobs['load']},
                {'alias': 'wind', 'job_id': jobs['wind']},
                {'alias': 'pv', 'job_id': jobs['pv']},
            ],
            expressions=[
                {'name': 're_sum', 'op': 'sum', 'terms': ['wind', 'pv']},
                {'name': 'net_load', 'op': 'diff', 'left': 'load', 'right': 'wind'},
                {'name': 'weighted', 'op': 'linear', 'terms': [{'alias': 'wind', 'weight': 2}, {'alias': 'pv', 'weight': -1}]},
                {'name': 'prod', 'op': 'product', 'terms': ['wind', 'pv']},
                {'name': 'penetration_pct', 'op': 'ratio', 'numerator': ['wind', 'pv'], 'denominator': 'load', 'scale': 100},
            ],
            include_hourly_summary=True,
            top_n_extremes=2,
        )
        by_name = {item['name']: item for item in out['results']}
        self.assertEqual(by_name['re_sum']['max'], '150')
        self.assertEqual(by_name['re_sum']['max_time'], '2026-06-15T00:30:00+08:00')
        self.assertEqual(by_name['re_sum']['max_components'], {'wind': '90', 'pv': '60'})
        self.assertEqual(by_name['penetration_pct']['max'], '120.0')
        self.assertEqual(by_name['penetration_pct']['max_time'], '2026-06-15T00:45:00+08:00')
        self.assertEqual(by_name['penetration_pct']['min'], '30.0')
        self.assertEqual(len(by_name['penetration_pct']['top_max']), 2)
        self.assertEqual(by_name['penetration_pct']['top_max'][1]['value'], '100')
        self.assertEqual(by_name['net_load']['max'], '160')
        self.assertEqual(by_name['weighted']['max'], '120')
        self.assertEqual(by_name['prod']['max'], '5400')
        self.assertEqual(len(by_name['re_sum']['hourly_summary']), 1)
        self.assertEqual(by_name['re_sum']['hourly_summary'][0]['mean'], '90')

    def test_inner_vs_outer_zero_missing_zero_denominator_and_gaps(self):
        svc, jobs = self._seed_service({
            ('m-num', ('obj-a',)): {
                'name': 'num', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T01:00:00+08:00',
                'points': [
                    ('2026-06-15T00:00:00+08:00', 50, 1),
                    ('2026-06-15T00:15:00+08:00', 40, 1),
                    ('2026-06-15T00:30:00+08:00', None, 0),  # invalid quality -> ignored
                    ('2026-06-15T00:45:00+08:00', 30, 1),
                ],
            },
            ('m-den', ('obj-a',)): {
                'name': 'den', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T01:00:00+08:00',
                'points': [
                    ('2026-06-15T00:00:00+08:00', 0, 1),   # zero denominator
                    ('2026-06-15T00:15:00+08:00', 2, 1),   # small denom when min=5
                    ('2026-06-15T00:30:00+08:00', 100, 1),
                ],
            },
        }, verify_shards=False)

        inner = svc.analyze_series(
            inputs=[{'alias': 'num', 'job_id': jobs['num']}, {'alias': 'den', 'job_id': jobs['den']}],
            expressions=[{'name': 'r', 'op': 'ratio', 'numerator': 'num', 'denominator': 'den', 'min_denominator_abs': 5}],
            alignment='inner',
        )
        r_in = inner['results'][0]
        self.assertEqual(r_in['aligned_valid_count'], 0)
        self.assertEqual(r_in['missing_aligned_count'], 2)
        self.assertEqual(r_in['zero_or_small_denominator_count'], 2)
        reasons_in = {g['reason'] for g in inner['gaps']}
        self.assertTrue({'input_coverage_unverified', 'no_aligned_valid_samples', 'partial_timestamp_alignment', 'zero_or_small_denominator_skipped'} <= reasons_in)

        outer = svc.analyze_series(
            inputs=[{'alias': 'num', 'job_id': jobs['num']}, {'alias': 'den', 'job_id': jobs['den']}],
            expressions=[
                {'name': 'total', 'op': 'sum', 'terms': ['num', 'den']},
                {'name': 'r', 'op': 'ratio', 'numerator': 'num', 'denominator': 'den', 'min_denominator_abs': 0},
            ],
            alignment='outer_zero_missing',
            start_time='2026-06-15T00:00:00+08:00',
            end_time='2026-06-15T00:45:00+08:00',
        )
        by_name = {item['name']: item for item in outer['results']}
        self.assertEqual(by_name['total']['aligned_valid_count'], 3)
        self.assertEqual(by_name['total']['zero_filled_count'], 1)
        self.assertEqual(by_name['total']['max'], '100')
        self.assertEqual(by_name['r']['aligned_valid_count'], 2)
        self.assertEqual(by_name['r']['max'], '20')
        self.assertTrue({'missing_samples_zero_filled', 'zero_or_small_denominator_skipped'} <= {g['reason'] for g in outer['gaps']})

    def test_validation_mixed_cadence_and_unfinished_job(self):
        svc, jobs = self._seed_service({
            ('m-fast', ('obj-a',)): {
                'name': 'fast', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T00:30:00+08:00',
                'sample_minutes': 5,
                'points': [('2026-06-15T00:00:00+08:00', 10, 1)],
            },
            ('m-slow', ('obj-a',)): {
                'name': 'slow', 'method': 'PwrgridConMeasure', 'object_ids': ['obj-a'],
                'start_time': '2026-06-15T00:00:00+08:00', 'end_time': '2026-06-15T00:30:00+08:00',
                'sample_minutes': 15,
                'points': [('2026-06-15T00:00:00+08:00', 5, 1)],
            },
        })
        mixed = svc.analyze_series(
            inputs=[{'alias': 'a', 'job_id': jobs['fast']}, {'alias': 'b', 'job_id': jobs['slow']}],
            expressions=[{'name': 's', 'op': 'sum', 'terms': ['a', 'b']}],
        )
        self.assertIn('mixed_sample_cadence', {g['reason'] for g in mixed['gaps']})

        unfinished = svc.prepare('PwrgridConMeasure', ['obj-a'], 'm-fast', 'src-1', '2026-06-15T00:00:00+08:00', '2026-06-15T00:30:00+08:00')['job_id']
        with self.assertRaisesRegex(ValueError, 'Complete the source task'):
            svc.analyze_series(inputs=[{'alias': 'a', 'job_id': unfinished}], expressions=[{'name': 's', 'op': 'sum', 'terms': ['a']}])
        with self.assertRaisesRegex(ValueError, 'Invalid series alias'):
            svc.analyze_series(inputs=[{'alias': '1bad', 'job_id': jobs['fast']}], expressions=[{'name': 's', 'op': 'sum', 'terms': ['1bad']}])
        with self.assertRaisesRegex(ValueError, 'sum requires 1–8 declared alias terms'):
            svc.analyze_series(inputs=[{'alias': 'a', 'job_id': jobs['fast']}], expressions=[{'name': 's', 'op': 'sum', 'terms': ['missing']}])
        with self.assertRaisesRegex(ValueError, 'Unknown expression alias'):
            svc.analyze_series(inputs=[{'alias': 'a', 'job_id': jobs['fast']}], expressions=[{'name': 'r', 'op': 'ratio', 'numerator': 'a', 'denominator': 'missing'}])

        alias_ok = svc.analyze_series(
            inputs=[{'alias': 'a', 'job_id': jobs['fast']}, {'alias': 'b', 'job_id': jobs['slow']}],
            expressions=[
                {'name': 's', 'op': 'add', 'aliases': ['a', 'b']},
                {'name': 'd', 'op': 'sub', 'terms': ['a', 'b']},
                {'name': 'q', 'op': 'div', 'numerator': 'a', 'denominator': 'b'},
            ],
        )
        by_alias_name = {item['name']: item for item in alias_ok['results']}
        self.assertEqual(by_alias_name['s']['max'], '15')
        self.assertEqual(by_alias_name['d']['max'], '5')
        self.assertEqual(by_alias_name['q']['max'], '2')
