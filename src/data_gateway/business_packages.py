"""Static business-package candidate checks. Never imports package handlers."""
import argparse
import json
from pathlib import Path
import re
from jsonschema import Draft202012Validator


def _identifier(value):
    return isinstance(value,str) and re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,127}',value)


def _local_references(schema):
    if isinstance(schema,dict):
        for key,value in schema.items():
            if key in {'$ref','$dynamicRef'} and (not isinstance(value,str) or not value.startswith('#')):
                raise ValueError('Package schemas require local references; external resolution is disabled')
            _local_references(value)
    elif isinstance(schema,list):
        for value in schema:_local_references(value)


def load_package(directory, *, reserved_names=()):
    root=Path(directory).resolve()
    path=root/'package.json'
    if path.is_symlink() or path.stat().st_size>1_000_000:
        raise ValueError('Manifest must be a local regular JSON file of at most 1MB')
    package=json.loads(path.read_text())
    if not isinstance(package,dict) or package.get('format_version')!=1:
        raise ValueError('Unsupported package format_version')
    if not _identifier(package.get('package_id')) or not isinstance(package.get('version'),str) or not re.fullmatch(r'\d+\.\d+\.\d+',package['version']):
        raise ValueError('Explicit package identifier and major.minor.patch version required')
    tools=package.get('tools')
    if not isinstance(tools,list) or not 1<=len(tools)<=200:
        raise ValueError('Package requires between 1 and 200 tools')
    names=set(reserved_names)
    for tool in tools:
        if not isinstance(tool,dict) or not _identifier(tool.get('name')) or tool['name'] in names:
            raise ValueError('Tool name is invalid, duplicated or already registered')
        names.add(tool['name'])
        for key in ('title','description'):
            if not isinstance(tool.get(key),str) or not tool[key].strip():
                raise ValueError('Tool requires title and description')
        if not isinstance(tool.get('read_only'),bool):
            raise ValueError('Tool must explicitly declare read_only')
        for key in ('input_schema','output_schema'):
            schema=tool.get(key)
            if not isinstance(schema,dict):raise ValueError('Tool requires object schemas')
            _local_references(schema)
            Draft202012Validator.check_schema(schema)
        handler=tool.get('handler','')
        if not isinstance(handler,str) or handler.count(':')!=1:
            raise ValueError('Handler must use relative-file.py:function format')
        filename,function=handler.split(':')
        target=(root/filename).resolve()
        if Path(filename).is_absolute() or not target.is_relative_to(root) or target.suffix!='.py' or not re.fullmatch(r'[A-Za-z_]\w*',function):
            raise ValueError('Handler must remain inside the package')
        if not target.is_file():raise ValueError('Handler file does not exist')
    return package


def compare_catalogs(old,new):
    def index(tools):
        result={}
        for tool in tools:
            name=tool['name']
            if name in result:raise ValueError('Duplicate catalog tool name')
            result[name]=tool
        return result
    before,after=index(old),index(new)
    shared=before.keys() & after.keys()
    changed=sorted(n for n in shared if before[n]!=after[n])
    schema_changed=sorted(n for n in shared if any(before[n].get(k)!=after[n].get(k) for k in ('input_schema','output_schema')))
    return {'added':sorted(after.keys()-before.keys()),'removed':sorted(before.keys()-after.keys()),
            'changed':changed,'schema_changed':schema_changed,'compatibility_verified':False}


def main():
    parser=argparse.ArgumentParser(description='Check a business package candidate without executing handlers')
    parser.add_argument('directory',type=Path)
    parser.add_argument('--baseline',type=Path,help='Previously checked package directory')
    args=parser.parse_args()
    try:
        package=load_package(args.directory)
        report={'status':'passed','package_id':package['package_id'],'version':package['version'],
                'tool_names':[t['name'] for t in package['tools']],
                'scope':'static_candidate_only','runtime_verified':False}
        if args.baseline:report['diff']=compare_catalogs(load_package(args.baseline)['tools'],package['tools'])
    except (ValueError,OSError) as exc:
        parser.exit(1,'Package check failed: '+str(exc)+'\n')
    print(json.dumps(report,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
