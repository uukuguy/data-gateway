#!/usr/bin/env python3
"""Actual native AC calculations and explicit business-effect checks for authored cases."""
import argparse
import json
from pathlib import Path
import subprocess
import time
import zipfile
from synthetic_grid_library import SOURCE_ID,dump
from synthetic_specialists import validate_specialists
from validate_synthetic_models import SOLVE
from data_gateway.database.backend import DatabaseBackend
from data_gateway.database.drivers import SQLiteDriver
from data_gateway.network_models import NetworkModels
from data_gateway.model_engines import interpreter

EXTRA = """
if engine=='pandapower':
 import networkx as nx
 import pandapower.topology as top
 result['islands']=nx.number_connected_components(top.create_nxgraph(n))
 result['slack_mw']=float(n.res_ext_grid.p_mw.sum())
 result['bus_voltage_pu']={str(n.bus.loc[i,'name']):float(v) for i,v in n.res_bus.vm_pu.items()}
 result['line_p_mw']={str(n.line.loc[i,'name']):float(v) for i,v in n.res_line.p_from_mw.items()}
else:
 result['islands']=len(n.sub_networks)
 result['slack_mw']=float(n.generators_t.p.loc[:,n.generators.control=='Slack'].sum().sum())
 result['bus_voltage_pu']={str(k):float(v) for k,v in n.buses_t.v_mag_pu.iloc[0].items()}
 result['line_p_mw']={str(k):float(v) for k,v in n.lines_t.p0.iloc[0].items()}
print(json.dumps(result))
"""

def assert_effects(entry,runs,root):
    base=runs['baseline'];key=entry['id'].removeprefix('SYN-SPECIAL-')
    if key=='basic':
        v=runs['load_step'];assert abs(v['load_mw']-base['load_mw']-5)<1e-6;assert v['slack_mw']>base['slack_mw']
    elif key=='radial':
        v=runs['demand_growth'];assert v['loss_mw']>base['loss_mw'];assert v['voltage_min_pu']<base['voltage_min_pu'];assert v['slack_mw']>base['slack_mw']
    elif key=='meshed':
        v=runs['n_minus_one'];assert v['lines']==base['lines']-1 and v['islands']==base['islands']==1
        assert max(abs(flow-v['line_p_mw'][id]) for id,flow in base['line_p_mw'].items() if id in v['line_p_mw'])>1e-3
    elif key=='multivoltage':
        variant=runs['tap_change'];station=entry['changed_transformer'].rsplit(':t',1)[0]
        affected=[id for id in base['bus_voltage_pu'] if id.startswith(station+':l')]
        assert affected and max(abs(variant['bus_voltage_pu'][id]-base['bus_voltage_pu'][id]) for id in affected)>1e-4
    elif key=='islands':assert base['islands']==base['slacks']==2 and runs['rejoined']['islands']==runs['rejoined']['slacks']==1
    elif key=='renewable_storage':
        assert abs(base['load_mw']-runs['battery_discharge']['load_mw']-18)<1e-6
        assert runs['renewable_curtailment']['slack_mw']-base['slack_mw']>19
        soc=json.loads((root/entry['soc_file']).read_text());energy=soc['initial_energy_mwh']
        for row in soc['samples']:
            power=row['storage_power_mw'];energy+=(-power*soc['charge_efficiency'] if power<0 else -power/soc['discharge_efficiency'])*soc['step_hours']
            assert abs(energy-row['energy_mwh'])<1e-7 and 0<=energy<=soc['capacity_mwh']
    elif key=='acdc':
        blocked=runs['dc_blocked'];assert base['islands']==blocked['islands']==2;assert abs(base['load_mw']-blocked['load_mw']-.2)<1e-6
    elif key=='summer':
        hot,dr=runs['hot'],runs['demand_response'];assert abs(hot['load_mw']/base['load_mw']-1.3)<1e-6
        assert hot['max_loading_percent']>dr['max_loading_percent'] and hot['slack_mw']>dr['slack_mw'];assert abs(dr['load_mw']/hot['load_mw']-.9)<1e-6
        for case in [base,hot,dr]:case['derated_max_loading_percent']=case['max_loading_percent']/entry['thermal_rating_factor']


def run(root,engines=('pandapower','pypsa')):
    validate_specialists(root)
    root=Path(root).resolve();catalog=json.loads((root/'catalog.json').read_text());assert catalog['origin']=='synthetic' and catalog['source_id']==SOURCE_ID
    entries=[e for e in catalog['entries'] if e['family']=='specialist'];assert len(entries)==8
    destination=root/'.cache/specialist-validation';destination.mkdir(parents=True,exist_ok=True)
    service=NetworkModels(DatabaseBackend(SQLiteDriver(root/'data.sqlite'),source_id=SOURCE_ID,schemas=['main']),root/'.cache/models',root/'model-selection.json',schema='main',cache_dataset_id=SOURCE_ID,timeout=3600,max_rows=2000000)
    report={'origin':'synthetic','complete':False,'demo_fallback':False,'entries':{}}
    try:
        for entry in entries:
            record={'name':entry['name'],'engines':{},'acceptance':entry['acceptance']};report['entries'][entry['id']]=record
            for engine in engines:
                results={};record['engines'][engine]=results
                for label,path in {'baseline':entry['operating_case'],**entry['variants']}.items():
                    case=json.loads((root/path).read_text());start=time.monotonic();ref=service.build('source-grid:'+entry['id'],target_format=engine,selection_profile='station',boundary_policy='internal_only',purpose='power_flow',scenario=case)['job_ref']
                    while True:
                        job=service.job(ref)
                        if job['state'] in {'succeeded','failed'}:break
                        if time.monotonic()-start>600:raise TimeoutError(entry['id'])
                        time.sleep(.05)
                    assert job['state']=='succeeded',(entry['id'],label,job.get('error'),job.get('quality'))
                    meta=service.artifact(job['artifact_ref']);assert meta['quality']['power_flow_ready'] and not meta['quality'].get('demo_only')
                    native=destination/entry['id']/engine/label;native.mkdir(parents=True,exist_ok=True)
                    with zipfile.ZipFile(root/'.cache/models'/(job['artifact_ref']+'.zip')) as archive:archive.extractall(native)
                    code=SOLVE.replace('print(json.dumps(result))',EXTRA)
                    completed=subprocess.run([interpreter(engine),'-c',code,str(native/meta['model_file']),engine],capture_output=True,text=True,timeout=300)
                    if completed.returncode:raise RuntimeError(entry['id']+' '+engine+' '+label+' '+completed.stdout[-2000:]+completed.stderr[-2500:])
                    result=json.loads(completed.stdout.splitlines()[-1]);result.update(seconds=round(time.monotonic()-start,3),artifact_ref=job['artifact_ref'],power_flow_ready=True);results[label]=result
                    print(entry['id'],engine,label,'converged',flush=True);dump(destination/'report.json',report)
                assert_effects(entry,results,root);record.setdefault('effect_checks',{})[engine]='passed';dump(destination/'report.json',report)
            if set(engines)=={'pandapower','pypsa'}:
                a=record['engines']['pandapower']['baseline'];b=record['engines']['pypsa']['baseline'];assert abs(a['loss_mw']-b['loss_mw'])<.01;assert abs(a['voltage_min_pu']-b['voltage_min_pu'])<1e-5
        report['complete']=True;dump(destination/'report.json',report)
    finally:service.close()
    return report

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--root',type=Path,required=True);args=parser.parse_args();run(args.root)
