#!/usr/bin/env python3
"""Verify published views under Dameng configuration with all source sessions prohibited."""
import argparse
import json
from pathlib import Path
import tempfile
import time
from unittest.mock import patch
from data_gateway.service import Gateway


def main(args):
    original=args.config.resolve()
    config=json.loads(original.read_text())
    config['database']['credentials_file']=str((original.parent/config['database']['credentials_file']).resolve())
    config['network_models']['rules_path']=str((original.parent/config['network_models']['rules_path']).resolve())
    config['network_models']['cache_path']=str(args.cache.resolve())
    config['limits']['cache_path']=None
    report={'status':'running','live_dameng_connectivity_verified':False,'source_connections_permitted':False,'views':[]}
    with tempfile.TemporaryDirectory() as directory:
        path=Path(directory)/'gateway.json';path.write_text(json.dumps(config));path.chmod(0o600)
        gateway=Gateway.from_file(path)
        try:
            with patch.object(gateway.database.driver,'session',side_effect=AssertionError('Unexpected live source connection')):
                for model_ref in args.model_refs:
                    started=time.monotonic();view=gateway.network_models.open_view(model_ref)
                    assert view['state']=='ready',view
                    assert view['schema']=='gateway-electrical-view/2'
                    page=gateway.network_models.read_view(view['view_ref'],view['default_stream'],limit=1)
                    assert page['model_revision']==view['model_revision']
                    assert view['source_manifest']['source_instance']=='local-business-copy'
                    report['views'].append({'model_ref':model_ref,'view_ref':view['view_ref'],'model_revision':view['model_revision'],
                        'captured_source_instance':view['source_manifest']['source_instance'],'active_backend':gateway.database.driver.name,
                        'seconds':time.monotonic()-started})
            report['status']='passed'
        finally:gateway.network_models.close()
    args.output.write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(report['status'])

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__);parser.add_argument('--model-refs', nargs='+', default=['grid:source-grid:0101110000','grid:three_hua','grid:state_grid']);parser.add_argument('--config',type=Path,required=True);parser.add_argument('--cache',type=Path,required=True);parser.add_argument('--output',type=Path,required=True)
    main(parser.parse_args())
