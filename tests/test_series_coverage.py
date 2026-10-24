import unittest
from datetime import datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo
from data_gateway.database.coverage import summarize_coverage


class CoverageTests(unittest.TestCase):
    def test_duplicates_cannot_fill_missing_points_and_conflicts_are_invalid(self):
        start = datetime(2025,1,1,tzinfo=ZoneInfo('Asia/Shanghai'))
        samples = {start:[Decimal('0'),Decimal('0.00')], start+timedelta(minutes=1):[None,Decimal('1')]}
        data = summarize_coverage(samples,start,start+timedelta(minutes=3),60,start.tzinfo)
        self.assertEqual(data['valid_points'],1)
        self.assertEqual(data['conflicting_points'],1)
        self.assertEqual(data['duplicate_records'],2)
        self.assertEqual(data['missing_points'],1)
        self.assertFalse(data['complete'])
