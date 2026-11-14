import unittest
from epri_service_bus.exploration import plan, coverage


def query(ref='a', estimate=4):
    return {'query_ref':ref,'plan_id':ref,'request':{'ids':[{'sgDevId':'x'}]},'total_chunks':2,'estimated_source_samples':estimate,'metadata':{'source_fingerprint':'f'}}


def dataset(ref='a', offset=None, pages=1, complete=True):
    return {'rows':[{'object_id':'x','time':'2026-01-01T00:00:00Z','valid':True,'value':0}], 'metadata':{'query_ref':ref,'source_fingerprint':'f','next_offset':offset,'pages':[{'offset':i} for i in range(pages)],'complete':complete,'failed_chunks':[]}}


class ExplorationTests(unittest.TestCase):
    def test_budget_and_unknown(self):
        result=plan([query(estimate=None)], {'max_queries':2,'max_requests':2,'max_estimated_samples':10})
        self.assertIsNone(result['estimated_samples'])
        with self.assertRaises(ValueError): plan([query()], {'max_queries':2,'max_requests':1,'max_estimated_samples':10})
        with self.assertRaises(ValueError): plan([query(),query()], {'max_queries':2,'max_requests':4,'max_estimated_samples':10})
    def test_latest_is_not_summed(self):
        p=plan([query()], {'max_queries':1,'max_requests':2,'max_estimated_samples':10})
        with self.assertRaises(ValueError): coverage(p,[dataset(offset=1),dataset(pages=2)])
        c=coverage(p,[dataset(pages=2)])
        self.assertEqual(c['queries'][0]['observed'],1)
        self.assertEqual(c['queries'][0]['valid'],1)
        self.assertIsNone(c['queries'][0]['expected'])
        self.assertEqual(c['queries'][0]['status'],'completed')
    def test_missing_and_foreign(self):
        p=plan([query()], {'max_queries':1,'max_requests':2,'max_estimated_samples':10,'unrequested':['later']})
        self.assertEqual(coverage(p,[])['queries'][0]['status'],'unrequested')
        self.assertEqual(coverage(p,[])['unrequested'],['later'])
        d=dataset();d['metadata']['source_fingerprint']='other'
        with self.assertRaises(ValueError): coverage(p,[d])
    def test_failed(self):
        p=plan([query()], {'max_queries':1,'max_requests':2,'max_estimated_samples':10})
        d=dataset(complete=False);d['metadata']['failed_chunks']=[0]
        self.assertEqual(coverage(p,[d])['queries'][0]['status'],'failed')

    def test_distinct_grid_coverage(self):
        q=query(); q['request'].update(interval=1,timeSpace=1,startTime='2026-01-01T00:00:00Z',endTime='2026-01-01T00:01:00Z')
        p=plan([q], {})
        d=dataset(); d['rows'] *= 2
        row=coverage(p,[d])['queries'][0]
        self.assertEqual((row['observed'],row['valid'],row['on_grid_valid'],row['coverage']),(2,1,1,1))
        d['rows'].append(dict(d['rows'][0],value=2))
        self.assertEqual(coverage(p,[d])['queries'][0]['coverage'],0)
