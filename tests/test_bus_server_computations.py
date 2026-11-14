import unittest
from copy import deepcopy
from epri_service_bus.derived import run as derive
from epri_service_bus.aggregation import run as aggregate
from epri_service_bus.periods import run as compare


def data(values, metric='P', unit='MW', obj='a', start='2026-01-01T00:00:00+00:00'):
    from datetime import datetime, timedelta
    t = datetime.fromisoformat(start)
    return {'rows':[{'object_id':obj,'time':(t+timedelta(minutes=i)).isoformat(), 'value':v,'valid':v is not None} for i,v in enumerate(values)],
            'metadata':{'source_fingerprint':'source','measurement_id':metric,'unit':unit,'step_seconds':60,
                        'start_time':start,'end_time':(t+timedelta(minutes=len(values))).isoformat(),
                        'complete':True,'series_kind':'series','requested_objects':[obj],'gaps':[]}}

class DerivedTests(unittest.TestCase):
    def opts(self, operation='difference'):
        return {'operation':operation,'object_map':[{'object_id':'a','inputs':['a','a']}],'mapping_evidence':'same native object'}
    def test_cross_metric_and_zero_denominator(self):
        inputs=[data([0,8,None]),data([2,0,3],metric='capacity')]
        result=derive(inputs,self.opts('ratio'))
        self.assertEqual(result['metadata']['unit'],'1')
        self.assertIn('ratio',result['metadata']['unit_evidence'])
        self.assertEqual(len(result['metadata']['input_unit_evidence']),2)
        self.assertEqual(result['rows'][0]['value'],0)
        self.assertFalse(result['rows'][1]['valid'])
        self.assertFalse(result['rows'][2]['valid'])
        self.assertIn('zero_denominator',{g['reason'] for g in result['metadata']['gaps']})
    def test_difference_and_sum(self):
        for op,expected in [('difference',[-2,3]),('sum',[2,7])]:
            out=derive([data([0,5]),data([2,2],metric='q')],self.opts(op))
            self.assertEqual([r['value'] for r in out['rows']],expected)
    def test_unknown_units_source_time_and_options_rejected(self):
        for field,value in [('unit',None),('source_fingerprint','other'),('step_seconds',30)]:
            b=data([1]);b['metadata'][field]=value
            with self.subTest(field=field), self.assertRaises(ValueError):derive([data([2]),b],self.opts())
        with self.assertRaises(ValueError):derive([data([2]),data([1])],{**self.opts(),'expression':'eval(x)'})
    def test_unmatched_mapping_and_conflicts(self):
        opts=self.opts();opts['object_map'][0]['inputs'][1]='unknown'
        with self.assertRaises(ValueError):derive([data([2]),data([1])],opts)
        a=data([2]);a['rows'].append({**a['rows'][0],'value':3})
        out=derive([a,data([1])],self.opts());self.assertFalse(out['rows'][0]['valid'])
    def test_missing_timestamp_is_preserved(self):
        b=data([1,2]);b['rows']=b['rows'][:1]
        out=derive([data([3,4]),b],self.opts())
        self.assertEqual(len(out['rows']),2);self.assertFalse(out['rows'][1]['valid'])

class AggregateTests(unittest.TestCase):
    def opts(self):return {'group_map':{'a':'region','b':'region'},'mapping_evidence':'explicit membership','bucket_seconds':120}
    def test_group_weighted_mean_and_zero(self):
        out=aggregate([data([0,6]),data([3,None],obj='b')],self.opts())
        row=out['rows'][0]
        self.assertEqual((row['count'],row['sum'],row['mean']),(3,9,3))
        self.assertEqual(row['invalid_count'],1)
    def test_explicit_local_midnight_bucket_origin(self):
        out=aggregate([data([1,2],start='2020-06-30T23:59:00+08:00')],{**self.opts(),'bucket_seconds':86400,'bucket_origin':'2020-06-01T00:00:00+08:00'})
        self.assertEqual([row['count'] for row in out['rows']],[1,1])
        self.assertEqual([row['time'] for row in out['rows']],['2020-06-29T16:00:00+00:00','2020-06-30T16:00:00+00:00'])
        with self.assertRaises(ValueError):aggregate([data([1])],{**self.opts(),'bucket_origin':'2020-06-01T00:00:00'})
    def test_duplicate_input_rejected(self):
        with self.assertRaises(ValueError):aggregate([data([1]),data([1])],self.opts())
    def test_incompatible_metric_or_unit_and_missing_group_rejected(self):
        for b in [data([1],metric='Q',obj='b'),data([1],unit=None,obj='b')]:
            with self.assertRaises(ValueError):aggregate([data([1]),b],self.opts())
        with self.assertRaises(ValueError):aggregate([data([1],obj='c')],self.opts())
    def test_output_budget(self):
        with self.assertRaises(ValueError):aggregate([data([1,2,3])],{**self.opts(),'bucket_seconds':60,'max_groups':2})

class PeriodTests(unittest.TestCase):
    def opts(self):return {'baseline_offset_seconds':86400,'timezone':'Asia/Shanghai'}
    def test_explicit_previous_day_mapping(self):
        target=data([4,0,2],start='2026-01-02T00:00:00+00:00');base=data([2,0,None])
        out=compare([target,base],self.opts());rows=out['rows']
        self.assertEqual(rows[0]['delta'],2);self.assertEqual(rows[0]['percent_delta'],100)
        self.assertIsNone(rows[1]['percent_delta']);self.assertFalse(rows[2]['valid'])
        self.assertNotEqual(rows[0]['time'],rows[0]['baseline_time'])
    def test_wrong_offset_and_timezone_rejected(self):
        for opts in [{**self.opts(),'baseline_offset_seconds':0},{**self.opts(),'timezone':'invalid'}]:
            with self.assertRaises(ValueError):compare([data([1],start='2026-01-02T00:00:00+00:00'),data([1])],opts)
    def test_missing_point_not_interpolated(self):
        target=data([2,3],start='2026-01-02T00:00:00+00:00');base=data([1,2]);base['rows']=base['rows'][:1]
        out=compare([target,base],self.opts());self.assertFalse(out['rows'][1]['valid'])

if __name__=='__main__':unittest.main()
