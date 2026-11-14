import json
from pathlib import Path
import tempfile
import threading
import unittest

from data_gateway.instance_context import InstanceContext
from data_gateway.toolset_management import ToolsetManagement
from epri_national_dispatch_bus.operations import NationalBus


class BackgroundPolicyTests(unittest.TestCase):
    def test_provider_disable_blocks_next_background_request_and_reenable_does_not_replay(self):
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder);entered=threading.Event();release=threading.Event();calls=[]
            def source(request,timeout):
                if request['method']=='getDataListBySQL':
                    return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[
                        {'MEAS_ID':{'value':'metric'},'NAME_CHN':{'value':'Fixture'},'DESCR':{'value':''}}]}})}
                calls.append(request)
                if len(calls)==1:
                    entered.set()
                    if not release.wait(5):raise TimeoutError()
                return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'fixture'}):[
                    {'time':request['params']['startTime'],'value':1,'isNull':1}]}}}
            contract=Path(__file__).resolve().parents[1]/'providers/epri-national-dispatch-bus/contracts/national_measurement_data.json'
            connection={'url':'http://synthetic.invalid','token_file':'unused','state_path':str(root/'source'),'source_fingerprint':'synthetic'}
            config=root/'gateway.json'
            config.write_text(json.dumps({'toolset_sources':[str(contract)],'tool_connections':{'epri-national-dispatch-bus':connection}}))
            gateway=InstanceContext.from_file(config)
            bus=gateway.resource('epri-national-dispatch-bus',lambda:NationalBus(connection,call=source))
            management=ToolsetManagement(gateway,root/'state')
            query=bus.measurements().prepare('PwrgridConMeasure',['fixture'],'metric','source',
                '2020-12-31T23:59:00+08:00','2021-01-01T00:01:00+08:00')['job_id']
            runs=bus.deliveries();run=runs.prepare([query])['job_ref']
            runs.advance(run,background=True)
            worker=runs.workers[run]
            try:
                self.assertTrue(entered.wait(2))
                management.set_activation(enabled=False,provider_id='epri-national-dispatch-bus')
            finally:
                release.set();worker.join(timeout=5)
            self.assertFalse(worker.is_alive())
            self.assertEqual(len(calls),1)
            self.assertEqual(runs.status(run)['state'],'interrupted')
            management.set_activation(enabled=True,provider_id='epri-national-dispatch-bus')
            self.assertEqual(len(calls),1)
            self.assertEqual(runs.advance(run)['state'],'interrupted')
