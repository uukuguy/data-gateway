import unittest

from data_gateway.task_contract import TaskStatus, task_status


class TaskContractTests(unittest.TestCase):
    def test_interruption_and_expiry_have_distinct_recovery(self):
        interrupted=task_status('job','export','interrupted',completed=4,total=4,unit='rows')
        self.assertFalse(interrupted['execution_complete'])
        self.assertEqual(interrupted['recovery'],'explicit_retry')
        expired=task_status('job','export','unavailable',completed=4,total=4,unit='rows')
        self.assertTrue(expired['execution_complete'])
        self.assertEqual(expired['recovery'],'new_task')
        self.assertEqual(expired['delivery_availability'],'unavailable')

    def test_contract_rejects_unknown_states_and_inconsistent_progress(self):
        for kwargs in ({'state':'invented','completed':0,'total':1},
                       {'state':'running','completed':2,'total':1},
                       {'state':'running','completed':-1,'total':1}):
            with self.assertRaises(ValueError):task_status('job','export',unit='rows',**kwargs)

    def test_all_public_states_validate_and_cancel_does_not_claim_remote_stop(self):
        for state in ('queued','running','interrupted','cancelled','failed','succeeded','unavailable'):
            document=task_status('job','delivery',state,completed=0,total=1,unit='tasks')
            self.assertEqual(TaskStatus.model_validate(document).model_dump(),document)
            self.assertFalse(document['remote_cancellation_confirmed'])

    def test_registered_contract_publishes_valid_schema_and_known_tool_names(self):
        import copy
        import json
        from pathlib import Path
        from data_gateway.registration_contract import validate_contract
        root=Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/contracts'
        for name in ('national_file_delivery','national_delivery_runs'):
            document=json.loads((root/(name+'.json')).read_text())
            validate_contract(document)
            self.assertEqual(document['metadata']['task_contract']['schema'],TaskStatus.model_json_schema())
            invalid=copy.deepcopy(document)
            invalid['metadata']['task_contract']['returned_by']=['missing-tool']
            with self.assertRaisesRegex(ValueError,'unknown tools'):validate_contract(invalid)

    def test_query_pause_budget_and_failure_preserve_recovery_semantics(self):
        paused=task_status('q','measurement_query','paused',completed=1,total=2,unit='shards')
        self.assertEqual(paused['recovery'],'advance')
        self.assertFalse(paused['terminal'])
        exhausted=task_status('q','record_query','budget_exhausted',completed=1,total=None,unit='pages')
        self.assertTrue(exhausted['terminal'])
        self.assertEqual(exhausted['recovery'],'new_task')
        failed=task_status('q','measurement_query','failed',completed=1,total=2,unit='shards',recovery='explicit_retry')
        self.assertFalse(failed['terminal'])
        self.assertFalse(failed['execution_complete'])
