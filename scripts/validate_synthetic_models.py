#!/usr/bin/env python3
"""Validate generated synthetic grids only, exporting and solving both native engines."""
import argparse
import json
from pathlib import Path
import subprocess
import time
import zipfile
from build_model_fixture import SCENARIOS, validate
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_models import NetworkModels
from data_gateway.model_engines import interpreter

SOLVE = r'''
import json,sys,numpy as np
path,engine=sys.argv[1:]
if engine=='pandapower':
 import pandapower as pp
 n=pp.from_json(path);pp.runpp(n,numba=False,max_iteration=100)
 v=n.res_bus.vm_pu.to_numpy();load=float(n.res_load.p_mw.sum());generation=float(n.res_ext_grid.p_mw.sum()+n.res_gen.p_mw.sum()+n.res_sgen.p_mw.sum());loss=float(n.res_line.pl_mw.sum()+n.res_trafo.pl_mw.sum())
 loading=max(float(n.res_line.loading_percent.max()),float(n.res_trafo.loading_percent.max()))
 result=dict(converged=bool(n.converged),slacks=len(n.ext_grid),buses=len(n.bus),lines=len(n.line),transformers=len(n.trafo))
else:
 import pypsa
 n=pypsa.Network(path);pf=n.pf();assert np.isfinite(n.generators_t.p.to_numpy()).all(),'nonfinite native generator dispatch';v=n.buses_t.v_mag_pu.to_numpy();load=float(n.loads_t.p.sum().sum());generation=float(n.generators_t.p.sum().sum());loss=float((n.lines_t.p0+n.lines_t.p1).sum().sum()+(n.transformers_t.p0+n.transformers_t.p1).sum().sum())
 loading=max(float(((getattr(dynamic,'p'+side)**2+getattr(dynamic,'q'+side)**2)**.5/static.s_nom*100).max().max()) for static,dynamic in [(n.lines,n.lines_t),(n.transformers,n.transformers_t)] for side in ['0','1'])
 result=dict(converged=bool(pf['converged'].to_numpy().all()),slacks=int((n.generators.control=='Slack').sum()),buses=len(n.buses),lines=len(n.lines),transformers=len(n.transformers))
result['loading_metric']='pandapower native loading_percent' if engine=='pandapower' else 'maximum apparent MVA at either branch terminal / nominal MVA'
result.update(voltage_min_pu=float(np.min(v)),voltage_max_pu=float(np.max(v)),max_loading_percent=loading,load_mw=load,generation_mw=generation,loss_mw=loss,power_balance_error_mw=abs(generation-load-loss))
assert result['converged'] and np.isfinite(v).all() and .9<=result['voltage_min_pu']<=result['voltage_max_pu']<=1.1,result
assert loading<=100 and result['power_balance_error_mw']<.001,result
print(json.dumps(result))
'''

def run(root):
    root=Path(root).resolve();report={'origin':'synthetic','purpose':'power_flow','demo_fallback':False,'complete':False,'expected_engine_runs':12,'scenarios':{}}
    for name in SCENARIOS:
        path=root/name;manifest=validate(path)
        service=NetworkModels(DatabaseBackend(SQLiteDriver(path/'data.sqlite'),source_id=manifest['source_scope']['source_instance'],schemas=['main']),path/'.cache/models',path/'model-selection.json',schema='main',cache_dataset_id=manifest['source_scope']['source_instance'])
        entry={'name':manifest['name'],'engines':{}};report['scenarios'][name]=entry
        try:
            case=json.loads((path/'operating-case.json').read_text())
            opened=service.open_view(None,scope=manifest['source_scope'],selection_profile='station')
            preparation_deadline=time.monotonic()+120
            while opened['state']=='preparing':
                if time.monotonic()>preparation_deadline:raise TimeoutError(name+' source preparation')
                time.sleep(.01);opened=service.open_view(None,scope=manifest['source_scope'],selection_profile='station')
            assert opened['state']=='ready',opened
            entry['source_view']={'state':opened['state'],'name':opened['name'],'model_ref':opened['model_ref']}
            for engine in ['pandapower','pypsa']:
                started=time.monotonic();ref=service.build('north',target_format=engine,selection_profile='station',purpose='power_flow',scenario=case)['job_ref']
                while True:
                    job=service.job(ref)
                    if job['state'] in {'succeeded','failed'}:break
                    if time.monotonic()-started>600:raise TimeoutError(name)
                    time.sleep(.05)
                assert job['state']=='succeeded',job
                meta=service.artifact(job['artifact_ref']);assert meta['quality']['power_flow_ready'],meta
                native=path/'.cache/validation'/engine;native.mkdir(parents=True,exist_ok=True)
                with zipfile.ZipFile(path/'.cache/models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(native)
                solved=subprocess.run([interpreter(engine),'-c',SOLVE,str(native/meta['model_file']),engine],capture_output=True,text=True,timeout=300)
                if solved.returncode:raise RuntimeError(name+' '+engine+' '+solved.stdout[-2000:]+solved.stderr[-2000:])
                result=json.loads(solved.stdout.splitlines()[-1]);assert result['slacks']==manifest['oracle']['connected_components'],result
                result.update(seconds=round(time.monotonic()-started,3),power_flow_ready=True,artifact_ref=job['artifact_ref']);entry['engines'][engine]=result
                print(name,engine,json.dumps(result),flush=True)
                (root/'power-flow-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
        finally:service.close()
    report['complete']=True
    (root/'power-flow-validation.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,required=True);args=parser.parse_args();run(args.root)
