"""Eight authored synthetic business cases; independent of the national ownership tree."""
import copy
import json
from pathlib import Path
import sqlite3
from synthetic_grid_library import SQLiteWriter, SOURCE_ID, province, combine, dump, build as build_models, validate as validate_models, sha

SPECS=[('basic','基础潮流',3),('radial','辐射供电',12),('meshed','多环互联',24),('multivoltage','多电压变电',16),('islands','多岛解列',20),('renewable_storage','新能源储能',40),('acdc','交直流联络',60),('summer','夏季保供',120)]

def _replace_radial(writer, grid, stations, case, counts):
    rows=writer.db.execute('SELECT ID FROM SG_DEV_ACLINE_B WHERE ID LIKE ? ORDER BY ID',(grid+':line%',)).fetchall()
    for (id,) in rows:
        writer.db.execute('DELETE FROM SG_CON_PWRGRID_R_TOPO WHERE ID IN (SELECT ID FROM SG_DEV_ACLINEEND_B WHERE LINE_ID=?)',(id,))
        for table,col in [('SG_DEV_ACLINEEND_B','LINE_ID'),('SG_DEV_ACLINE_P','ID'),('SG_DEV_ACLINE_B','ID')]:writer.db.execute(f'DELETE FROM {table} WHERE {col}=?',(id,))
    case['equipment']=[r for r in case['equipment'] if not r['id'].startswith(grid+':line')]
    for i in range(stations-1):
        id=f'{grid}:radial{i}';writer.line(id,f'{grid}:s{i}',f'{grid}:s{i+1}',220,8+i%4);case['equipment'].append(dict(id=id,in_service=True))
    counts['lines']=stations-1;counts['line_ports']=2*(stations-1)


def append_specialists(root,seed=20261028):
    # Prove immutable model inputs before opening SQLite or rules. Labels alone
    # cannot authorize an arbitrary data source.
    validate_models(root)
    return _append_specialists(root,seed)

def _append_specialists(root,seed):
    if type(seed) is not int or not 0<=seed<=2**31-1:raise ValueError('invalid seed')
    root=Path(root)
    if root.is_symlink():raise ValueError('symlink root')
    catalog=json.loads((root/'catalog.json').read_text())
    if catalog.get('origin')!='synthetic' or catalog.get('source_id')!=SOURCE_ID or any(e.get('family')=='specialist' for e in catalog['entries']):raise ValueError('fresh synthetic research library required')
    (root/'variants').mkdir(exist_ok=True);(root/'specialist-evidence').mkdir(exist_ok=True)
    entries=[]
    with sqlite3.connect(root/'data.sqlite') as db:
        w=SQLiteWriter(db);w.grid('SYN-SPECIALISTS','独立合成业务专项','0101990100','specialist_collection','independent_of_research_totals')
        for number,(key,name,n) in enumerate(SPECS):
            id='SYN-SPECIAL-'+key;w.grid(id,name,'SYN-SPECIALISTS','specialist','authored_synthetic_business_case',synchronous_area=None if key in {'islands','acdc'} else id)
            if key in {'islands','acdc'}:
                cases=[];parts=[]
                for side in range(2):
                    child=id+f':area{side}';db.execute('INSERT INTO SYN_GRID_SYNCHRONOUS_AREA VALUES(?,?)',(id,child));w.grid(child,name+f'电气分区{side}',id,'electrical_area','explicit_synchronous_area')
                    c,count=province(w,child,n//2,number,seed);cases.append(c);parts.append(count)
                case=combine(cases,id+'-baseline');counts={k:sum(c[k] for c in parts) for k in parts[0]}
            else:case,counts=province(w,id,n,number,seed)
            case['name']=id+'-baseline';case['description']='Explicit authored synthetic baseline, never IEEE/CIGRE or measured operation.'
            if key in {'basic','radial'}:_replace_radial(w,id,n,case,counts)
            variants={};criteria={};extra={}
            if key=='basic':
                variant=copy.deepcopy(case);variant['name']=id+'-load-step';variant['loads'][-1]['p_mw']+=5;variant['loads'][-1]['q_mvar']+=1
                variants['load_step']=variant;criteria={'load_step':'total load +5 MW; slack supplies increase plus changed losses; both engines agree on base voltage/loss within tolerance'}
            elif key=='radial':
                variant=copy.deepcopy(case);variant['name']=id+'-demand-growth'
                for load in variant['loads']:load['p_mw']*=1.25;load['q_mvar']*=1.25
                variants['demand_growth']=variant;criteria={'demand_growth':'actual AC losses and slack generation increase; terminal voltage decreases'}
            elif key=='meshed':
                variant=copy.deepcopy(case);variant['name']=id+'-n-1'
                outage=next(r for r in variant['equipment'] if r['id'].endswith(':line1'));outage['in_service']=False
                variants['n_minus_one']=variant;criteria={'n_minus_one':'one actual branch disabled, one island retained, AC flow redistribution measured'};extra['outaged_line']=outage['id']
            elif key=='multivoltage':
                # Replace the first station's two-transformer cascade with one explicit
                # three-winding unit; pair impedances share a declared240MVA base.
                station=id+':s0';old={station+':thm',station+':tml'}
                # SQLite page allocation depends on mutation order; never iterate
                # a hash-randomized set when creating reproducible source bytes.
                for tid in sorted(old):
                    db.execute('DELETE FROM SG_CON_PWRGRID_R_TOPO WHERE ID IN (SELECT ID FROM SG_DEV_TRANSFMWD_B WHERE TRANSFM_ID=?)',(tid,))
                    db.execute('DELETE FROM SG_DEV_TRANSFMWD_B WHERE TRANSFM_ID=?',(tid,));db.execute('DELETE FROM SG_DEV_PWRTRANSFM_B WHERE ID=?',(tid,));db.execute('DELETE FROM SG_DEV_PWRTRANSFM_P_EXTEND WHERE ID=?',(tid,))
                tid=station+':three-winding';w.equipment('SG_DEV_PWRTRANSFM_B',tid,station,1003)
                for suffix,kv,code,node in [('h',500,1003,'ha'),('m',220,1005,'ma'),('l',110,1006,'la')]:
                    wid=tid+':'+suffix;db.execute('INSERT INTO SG_DEV_TRANSFMWD_B VALUES(?,?,?,?,?,?,?)',(wid,'合成三绕组',station,code,tid,240,kv));db.execute('INSERT INTO SG_CON_PWRGRID_R_TOPO VALUES(?,?,?)',(wid,station+':'+node,None))
                db.execute('CREATE TABLE IF NOT EXISTS SG_DEV_PWRTRANSFM_P_THRWINDING(ID TEXT PRIMARY KEY,CONNECTION_GROUP TEXT,NOLOAD_LOSS_KW REAL,NOLOAD_CURRENT REAL,SHORT_CIR_IMPED_B REAL,SHORT_CIR_IMPED_C REAL,SHORT_CIR_IMPED_D REAL,SHORT_CIR_LOSS_B_KW REAL,SHORT_CIR_LOSS_C_KW REAL,SHORT_CIR_LOSS_D_KW REAL)')
                db.execute('INSERT INTO SG_DEV_PWRTRANSFM_P_THRWINDING VALUES(?,?,?,?,?,?,?,?,?,?)',(tid,'YNyn0yn0',48,.2,12,12,12,720,720,720))
                case['equipment']=[r for r in case['equipment'] if r['id'] not in old]+[dict(id=tid,in_service=True)]
                case['transformers']=[r for r in case['transformers'] if r['id'] not in old]+[dict(id=tid,tap_ratio=1.)]
                counts['transformers']-=1;counts['expected_reduced_buses']+=1;extra['three_winding_transformers']=1
                variant=copy.deepcopy(case);variant['name']=id+'-tap-change';variant['transformers'][1]['tap_ratio']=1.02
                variants['tap_change']=variant;criteria={'tap_change':'specified transformer tap changes and corresponding low voltage changes'};extra['changed_transformer']=variant['transformers'][1]['id']
            elif key=='islands':
                # Baseline two islands, reconnection closes a physically represented intertie.
                tie=id+':reconnection';w.line(tie,id+':area0:s0',id+':area1:s0',500,20)
                case['equipment'].append(dict(id=tie,in_service=False));counts['lines']+=1;counts['line_ports']+=2
                variant=copy.deepcopy(case);variant['name']=id+'-rejoined';variant['equipment'][-1]['in_service']=True
                for gen in variant['generators']:
                    if gen['id']==id+':area1:s0:generator':gen['control']='PV';gen['p_mw']=sum(x['p_mw'] for x in cases[1]['loads'][:10])
                variants['rejoined']=variant;criteria={'rejoined':'two source islands and two slacks become one connected island and one slack via actual tie'}
            elif key=='renewable_storage':
                # Battery as explicit signed injection; SOC verified separately over96 intervals.
                battery=id+':battery';node=id+':s10:ma';w.equipment('SG_DEV_GENERATOR_B',battery,id+':s10',1005,node)
                wind=id+':wind';w.equipment('SG_DEV_GENERATOR_B',wind,id+':s20',1005,id+':s20:ma')
                case['generators'].append(dict(id=wind+':injection',node_id=id+':s20:ma',control='PQ',p_mw=25,q_mvar=0,p_max_mw=60,q_min_mvar=-30,q_max_mvar=30,cost=0))
                for generator in case['generators']:
                    if generator['id']==id+':s20:generator':generator['p_mw']-=25
                case['loads'].append(dict(id=battery+':charge',node_id=node,p_mw=10,q_mvar=0))
                variant=copy.deepcopy(case);variant['name']=id+'-discharge';variant['loads'][-1]['p_mw']=-8
                variants['battery_discharge']=variant
                curtailed=copy.deepcopy(case);curtailed['name']=id+'-renewable-curtailment';curtailed['generators'][-1]['p_mw']=5
                variants['renewable_curtailment']=curtailed
                soc=50.;schedule=[]
                for step in range(96):
                    power=-10 if step<16 else (8 if 48<=step<64 else 0)
                    soc+=(-power*.95 if power<0 else -power/.95)*.25
                    schedule.append(dict(step=step,storage_power_mw=power,energy_mwh=round(soc,8)))
                dump(root/'specialist-evidence'/f'{id}-soc.json',dict(origin='synthetic',capacity_mwh=100,initial_energy_mwh=50,step_hours=.25,charge_efficiency=.95,discharge_efficiency=.95,positive_power='discharge',samples=schedule))
                criteria={'battery_discharge':'AC net load decreases18 MW; SOC independent96-step integration within0..100MWh','renewable_curtailment':'wind25MW baseline to5MW curtailed; actual slack power rises approximately20MW'};extra['soc_file']=f'specialist-evidence/{id}-soc.json'
            elif key=='acdc':
                outgoing=dict(id=id+':dc-export',node_id=id+':area0:s0:ma',p_mw=10,q_mvar=0);incoming=dict(id=id+':dc-import',node_id=id+':area1:s0:ma',p_mw=-9.8,q_mvar=0)
                case['loads'] += [outgoing,incoming];variant=copy.deepcopy(case);variant['name']=id+'-dc-blocked';variant['loads']=variant['loads'][:-2]
                variants['dc_blocked']=variant;criteria={'dc_blocked':'two independent AC areas preserved, remove10MW export/-9.8MW import; net equivalent loss decreases0.2MW'}
                db.execute('INSERT INTO SYN_DC_EQUIVALENT VALUES(?,?,?,?,?,?)',(id+':dc',id+':area0',id+':area1',10,.02,'authored active power loss equivalent, not converter dynamics'))
            elif key=='summer':
                hot=copy.deepcopy(case);hot['name']=id+'-hot'
                for load in hot['loads']:load['p_mw']*=1.3;load['q_mvar']*=1.3
                demand=copy.deepcopy(hot);demand['name']=id+'-demand-response'
                for load in demand['loads']:load['p_mw']*=.9;load['q_mvar']*=.9
                variants={'hot':hot,'demand_response':demand};criteria={'hot':'load rises30%; actual flow loading increases; apply explicit thermal rating factor0.8 in postsolve comparison','demand_response':'10% demand reduction from hot case reduces slack output and maximum loading'};extra['thermal_rating_factor']=.8
            paths={}
            for key_variant,value in variants.items():
                path=f'variants/{id}-{key_variant}.json';dump(root/path,value);paths[key_variant]=path
            dump(root/'cases'/f'{id}.json',case)
            # Catalog source-device counts come from generated ownership joins,
            # including added wind/storage devices and multiwinding replacements.
            ownership='WITH RECURSIVE owned(ID) AS (SELECT ? UNION ALL SELECT g.ID FROM SG_CON_PWRGRID_B g JOIN owned o ON g.PARENT_ID=o.ID) '
            for field,table in [('generators','SG_DEV_GENERATOR_B'),('loads','SG_CON_LOAD_B'),('transformers','SG_DEV_PWRTRANSFM_B'),('breakers','SG_DEV_BREAKER_B'),('busbar_devices','SG_DEV_BUSBAR_B')]:
                counts[field]=db.execute(ownership+f'SELECT COUNT(*) FROM {table} WHERE ST_ID IN (SELECT ID FROM SG_CON_SUBSTATION_B WHERE PG_ID IN (SELECT ID FROM owned))',(id,)).fetchone()[0]
            entry=dict(id=id,name=name,family='specialist',level='specialist',parent_id='SYN-SPECIALISTS',source_scope=dict(source_instance=SOURCE_ID,object_type='grid',object_id=id),operating_case=f'cases/{id}.json',counts=counts,representation='authored_synthetic_business_case',selection_profile='station',boundary_policy='internal_only',variants=paths,acceptance=criteria,**extra)
            entries.append(entry)
    catalog['entries']+=entries;catalog['specialists_generation']={'version':1,'seed':seed};dump(root/'catalog.json',catalog)
    return entries


def validate_specialists(root):
    """Canonical verification before any SQLite, rule or scenario content is consumed.

    Standalone append retains the model manifest; a complete business suite has
    its own canonical builder and validator. Neither trusts self-reported hashes.
    """
    import tempfile
    root=Path(root)
    if root.is_symlink() or not root.is_dir():raise ValueError('invalid root')
    for name in ['manifest.json','catalog.json']:
        path=root/name
        if path.is_symlink() or not path.is_file() or path.stat().st_size>2_000_000:raise ValueError('invalid generation metadata')
    manifest=json.loads((root/'manifest.json').read_text())
    if manifest.get('backend')=='research_suite':
        from build_synthetic_suite import validate as validate_suite
        return validate_suite(root)
    if manifest.get('backend')!='grid_library':raise ValueError('unsupported synthetic generation')
    catalog=json.loads((root/'catalog.json').read_text())
    generation=catalog.get('specialists_generation',{})
    if set(generation)!={'seed','version'} or generation['version']!=1:raise ValueError('missing specialist generation metadata')
    with tempfile.TemporaryDirectory(prefix='synthetic-specialist-verify-') as tmp:
        reference=Path(tmp)/'reference';build_models(reference,**manifest['parameters']);_append_specialists(reference,generation['seed'])
        expected={str(p.relative_to(reference)) for p in reference.rglob('*') if p.is_file()}
        actual=set()
        for path in root.rglob('*'):
            if path.is_symlink():raise ValueError('symlink in specialist source')
            name=str(path.relative_to(root))
            if name=='.cache' or name.startswith('.cache/'):continue
            if path.is_file():actual.add(name)
        if actual!=expected:raise ValueError('unexpected specialist source files')
        for name in expected:
            if (root/name).stat().st_size!=(reference/name).stat().st_size or sha(root/name)!=sha(reference/name):raise ValueError('specialist source differs from canonical generation: '+name)
    return {'origin':'synthetic','backend':'specialist_library','parameters':manifest['parameters'],'specialists_generation':generation}
