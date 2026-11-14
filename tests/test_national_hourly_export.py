import unittest
from epri_national_dispatch_bus.hourly_export_source import HourlyExportSource

class Source:
    def status(self, job):
        return {'state':'succeeded','point_count':100,'query':{'object_ids':['a','b'],'sample_minutes':1},
                'start_time':'2023-01-01T00:15:00+08:00','end_time_exclusive':'2023-01-01T02:00:00+08:00','gaps':[]}
    def read_hour(self, job, obj, hour):
        return {'series':obj,'hour_start':hour,'mean':None,'sample_coverage_complete':False}

class HourlyExportTests(unittest.TestCase):
    def test_pages_cover_all_objects_hours_including_empty_buckets(self):
        adapter=HourlyExportSource(Source())
        self.assertEqual(adapter.status('job')['point_count'],4)
        first=adapter.read('job',limit=3)
        second=adapter.read('job',cursor=first['next_cursor'],limit=3)
        self.assertEqual(len(first['points'])+len(second['points']),4)
        self.assertEqual([r['series'] for r in first['points']+second['points']],['a','a','b','b'])
        self.assertIsNone(second['next_cursor'])
        self.assertTrue(all(r['mean'] is None for r in first['points']))
        with self.assertRaises(ValueError):adapter.read('other',cursor=first['next_cursor'])

class PersistentHourlyExportTests(unittest.TestCase):
    def test_actual_minute_data_resumes_after_service_reconstruction(self):
        self.run_delivery('2023-01-02T01:00:00+08:00',1,25,'29.5')

    def test_full_year_half_hour_samples_produce_8760_hourly_means(self):
        self.run_delivery('2024-01-01T00:00:00+08:00',30,8760,'15')

    def run_delivery(self,end_time,cadence,expected_hours,expected_mean):
        import base64,csv,io,json,tempfile
        from pathlib import Path
        from epri_national_dispatch_bus.measurements import NationalMeasurements
        from epri_national_dispatch_bus.exports import MeasurementExports
        calls=[]
        def source(request, timeout):
            calls.append(request)
            if request['method']=='getDataListBySQL':
                return {'success':True,'body':json.dumps({'code':'200','data':{'count':1,'values':[
                    {'MEAS_ID':{'value':'m'},'NAME_CHN':{'value':'Fixture'},'DESCR':{'value':''}}]}})}
            p=request['params']
            rows=[{'time':t,'value':(t//60000)%60,'isNull':1}
                  for t in range(p['startTime'],p['endTime']+1,p['timeSpace']*60000)]
            return {'success':True,'body':{'code':200,'result':{json.dumps({'sgDevId':'a'}):rows}}}
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            service=NationalMeasurements(source,root/'measurements','fixture')
            job=service.prepare('PwrgridConMeasure',['a'],'m','source',
                '2023-01-01T00:00:00+08:00',end_time,sample_minutes=cadence)['job_id']
            state=service.fetch(job,max_calls=50)
            while state['state']=='paused':state=service.fetch(job,max_calls=50)
            self.assertEqual(state['state'],'succeeded')
            before=len(calls)
            exporter=MeasurementExports(root/'exports','fixture',service)
            export=exporter.prepare(job,source_kind='hourly_mean')['job_ref']
            first=exporter.advance(export,max_pages=1)
            self.assertEqual(first['state'],'queued')
            self.assertEqual(first['rows'],24)
            service=NationalMeasurements(source,root/'measurements','fixture')
            exporter=MeasurementExports(root/'exports','fixture',service)
            last=exporter.advance(export,max_pages=8)
            while last['state']=='queued':last=exporter.advance(export,max_pages=8)
            self.assertEqual(last['state'],'succeeded')
            self.assertEqual(last['rows'],expected_hours)
            rows=[]
            artifacts=list(last['artifacts'])
            while last['next_artifact_offset'] is not None:
                last=exporter.status(export,artifact_offset=last['next_artifact_offset'])
                artifacts.extend(last['artifacts'])
            for artifact in artifacts:
                data=exporter.files.read(artifact['artifact_id'])
                rows.extend(csv.DictReader(io.StringIO(base64.b64decode(data['data_base64']).decode())))
            self.assertEqual(len({row['hour_start'] for row in rows}),expected_hours)
            self.assertTrue(all(row['mean']==expected_mean and row['valid_count']==str(60//cadence) and row['sample_coverage_complete']=='True' for row in rows))
            self.assertEqual(len(calls),before)
