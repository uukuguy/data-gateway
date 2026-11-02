#!/usr/bin/env python3
"""Create a fresh deterministic synthetic grid library, never read a real database."""
import argparse
import json
from pathlib import Path
from synthetic_grid_library import build,PROFILES
def validate_calculations(root, engines=('pandapower','pypsa'), ids=None):
    import subprocess,time,zipfile
    from synthetic_grid_library import SOURCE_ID,validate,dump
    from validate_synthetic_models import SOLVE
    from data_gateway.database.backend import DatabaseBackend
    from data_gateway.database.drivers import SQLiteDriver
    from data_gateway.network_models import NetworkModels
    from data_gateway.model_engines import interpreter
    root=Path(root).resolve();validate(root)
    catalog=json.loads((root/'catalog.json').read_text())
    entries=[e for e in catalog['entries'] if e['level']!='companion' and (ids is None or e['id'] in ids)]
    service=NetworkModels(DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id=SOURCE_ID,schemas=['main']),root/'.cache/models',root/'model-selection.json',schema='main',cache_dataset_id=SOURCE_ID,max_rows=2000000,timeout=3600,source_cache_max_bytes=2000000000,max_bytes=8000000000)
    report={'origin':'synthetic','profile':catalog['profile'],'complete':False,'scopes':{}}
    destination=root/'.cache/calculations';destination.mkdir(parents=True,exist_ok=True)
    try:
        for entry in entries:
            case=json.loads((root/entry['operating_case']).read_text());record={'name':entry['name'],'counts':entry['counts'],'engines':{}};report['scopes'][entry['id']]=record
            for engine in engines:
                start=time.monotonic();ref=service.build('source-grid:'+entry['id'],target_format=engine,selection_profile='station',boundary_policy='internal_only',purpose='power_flow',scenario=case)['job_ref']
                while True:
                    job=service.job(ref)
                    if job['state'] in {'succeeded','failed'}:break
                    if time.monotonic()-start>3600:raise TimeoutError(entry['id'])
                    time.sleep(.1)
                if job['state']!='succeeded':raise RuntimeError(json.dumps({'error':job.get('error'),'quality':job.get('quality')},ensure_ascii=False)[-6000:])
                meta=service.artifact(job['artifact_ref']);assert meta['quality']['power_flow_ready'] and not meta['quality'].get('demo_only')
                native=destination/entry['id']/engine;native.mkdir(parents=True,exist_ok=True)
                with zipfile.ZipFile(root/'.cache/models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(native)
                completed=subprocess.run([interpreter(engine),'-c',SOLVE,str(native/meta['model_file']),engine],capture_output=True,text=True,timeout=1200)
                if completed.returncode:raise RuntimeError(entry['id']+' '+engine+' '+completed.stdout[-2000:]+completed.stderr[-3000:])
                result=json.loads(completed.stdout.splitlines()[-1]);assert result['slacks']==(6 if entry['level']=='national' else 1)
                result.update(seconds=round(time.monotonic()-start,3),power_flow_ready=True,artifact_ref=job['artifact_ref']);record['engines'][engine]=result
                dump(destination/'report.json',report);print(entry['id'],engine,json.dumps(result),flush=True)
        report['complete']=True;dump(destination/'report.json',report)
    finally:service.close()
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--output-dir',type=Path,required=True);parser.add_argument('--profile',choices=PROFILES,default='research');parser.add_argument('--seed',type=int,default=20261028);parser.add_argument('--validate-calculations',action='store_true');parser.add_argument('--scope',action='append');args=parser.parse_args()
    if args.validate_calculations:validate_calculations(args.output_dir,ids=args.scope)
    else:print(json.dumps(build(args.output_dir,profile=args.profile,seed=args.seed)))
