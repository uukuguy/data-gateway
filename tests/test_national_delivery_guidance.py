import unittest
from epri_national_dispatch_bus.guidance import actions


class DeliveryGuidanceTests(unittest.TestCase):
    def test_completed_query_can_export_even_when_empty_with_gaps(self):
        result=actions('get_national_measurement_query',{'job_id':'source'},
                       {'job_id':'source','state':'succeeded','point_count':0,'gaps':[{'reason':'unknown'}]})
        option=next(x for x in result if x['tool']=='prepare_national_export')
        self.assertEqual(option['arguments'],{'source_job_id':'source'})
        self.assertIn('applicable_when',option)

    def test_running_worker_is_polled_and_not_restarted(self):
        result=actions('advance_national_delivery',{'job_id':'run'},
                       {'job_ref':'run','state':'queued','background_running':True})
        self.assertEqual([x['tool'] for x in result],['get_national_delivery'])

    def test_interrupted_job_does_not_auto_retry(self):
        result=actions('get_national_delivery',{'job_id':'run'},
                       {'job_ref':'run','state':'interrupted'})
        self.assertFalse(any(x['tool']=='advance_national_delivery' for x in result))

    def test_file_download_and_list_paging_have_exact_offsets(self):
        result=actions('get_national_export',{'job_id':'export','artifact_limit':1},
                       {'job_ref':'export','state':'succeeded','next_artifact_offset':1,
                        'report':{'artifact_id':'report'},'artifacts':[{'artifact_id':'csv'}]})
        self.assertIn({'job_id':'export','artifact_offset':1,'artifact_limit':1},[x['arguments'] for x in result])
        next_read=actions('read_national_artifact',{'artifact_id':'csv','limit':17},{'next_offset':17})
        self.assertEqual(next_read[0]['arguments'],{'artifact_id':'csv','offset':17,'limit':17})

    def test_unpublished_tools_are_not_recommended(self):
        result=actions('get_national_measurement_query',{},
                       {'job_id':'source','state':'succeeded','point_count':1},
                       available_tools={'read_national_measurements'})
        self.assertEqual([x['tool'] for x in result],['read_national_measurements'])

    def test_paused_measurement_can_continue_without_changing_query(self):
        result=actions('get_national_measurement_query',{}, {'job_id':'source','state':'paused','point_count':0})
        self.assertEqual(result[0]['tool'],'fetch_national_measurements')
        self.assertEqual(result[0]['arguments'],{'job_id':'source','background':True})

    def test_record_export_navigation_keeps_explicit_source_kind(self):
        result=actions('get_national_query',{}, {'job_id':'records','state':'succeeded','stored_rows':0})
        export=next(item for item in result if item['tool']=='prepare_national_export')
        self.assertEqual(export['arguments'],{'source_job_id':'records','source_kind':'records'})
