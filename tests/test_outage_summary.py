import unittest
from data_gateway.outage_summary import summarize_outages


def event(start,end,event_id=None,source='A',device='d'):
    return {'occurred_at':start,'ended_at':end,'source_event_id':event_id,'source_id':source,'device_id':device,'feeder_id':'f'}

class OutageSummaryTests(unittest.TestCase):
    def test_union_clips_and_keeps_sources_separate(self):
        rows=[event('2026-01-01 08:00:00','2026-01-01 09:30:00','a'),
              event('2026-01-01 09:15:00','2026-01-01 10:30:00','b'),
              event('2026-01-01 08:00:00','2026-01-01 09:30:00','a'),
              event('2026-01-01 09:00:00','2026-01-01 09:15:00','c',source='B')]
        result=summarize_outages(rows,'2026-01-01T09:00:00+08:00','2026-01-01T10:00:00+08:00')
        self.assertEqual([g['observed_closed_union_seconds'] for g in result['groups']],[3600,900])
        self.assertFalse(result['actual_total_outage_verified'])

    def test_unknown_end_and_conflicting_event_versions_do_not_inflate_duration(self):
        rows=[event('2026-01-01 08:00:00',None,'open'),
              event('2026-01-01 08:00:00','2026-01-01 09:30:00','conflict'),
              event('2026-01-01 08:00:00','2026-01-01 10:30:00','conflict')]
        result=summarize_outages(rows,'2026-01-01T09:00:00+08:00','2026-01-01T10:00:00+08:00')
        group=result['groups'][0]
        self.assertEqual(group['observed_closed_union_seconds'],0)
        self.assertEqual(group['unknown_end_records'],1)
        self.assertEqual(group['conflicting_event_ids'],['conflict'])

    def test_invalid_and_unattributed_records_are_reported(self):
        rows=[event('bad','bad'),event('2026-01-01 09:00:00','2026-01-01 10:00:00',source=None)]
        r=summarize_outages(rows,'2026-01-01T09:00:00+08:00','2026-01-01T10:00:00+08:00')
        self.assertEqual(r['unattributed_records'],1)
        self.assertEqual(r['groups'][0]['invalid_interval_records'],1)

    def test_equivalent_timestamp_encodings_are_not_conflicting_versions(self):
        rows=[event('2026-01-01 09:00:00','2026-01-01 10:00:00','e'),
              event('2026-01-01T01:00:00Z','2026-01-01T02:00:00Z','e')]
        group=summarize_outages(rows,'2026-01-01T09:00:00+08:00','2026-01-01T10:00:00+08:00')['groups'][0]
        self.assertEqual(group['conflicting_event_ids'],[])
        self.assertEqual(group['observed_closed_union_seconds'],3600)
