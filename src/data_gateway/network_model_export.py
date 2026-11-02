"""Native SDK serialization; topology exports deliberately cannot imply electrical readiness."""
from importlib.metadata import version
import os
import json
from pathlib import Path
import zipfile

from .network_model_equipment import add_equipment


def _length(line, unknown=float('nan')):
    # SG_META_PROPERTY explicitly defines SG_DEV_ACLINE_B.LENGTH in kilometres.
    try:
        import math
        value=float(line['source'].get('LENGTH'))
        return value if math.isfinite(value) and value>0 else unknown
    except (TypeError,ValueError):return unknown


def export_model(model, target_format, directory):
    if target_format=='pypsa' and os.getenv('DATA_GATEWAY_ENGINE_WORKER')!='1':
        from .model_engines import worker
        result=worker('export',model=model,target_format=target_format,directory=directory)
        return result['summary'],Path(result['path'])

    directory = Path(directory)
    directory.mkdir(parents=True,exist_ok=True)
    if 'scenario' in model:
        from .network_model_demo import export_demo
        summary,native=export_demo(model,target_format,directory)
        (directory/'quality.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
        (directory/'source-model.json').write_text(json.dumps({k:v for k,v in model.items() if k!='source_identity'},ensure_ascii=False,allow_nan=False))
        report={'demo_only':model['quality'].get('demo_only',False),'profile':model['profile'],'source_gaps':model['source_gaps'],
                'scenario_input':model.get('scenario_input'),'resolved_scenario':model['scenario'],
                'assumptions':model['assumptions'],'omitted':model['omitted'],'node_map':model['node_map']}
        report_file='demo-assumptions.json' if model['quality'].get('demo_only') else 'scenario-inputs.json'
        (directory/report_file).write_text(json.dumps(report,ensure_ascii=False,allow_nan=False))
        path=directory/'model.zip'
        with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
            for name in [native.name,'quality.json','source-model.json',report_file,'element-map.json','calculation-structure.json']:archive.write(directory/name,name)
        return summary,path
    nan = float('nan')
    buses,lines = model['buses'],model['lines']
    converted=model.get('parameter_conversion',{}).get('lines',{})
    def line_value(row,key,unknown):
        value=converted.get(row['id'],{}).get(key)
        return unknown if value is None else value
    def per_km(row,key,unknown):
        length=_length(row)
        import math
        return line_value(row,key,unknown)/length if math.isfinite(length) else unknown
    if not buses or not lines:
        raise ValueError('No source-evidenced connected lines available for this selection')
    if target_format=='pandapower':
        import pandapower as pp
        net = pp.create_empty_network(name=model['scope']['name'])
        indices = dict(zip([bus['id'] for bus in buses],
            pp.create_buses(net,nr_buses=len(buses),vn_kv=[bus['vn_kv'] for bus in buses],
                            name=[bus['id'] for bus in buses],in_service=False,
                            source_id=[bus['id'] for bus in buses],gateway_state='unknown')))
        pp.create_lines_from_parameters(net,
            from_buses=[indices[line['from_node']] for line in lines],
            to_buses=[indices[line['to_node']] for line in lines],
            length_km=[_length(line) for line in lines],r_ohm_per_km=[per_km(r,'r_ohm',nan) for r in lines],
            x_ohm_per_km=[per_km(r,'x_ohm',nan) for r in lines],
            c_nf_per_km=[line_value(r,'c_nf_per_km',nan) for r in lines],max_i_ka=nan,g_us_per_km=nan,
            name=[line['name'] for line in lines],in_service=False,
            source_id=[line['id'] for line in lines],gateway_state='unknown',
            gateway_parameter_quality='unverified')
        equipment_counts,equipment_omissions=add_equipment(net,model,target_format,indices)
        net['gateway_quality']=model['quality']
        filename='model.pandapower.json';pp.to_json(net,directory/filename)
        loaded = pp.from_json(directory/filename)
        loaded_counts={'buses':len(loaded.bus),'lines':len(loaded.line)}
    elif target_format=='pypsa':
        import pypsa
        net = pypsa.Network(name=model['scope']['name'])
        net.add('Bus',[b['id'] for b in buses],v_nom=[b['vn_kv'] for b in buses],
                source_id=[b['id'] for b in buses])
        net.add('Line',[r['id'] for r in lines],bus0=[r['from_node'] for r in lines],
                bus1=[r['to_node'] for r in lines],r=[line_value(r,'r_ohm',float('inf')) for r in lines],
                x=[line_value(r,'x_ohm',float('inf')) for r in lines],b=[line_value(r,'b_siemens',float('inf')) for r in lines],
                g=float('inf'),s_nom=[line_value(r,'s_nom_mva',float('inf')) for r in lines],
                length=[_length(r,float('inf')) for r in lines],active=False,source_id=[r['id'] for r in lines],gateway_parameters_verified=False)
        equipment_counts,equipment_omissions=add_equipment(net,model,target_format)
        net.meta={'gateway_quality':model['quality'], 'unknown_parameter_encoding':'Infinity is an invalid-parameter sentinel, not a source value. PyPSA replaces NaN with defaults on import; all lines are inactive.'}
        filename='model.pypsa.nc';net.export_to_netcdf(directory/filename)
        loaded = pypsa.Network(directory/filename)
        loaded_counts={'buses':len(loaded.buses),'lines':len(loaded.lines)}
    else:raise ValueError('Unsupported target format')
    if loaded_counts!={'buses':len(buses),'lines':len(lines)}:
        raise ValueError('Native model round-trip count mismatch')
    (directory/'source-model.json').write_text(json.dumps({k:v for k,v in model.items() if k!='source_identity'},ensure_ascii=False,allow_nan=False))
    summary={k:v for k,v in model.items() if k not in {'buses','lines','source_records','excluded','source_identity','parameter_conversion'}}
    summary.update(target_format=target_format,engine_version=version(target_format),model_file=filename,
                   format_load_verified=True,loaded_counts=loaded_counts,
                   native_equipment_counts=equipment_counts,native_equipment_omissions=equipment_omissions,
                   usage='Topology inspection only. Check quality before use; electrical parameters and switch states are not verified.')
    from .model_element_map import write_element_map
    summary.update(baseline=model.get('baseline'), element_map=write_element_map(model, loaded, target_format, version(target_format), directory))
    (directory/'quality.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2))
    path = directory/'model.zip'
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name in [filename,'quality.json','source-model.json','element-map.json','calculation-structure.json']:archive.write(directory/name,name)
    return summary,path
