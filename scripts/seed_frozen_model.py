#!/usr/bin/env python3
"""Copy one validated immutable model into another environment, preserving existing files."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import uuid
from data_gateway.electrical_structure import digest


def sha(path):
    with path.open('rb') as handle:
        return hashlib.file_digest(handle, 'sha256').hexdigest()


def main(args):
    evidence=json.loads(args.report.read_text())
    assert evidence['status']=='passed', 'Require passed model validation'
    view=evidence['view']
    assert (args.source/'electrical/cursor.key').read_bytes()==(args.target/'electrical/cursor.key').read_bytes(), 'Environments must share the original seeded cursor key'
    jobs=[]
    for path in args.source.glob('*.job.json'):
        job=json.loads(path.read_text())
        if job.get('view_ref')==view['view_ref'] and job.get('state')=='succeeded':jobs.append(path.relative_to(args.source))
    assert jobs, 'Completed preparation receipt is required'
    paths=[Path('source-captures')/(view['source_cache']['capture_ref']+'.json.gz'),
           Path('electrical')/(view['view_ref'].split('.')[0]+'.sqlite'),
           Path('source-scopes')/(digest(view['model_ref'])+'.json'), *jobs]
    result={'status':'running','model_ref':view['model_ref'],'model_revision':view['model_revision'],'files':[]}
    for relative in paths:
        source,target=args.source/relative,args.target/relative
        expected=sha(source)
        if target.exists():
            assert sha(target)==expected, f'Existing destination differs: {relative}'
            action='verified_existing'
        else:
            target.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
            temporary=target.with_name(target.name+'.'+uuid.uuid4().hex+'.seeding')
            try:
                shutil.copy2(source,temporary)
                assert sha(temporary)==expected
                temporary.replace(target)
            finally:temporary.unlink(missing_ok=True)
            action='copied'
        result['files'].append({'path':str(relative),'bytes':source.stat().st_size,'sha256':expected,'action':action})
    result['status']='passed'
    args.output.write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
    print(view['model_ref'],'seeded',sum(f['bytes'] for f in result['files']),'bytes')

if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    for name in ['source','target','report','output']:parser.add_argument('--'+name,type=Path,required=True)
    main(parser.parse_args())
