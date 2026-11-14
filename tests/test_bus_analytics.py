import unittest
from epri_service_bus.analytics import run


def dataset(values, obj='a', **metadata):
    meta = {'source_fingerprint':'s', 'measurement_id':'m', 'unit':'kW', 'unit_evidence':'confirmed', 'step_seconds':1, 'start_time':'2026-01-01T00:00:00+00:00', 'end_time':'2026-01-01T00:00:03+00:00', 'complete':True, 'requested_objects':[obj]}
    meta.update(metadata)
    return {'rows':[{'object_id':obj,'time':f'2026-01-01T00:00:0{i}+00:00','value':v,'valid':v is not None} for i,v in enumerate(values)], 'metadata':meta}

class AnalyticsTest(unittest.TestCase):
    def test_summary_zero_missing(self):
        r=run('summarize',[dataset([0,None,4])],{})['rows'][0]
        self.assertEqual((r['count'],r['mean'],r['min'],r['max']), (2,2,0,4))
    def test_conflict_visible(self):
        d=dataset([0,1,4]); d['rows'].append({**d['rows'][0], 'value':7})
        r=run('summarize',[d],{}); self.assertEqual(r['rows'][0]['count'],2); self.assertEqual(r['metadata']['conflict_count'],1)
    def test_timezone_duplicate(self):
        d=dataset([1]); d['rows'].append({**d['rows'][0], 'time':'2025-12-31T19:00:00-05:00'})
        self.assertEqual(run('summarize',[d],{})['rows'][0]['count'],1)
    def test_compare_metric(self):
        with self.assertRaises(ValueError): run('compare',[dataset([1]),dataset([2],measurement_id='x')],{})
    def test_compare_unmatched(self):
        r=run('compare',[dataset([1]),dataset([2],obj='b')],{})
        self.assertEqual(len(r['rows']),2); self.assertEqual(len(r['metadata']['gaps']),2)
    def test_compare_zero_denominator(self):
        r=run('compare',[dataset([1]),dataset([0])],{})['rows'][0]
        self.assertEqual(r['delta'],1); self.assertIsNone(r['percent_delta'])
    def test_align_composable(self):
        r=run('align',[dataset([1]),dataset([1])],{})
        self.assertEqual(len(r['rows']),3); self.assertFalse(r['rows'][1]['valid']); self.assertEqual(run('summarize',[r],{})['rows'][0]['mean'],1)
    def test_align_conflict(self):
        r=run('align',[dataset([1]),dataset([2])],{})
        self.assertFalse(r['rows'][0]['valid']); self.assertEqual(r['metadata']['gaps'][0]['type'],'alignment_conflict')
    def test_quality_half_open_and_empty(self):
        d=dataset([0,None,4],requested_objects=['a','b']); r=run('quality',[d],{})['rows']
        self.assertEqual((r[0]['expected'],r[0]['coverage'],r[1]['coverage']),(3,2/3,0))
    def test_quality_feature(self):
        r=run('quality',[{'rows':[{'raw':{}}],'metadata':{'series_kind':'source_features'}}],{})
        self.assertIsNone(r['rows'][0]['coverage'])
    def test_event_missing_grid(self):
        d=dataset([1,None,2]); d['rows'].pop()
        r=run('detect_events',[d],{'type':'missing','min_points':2})
        self.assertEqual(r['rows'][0]['count'],2)
    def test_event_gaps_break_run(self):
        d=dataset([5,5,5]); d['rows'].pop(1)
        self.assertEqual(run('detect_events',[d],{'type':'threshold','threshold':4,'min_points':2})['rows'],[])
    def test_select(self):
        r=run('select',[{'rows':[{'object_id':'a','mean':1},{'object_id':'b','mean':3}], 'metadata':{}}],{'filters':[{'field':'mean','op':'gt','value':1}]})
        self.assertEqual(r['rows'][0]['object_id'],'b')
    def test_extract_deduplicates(self):
        d=dataset([1,2,3]); event={'rows':[{'object_id':'a','time':d['rows'][1]['time']}]*2}
        r=run('extract_windows',[d,event],{'before_seconds':1,'after_seconds':1})
        self.assertEqual(len(r['rows']),3); self.assertFalse(r['metadata']['complete'])
    def test_extract_selection(self):
        r=run('extract_windows',[dataset([1,2]),{'rows':[{'object_id':'a','mean':1}]}],{})
        self.assertEqual(len(r['rows']),2); self.assertIsNone(r['metadata']['start_time'])
    def test_similarity_self_excluded(self):
        q=dataset([1,2]); c=dataset([1,2,1]); r=run('find_similar',[q,c],{'window_points':2})
        self.assertEqual(r['rows'],[])
    def test_similarity_other(self):
        q=dataset([1,2]); c=dataset([1,2],obj='b'); r=run('find_similar',[q,c],{'window_points':2})
        self.assertEqual(r['rows'][0]['distance'],0)
    def test_decompose(self):
        target=dataset([10,10],end_time='2026-01-01T00:00:02+00:00'); base=dataset([5,5],end_time='2026-01-01T00:00:02+00:00')
        for d, vals in ((target,[4,4]),(base,[2,2])):
            d['rows'] += [{**r,'object_id':'b','value':v} for r,v in zip(d['rows'],vals)]
        r=run('decompose',[target,base],{'parent':'a','children':['b'],'additive':True,'disjoint':True,'relationship_evidence':'meter layout'})
        self.assertEqual(r['rows'][0]['residual'],3)
    def test_unknown_option(self):
        with self.assertRaises(ValueError): run('summarize',[dataset([1])],{'foo':1})
    def test_summary_sampling_completeness(self):
        r=run('summarize',[dataset([1,None,2])],{})
        self.assertFalse(r['rows'][0]['complete']); self.assertEqual(r['metadata']['gaps'][0]['type'],'sampling_gap')
        self.assertTrue(run('summarize',[dataset([1,2,3])],{})['rows'][0]['complete'])
        self.assertIsNone(run('summarize',[dataset([1],step_seconds=None)],{})['rows'][0]['complete'])
    def test_comparison_inherits_partial_baseline(self):
        r=run('compare',[dataset([1]),dataset([1],complete=False)],{})
        self.assertFalse(r['metadata']['complete']); self.assertFalse(r['metadata']['input_windows'][1]['complete'])
    def test_quality_duplicate_invalid_offgrid(self):
        d=dataset([1,None,3]); d['rows'].append(dict(d['rows'][0])); d['rows'].append({**d['rows'][0], 'time':'2026-01-01T00:00:04+00:00'})
        r=run('quality',[d],{})['rows'][0]
        self.assertEqual((r['duplicate_count'],r['invalid_count'],r['offgrid_count']),(1,1,1))
    def test_change_min_points_counts_differences(self):
        r=run('detect_events',[dataset([1,3,5])],{'type':'change','threshold':2,'min_points':2})
        self.assertEqual(r['rows'][0]['count'],2)
    def test_extract_invalid_offsets(self):
        for value in (float('nan'), True, -1):
            with self.assertRaises(ValueError): run('extract_windows',[dataset([1]),{'rows':[]}],{'before_seconds':value})
    def test_extract_reports_unmatched(self):
        r=run('extract_windows',[dataset([1]),{'rows':[{'object_id':'b'}]}],{})
        self.assertEqual(r['metadata']['gaps'][0]['type'],'unmatched_selection')
    def test_align_rejects_adjacent_windows(self):
        with self.assertRaises(ValueError): run('align',[dataset([1]),dataset([1],start_time='2026-01-01T00:00:03+00:00',end_time='2026-01-01T00:00:06+00:00')],{})
    def test_align_unions_requested_objects(self):
        r=run('align',[dataset([1]),dataset([1],obj='b')],{})
        self.assertEqual(r['metadata']['requested_objects'],['a','b'])
    def test_quality_offgrid_gap(self):
        d=dataset([1,2,3]); d['rows'].append({**d['rows'][0],'time':'2026-01-01T00:00:04+00:00'})
        r=run('quality',[d],{}); self.assertEqual(r['rows'][0]['coverage'],1); self.assertEqual(r['metadata']['gaps'][0]['type'],'offgrid_samples')
    def test_extract_many_disjoint_events(self):
        d=dataset([1]); events={'rows':[{'object_id':str(i)} for i in range(20000)]}
        self.assertEqual(run('extract_windows',[d,events],{})['rows'],[])
    def test_extract_rejects_excess_matching_work(self):
        from datetime import datetime, timedelta, timezone
        d=dataset([]); t=datetime(2026,1,1,tzinfo=timezone.utc)
        d['rows']=[{'object_id':'a','time':(t+timedelta(seconds=i)).isoformat(),'value':1,'valid':True} for i in range(1500)]
        events={'rows':[{'object_id':'a'} for _ in range(1500)]}
        with self.assertRaises(ValueError): run('extract_windows',[d,events],{})
    def test_overview_zero_missing_peak_partial_bucket(self):
        d=dataset([0,None,9]); r=run('overview',[d],{'bucket_seconds':2})['rows']
        self.assertEqual([(v['count'],v['sum'],v['expected']) for v in r],[(1,0,2),(1,9,1)])
        self.assertEqual(r[1]['peak_time'],d['rows'][2]['time'])
    def test_profile_shapes_and_rare(self):
        d=dataset([1,2,2,4,7,7]); opt={'window_points':2,'stride':2,'mode':'shape','max_candidates':10,'max_work':1000,'radius':0,'max_representatives':10}
        r=run('profile_patterns',[d],opt); self.assertEqual(r['rows'][0]['support_count'],2); self.assertTrue(r['rows'][1]['rare'])
        opt['mode']='absolute'; r=run('profile_patterns',[d],opt); self.assertEqual(r['rows'][0]['support_count'],1)
    def test_profile_budget_and_missing(self):
        d=dataset([1,None,2,3,4]); opt={'window_points':2,'stride':1,'mode':'absolute','max_candidates':2,'max_work':100,'radius':0,'max_representatives':2}
        r=run('profile_patterns',[d],opt); self.assertTrue(r['metadata']['truncated']); self.assertEqual(r['metadata']['evaluated_candidates'],2); self.assertEqual(r['rows'],[])
    def test_overview_offgrid_visible(self):
        d=dataset([1,2,3]); d['rows'].append({**d['rows'][0],'time':'2026-01-01T00:00:00.500000+00:00'})
        r=run('overview',[d],{'bucket_seconds':2}); self.assertEqual(r['rows'][0]['on_grid_valid'],2); self.assertEqual(r['rows'][0]['offgrid_count'],1); self.assertEqual(r['metadata']['gaps'][0]['type'],'offgrid_samples')
    def test_profile_budget_does_not_claim_rare(self):
        d=dataset([1,2,3,4]); opt={'window_points':2,'stride':2,'mode':'absolute','max_candidates':10,'max_work':4,'radius':0,'max_representatives':2}
        r=run('profile_patterns',[d],opt); self.assertIsNone(r['rows'][0]['rare']); self.assertEqual(r['rows'][0]['support_status'],'lower_bound')
    def test_profile_neighbors_do_not_overlap_each_other(self):
        d=dataset([1,1,1,1,1,1]); opt={'window_points':2,'stride':1,'mode':'absolute','max_candidates':10,'max_work':1000,'radius':0,'max_representatives':10}
        r=run('profile_patterns',[d],opt); first=r['rows'][0]
        self.assertEqual(first['support_count'],3)
        self.assertEqual([x['start_time'] for x in first['neighbors']], [d['rows'][2]['time'],d['rows'][4]['time']])
    def test_row_limit(self):
        d=dataset([1]); d['rows'] *= 50001
        with self.assertRaises(ValueError): run('summarize',[d],{})

if __name__ == '__main__': unittest.main()
