"""Internal process entrypoint; never exposed as an MCP tool."""
import json
from pathlib import Path
import sys


def validate(path,target,calculate):
    if target=='pandapower':
        import pandapower as pp
        net=pp.from_json(path)
        result={'buses':len(net.bus),'lines':len(net.line),
            'native_equipment_counts':{'transformers2':len(net.trafo),'transformers3':len(net.trafo3w),
                'generators':len(net.sgen),'loads':len(net.load),'switches':len(net.switch),
                'busbar_references':sum(len(json.loads(x)) for x in net.bus.get('source_busbar_ids',[]))},
            'inactive_lines':not net.line.in_service.any(),'unknown_r':bool(net.line.r_ohm_per_km.isna().all())}
        result['demo_counts']={'buses':len(net.bus),'lines':len(net.line),'transformers':len(net.trafo),'loads':len(net.load),'balance_sources':len(net.ext_grid)}
        if calculate:
            pp.runpp(net,numba=False,max_iteration=100)
            result.update(power_flow_converged=bool(net.converged),load_mw=float(net.res_load.p_mw.sum()))
            pp.rundcopp(net,verbose=False)
            result.update(optimization_converged=bool(net.OPF_converged),optimization='dc_opf')
    else:
        import pypsa
        net=pypsa.Network(path)
        result={'buses':len(net.buses),'lines':len(net.lines),
            'native_equipment_counts':{'transformers2':len(net.transformers),'transformers3':0,
                'generators':len(net.generators),'loads':len(net.loads),'switches':len(net.links),
                'busbar_references':sum(len(json.loads(x)) for x in net.buses.get('source_busbar_ids',[]))},
            'inactive_lines':not net.lines.active.any(),'unknown_r':bool((net.lines.r==float('inf')).all())}
        result['demo_counts']={'buses':len(net.buses),'lines':len(net.lines),'transformers':len(net.transformers),'loads':len(net.loads),'balance_sources':len(net.generators)}
        if calculate:
            pf=net.pf();result.update(power_flow_converged=bool(pf['converged'].to_numpy().all()),load_mw=float(net.loads.p_set.sum()))
            # The exported finite Slack setpoint is a PF initial value, not an OPF constraint.
            net.generators.loc[net.generators.control=='Slack','p_set']=float('nan')
            status,condition=net.optimize(solver_name='highs',include_objective_constant=False)
            result.update(optimization_converged=status=='ok' and condition=='optimal',optimization='linear_opf',status=status,condition=condition)
    return result


def main():
    request=json.loads(Path(sys.argv[1]).read_text());action=request['action'];target=request['target_format']
    if action=='probe':
        from importlib.metadata import version
        import importlib
        import pandas
        importlib.import_module(target)
        result={'engine_version':version(target),'pandas_version':pandas.__version__}
    elif action=='validate':result=validate(request['path'],target,request['calculate'])
    elif action=='export':
        from .network_model_export import export_model
        summary,path=export_model(request['model'],target,Path(request['directory']))
        result={'summary':summary,'path':str(path)}
    elif action=='export_demo_native':
        from .network_model_demo import export_demo
        summary,path=export_demo(request['model'],target,Path(request['directory']))
        result={'summary':summary,'path':str(path)}
    else:raise ValueError('Unsupported internal engine action')
    Path(sys.argv[2]).write_text(json.dumps(result,allow_nan=False))


if __name__=='__main__':main()
