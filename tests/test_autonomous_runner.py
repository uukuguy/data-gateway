import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))


class AutonomousRunnerTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_mcp_loop_uses_model_decisions_and_ref_calculation_to_finish(self):
        from data_gateway.agent_runner import run_task
        from data_gateway.task_requirements import resolve_requirements
        class ModelStub:
            kind = 'test_stub'
            model = 'scripted-test-only'
            calls = 0
            async def complete(self, messages, tools):
                self.calls += 1
                if self.calls == 1:
                    name, args = 'find_operation_data', {'query': '负荷'}
                elif self.calls == 2:
                    name, args = 'get_operation_statistics', {'queries': [{'data_ref': 'demo.load', 'start_time': '2024-07-01T00:00:00+08:00', 'end_time': '2024-07-03T00:00:00+08:00', 'statistics': ['max', 'min', 'count']}]}
                elif self.calls == 3:
                    name, args = 'calculate', {'operation': 'difference', 'inputs': [{'evidence_id': 'e0002', 'pointer': '/data/0/result/data/max/value'}, {'evidence_id': 'e0002', 'pointer': '/data/0/result/data/min/value'}]}
                else:
                    name, args = 'submit_report', {'title': '合成测试回答', 'summary': '已取得合成负荷范围 {{range}}。',
                      'sections': [{'heading': '结论', 'body': '最大最小差为 {{range}}。'}, {'heading': '依据与局限', 'body': '仅合成场景，不是全国实际数据。'}],
                      'metrics': [{'id': 'range', 'label': '范围', 'ref': {'evidence_id': 'e0003', 'pointer': '/value'}, 'unit': 'MW', 'decimals': 0}], 'charts': [], 'citations': ['e0002', 'e0003']}
                return {'role': 'assistant', 'content': None, 'tool_calls': [{'id': f'call_{self.calls}', 'type': 'function', 'function': {'name': name, 'arguments': json.dumps(args)}}]}, {'total_tokens': 1}
        with tempfile.TemporaryDirectory() as directory:
            result = await run_task('分析合成负荷范围', resolve_requirements({'data': {'allow_synthetic': True}, 'presentation': {'charts': False}}, {}, []),
              ROOT / 'examples/synthetic/gateway.json', Path(directory), model=ModelStub())
            self.assertEqual(result['status'], 'complete')
            self.assertEqual(result['model_kind'], 'test_stub')
            report = (Path(directory) / 'report.html').read_text()
            self.assertIn('19 MW', report)
            self.assertTrue((Path(directory) / 'effective-requirements.json').exists())
            self.assertTrue((Path(directory) / 'mcp-trace.jsonl').exists())

    async def test_missing_credentials_and_step_limit_do_not_pretend_completed(self):
        from data_gateway.agent_runner import run_task
        from data_gateway.task_requirements import resolve_requirements
        class NeverFinishes:
            kind = 'test_stub'
            model = 'never-finish'
            async def complete(self, messages, tools):
                return {'role': 'assistant', 'content': '稍后回答'}, {}
        with tempfile.TemporaryDirectory() as directory:
            result = await run_task('测试', resolve_requirements(), ROOT / 'examples/synthetic/gateway.json', Path(directory), model=NeverFinishes(), max_turns=2)
            self.assertEqual(result['status'], 'incomplete')
            self.assertFalse((Path(directory) / 'report.html').exists())

    async def test_missing_model_credentials_records_failure(self):
        from unittest.mock import patch
        from data_gateway.agent_runner import run_task
        from data_gateway.task_requirements import resolve_requirements
        with tempfile.TemporaryDirectory() as directory, patch.dict('os.environ', {'GRID_AGENT_LLM_KEY_ENV':'TEST_ABSENT_GATEWAY_KEY'}):
            result = await run_task('test', resolve_requirements(), ROOT/'examples/synthetic/gateway.json', directory)
            self.assertEqual(result['status'], 'failed')
            self.assertFalse((Path(directory)/'report.html').exists())
            self.assertTrue((Path(directory)/'run.json').exists())

    async def test_progress_is_visible_while_waiting_and_persisted_at_completion(self):
        from data_gateway.agent_runner import run_task
        from data_gateway.task_requirements import resolve_requirements
        class WaitingModel:
            kind = 'test_stub'
            model = 'progress-test'
            async def complete(self, messages, tools):
                state=json.loads((Path(directory)/'run.json').read_text())
                self_state.append(state)
                return {'role':'assistant','content':'continue'}, {}
        self_state=[]
        with tempfile.TemporaryDirectory() as directory:
            result=await run_task('test',resolve_requirements(),ROOT/'examples/synthetic/gateway.json',directory,model=WaitingModel(),max_turns=1)
            self.assertEqual(self_state[0]['progress']['phase'],'planning')
            self.assertEqual(self_state[0]['progress']['activity'],'waiting_model')
            self.assertEqual(result['progress']['phase'],'incomplete')
            self.assertTrue(result['progress']['events'])
            self.assertIn('updated_at',result['progress'])

    async def test_cancelled_run_records_interrupted_progress(self):
        from data_gateway.agent_runner import run_task
        from data_gateway.task_requirements import resolve_requirements
        ready=asyncio.Event()
        class BlockingModel:
            kind='test_stub'
            model='cancel-test'
            async def complete(self,messages,tools):
                ready.set()
                await asyncio.Future()
        with tempfile.TemporaryDirectory() as directory:
            task=asyncio.create_task(run_task('test',resolve_requirements(),ROOT/'examples/synthetic/gateway.json',directory,model=BlockingModel()))
            await asyncio.wait_for(ready.wait(),10)
            task.cancel()
            with self.assertRaises(asyncio.CancelledError):
                await task
            state=json.loads((Path(directory)/'run.json').read_text())
            self.assertEqual(state['status'],'interrupted')
            self.assertEqual(state['progress']['activity'],'finished')
