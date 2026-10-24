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
