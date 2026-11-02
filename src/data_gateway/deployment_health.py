"""Startup configuration checks; no credentials or business records are printed."""
import importlib
from importlib.metadata import version
import json
import os
from pathlib import Path
import sqlite3
import subprocess

from .catalog import Catalog
from .database.factory import create_backend


def check_configuration(config, backend, check_engines=True, connect=False):
    config=Path(config).resolve()
    if backend not in {'sqlite','dameng'}:raise ValueError('Choose backend sqlite or dameng')
    if not config.is_file():raise ValueError('Gateway configuration file is missing')
    catalog=Catalog.from_file(config)
    settings=catalog.settings
    if settings.data_backend!='database' or settings.database is None or settings.database.driver!=backend:
        raise ValueError('Selected backend does not match the gateway configuration')
    report={'status':'passed','backend':backend,'config':str(config),'snapshot_pair_verified':False,
            'business_coverage_verified':False,'source_connection_probed':False}
    if backend=='sqlite':
        paths=[]
        for value in [settings.database.metadata_path,settings.database.data_path]:
            if not value:raise ValueError('SQLite backend requires the matching metadata and data snapshot files')
            path=(catalog.root/value).resolve()
            if not path.is_file() or not os.access(path,os.R_OK):raise ValueError('SQLite snapshot file is missing or unreadable')
            paths.append(path)
        if paths[0]==paths[1]:raise ValueError('Deployment requires a paired metadata/data snapshot')
        infos=[]
        for path in paths:
            try:
                with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as c:
                    infos.append(dict(c.execute('SELECT key,value FROM _dg_info')))
            except sqlite3.Error as exc:raise ValueError('SQLite snapshot control metadata is unreadable') from exc
        first,second=infos
        if any(info.get('state')!='complete' for info in infos) or any(not first.get(k) or first.get(k)!=second.get(k) for k in ['snapshot_id','bundle_id']):
            raise ValueError('SQLite snapshot metadata/data identifiers do not match a completed pair')
        report.update(snapshot_pair_verified=True,snapshot_id=first['snapshot_id'],bundle_id=first['bundle_id'],
                      snapshot_check='Control metadata only; use transfer checksums for complete file verification')
    else:
        value=settings.database.credentials_file
        path=(catalog.root/value).resolve() if value else None
        if path is None or not path.is_file() or not os.access(path,os.R_OK):
            raise ValueError('Dameng credentials file is missing or unreadable by the container user')
        try:credentials=json.loads(path.read_text())
        except (OSError,ValueError) as exc:raise ValueError('Dameng credentials file is not valid JSON') from exc
        if not isinstance(credentials,dict) or not all(credentials.get(k) for k in ['user','password','server','port']):
            raise ValueError('Dameng credentials require nonempty user/password/server/port fields')
        if type(credentials['port']) is not int or not 1<=credentials['port']<=65535:
            raise ValueError('Dameng port must be an integer in 1..65535')
        report['credentials_structure_verified']=True
        if check_engines:
            module='dmPython' if os.name=='posix' and __import__('sys').platform!='darwin' else 'jaydebeapi'
            try:importlib.import_module(module)
            except Exception as exc:raise ValueError('Dameng driver cannot be loaded in this runtime') from exc
            report['dameng_driver']=module
    if settings.network_models is not None:
        rules=(catalog.root/settings.network_models.rules_path).resolve()
        profile=rules.with_name('model-demo.json')
        if not rules.is_file() or not profile.is_file():raise ValueError('Model selection/demo configuration files are missing')
        from .model_selection import load_rules
        from .network_model_demo import load_profile
        load_rules(rules);load_profile(profile)
        if check_engines:
            from .model_engines import engine_version,worker
            report['model_engines']={}
            for name in ['pandapower','pypsa']:
                actual=engine_version(name)
                probe=worker('probe',target_format=name)
                pandas_major=int(probe['pandas_version'].split('.')[0])
                if (name=='pandapower' and pandas_major!=2) or (name=='pypsa' and pandas_major<3):
                    raise ValueError('Model engine dependencies are not isolated: '+name)
                report['model_engines'][name]={'version':actual,'native_import_verified':True,
                                               'pandas_version':probe['pandas_version']}
    if connect:
        source=create_backend(settings.database,catalog.root)
        with source.driver.session() as session:
            session.read('SELECT 1 AS PROBE_VALUE'+(' FROM DUAL' if backend=='dameng' else ''),[],1)
        report['source_connection_probed']=True
    return report
