import unittest
from data_gateway.metric_alignment import align_points

class AlignmentTests(unittest.TestCase):
    def test_missing_and_conflicts_are_not_filled(self):
        p=[{'time':'2025-01-01T00:00:00+08:00','value':2,'valid':True},
           {'time':'2025-01-01T00:01:00+08:00','value':4,'valid':True},
           {'time':'2025-01-01T00:01:00+08:00','value':9,'valid':True}]
        r=align_points(p,'2025-01-01T00:00:00+08:00','2025-01-01T00:04:00+08:00',120,60)
        self.assertEqual(r[0]['mean'],2);self.assertFalse(r[0]['complete'])
        self.assertEqual(r[0]['conflicting_points'],1);self.assertIsNone(r[1]['mean'])
    def test_width_must_not_upsample(self):
        with self.assertRaises(ValueError):align_points([], '2025-01-01T00:00:00+08:00','2025-01-01T00:01:00+08:00',30,60)


class JointCoverageTests(unittest.TestCase):
    start = '2025-01-01T00:00:00+08:00'
    end = '2025-01-01T00:06:00+08:00'

    def check_alignment(self, slow_step=120, width=120):
        from types import SimpleNamespace
        from unittest.mock import patch
        from data_gateway.metric_alignment import MetricAlignment

        def sample(minute, value):
            return dict(time=f'2025-01-01T00:{minute:02}:00+08:00',
                        value=value, valid=value is not None)

        series = {
            'fast': [sample(i, i) for i in (0, 1, 2, 4, 5, 6)],
            'slow': [sample(0, 10), sample(2, 12), sample(4, None)],
        }
        queries = [dict(metric_ref={'id': key}, source_id=key) for key in series]
        with patch('grid_database.domain.metric_alignment.ObjectMetrics') as factory:
            metrics = factory.return_value
            metrics._validate_ref.side_effect = lambda ref: SimpleNamespace(
                sample_seconds=60 if ref['id'] == 'fast' else slow_step)
            metrics.query.side_effect = lambda ref, start, end, source, *, retain_invalid_points: dict(
                status='partial', data=dict(points=series[source], unit='MW'))
            try:
                return MetricAlignment(None).query(queries, self.start, self.end, width)
            except ValueError:
                metrics.query.assert_not_called()
                raise

    def test_joint_coverage_uses_native_intervals_and_keeps_partial_values_separate(self):
        packet = self.check_alignment()
        self.assertEqual(packet['status'], 'partial')
        data = packet['data']
        self.assertEqual(data['common_coverage']['complete_bin_indices'], [0])
        self.assertEqual(data['common_coverage']['total_bins'], 3)
        self.assertFalse(data['interpolation_performed'])
        self.assertFalse(data['cross_source_filling_performed'])
        fast, slow = data['series']
        self.assertEqual([fast['sample_seconds'], slow['sample_seconds']], [60, 120])
        self.assertEqual(fast['bins'][1]['missing_points'], 1)
        self.assertEqual(fast['bins'][1]['mean'], 2)
        self.assertEqual(fast['bins'][2]['mean'], 4.5)
        self.assertEqual(slow['bins'][2]['invalid_points'], 1)
        self.assertEqual(slow['bins'][2]['missing_points'], 0)
        self.assertIsNone(slow['bins'][2]['mean'])

    def test_preflight_rejects_incompatible_second_interval_before_reading(self):
        with self.assertRaises(ValueError):
            self.check_alignment(slow_step=90)

    def test_identical_duplicates_survive_database_normalization(self):
        from unittest.mock import Mock
        from data_gateway.contracts import DatabaseSeriesMapping
        from data_gateway.database.series import read_series

        backend = Mock(max_rows=10)
        backend._catalog.return_value = [Mock(key='main.H_2025')]
        row = dict(ID='01', MEAS_TYPE='P', DATASOURCE_ID='A',
                   CREATE_TIME='2025-01-01 00:00:00', V=7)
        backend.query_records.return_value = dict(rows=[row, row], next_offset=None)
        mapping = DatabaseSeriesMapping(id='power', table_pattern='main.H_{year}',
                                        value_column='V', sample_seconds=60, bucket_seconds=60)
        end = '2025-01-01T00:01:00+08:00'
        points = read_series(backend, mapping, '01', 'P', self.start, end, 'A')
        self.assertEqual(len(points), 1)
        (bucket,) = align_points(points, self.start, end, 60, 60)
        self.assertEqual(bucket['duplicate_records'], 1)
        self.assertFalse(bucket['complete'])
        self.assertEqual(bucket['mean'], 7)
