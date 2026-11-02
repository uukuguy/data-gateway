"""Versioned package staging and explicit activation for isolated instances."""
import argparse
import fcntl
from functools import wraps
import json
import os
from pathlib import Path
import shutil
import tempfile
from .business_packages import load_package


def serialized(function):
    @wraps(function)
    def wrapped(self,*args,**kwargs):
        with (self.root/'.store.lock').open('a') as lock:
            fcntl.flock(lock,fcntl.LOCK_EX)
            try:return function(self,*args,**kwargs)
            finally:fcntl.flock(lock,fcntl.LOCK_UN)
    return wrapped


class PackageStore:
    def __init__(self,root):
        self.root=Path(root).resolve()
        self.root.mkdir(parents=True,exist_ok=True)

    @serialized
    def install(self,directory):
        package=load_package(directory)
        source=Path(directory).resolve()
        if self.root.is_relative_to(source):raise ValueError('Package store cannot be inside source package')
        target=self.root/'packages'/package['package_id']/package['version']
        target.parent.mkdir(parents=True,exist_ok=True)
        if target.exists():raise ValueError('Installed package versions cannot be overwritten')
        for path in source.rglob('*'):
            if path.is_symlink():raise ValueError('Package installation rejects symlinks')
        staging=Path(tempfile.mkdtemp(prefix='.candidate-',dir=target.parent))
        try:
            shutil.copytree(source,staging,dirs_exist_ok=True,ignore=shutil.ignore_patterns('__pycache__','*.pyc','.git'))
            load_package(staging)
            os.rename(staging,target)
        finally:
            if staging.exists():shutil.rmtree(staging)
        return {'package_id':package['package_id'],'version':package['version'],'status':'installed','activated':False}

    def active(self):
        path=self.root/'active.json'
        return json.loads(path.read_text()) if path.exists() else {'format_version':1,'packages':{}}

    @serialized
    def selected_directories(self):
        state=self.active()
        if state.get('format_version')!=1 or not isinstance(state.get('packages'),dict):
            raise ValueError('Invalid active package snapshot')
        import re
        directories=[];names=set()
        for package_id,version in sorted(state['packages'].items()):
            if not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,127}',package_id) or not isinstance(version,str) or not re.fullmatch(r'\d+\.\d+\.\d+',version):
                raise ValueError('Invalid active package identity')
            directory=self.root/'packages'/package_id/version
            if not directory.resolve().is_relative_to(self.root):raise ValueError('Installed package escaped store')
            package=load_package(directory,reserved_names=names)
            if package['package_id']!=package_id or package['version']!=version:
                raise ValueError('Installed package identity does not match selected version')
            names.update(t['name'] for t in package['tools']);directories.append(directory)
        return directories

    @serialized
    def activate(self,package_id,version,*,reserved_names=()):
        # Verify identifiers before constructing filesystem paths.
        import re
        if not isinstance(package_id,str) or not re.fullmatch(r'[A-Za-z][A-Za-z0-9_.-]{0,127}',package_id) or not isinstance(version,str) or not re.fullmatch(r'\d+\.\d+\.\d+',version):
            raise ValueError('Invalid package identifier or version')
        selected=load_package(self.root/'packages'/package_id/version)
        state=self.active()
        names=set(reserved_names)
        for other,revision in state['packages'].items():
            if other==package_id:continue
            package=load_package(self.root/'packages'/other/revision,reserved_names=names)
            names.update(t['name'] for t in package['tools'])
        load_package(self.root/'packages'/package_id/version,reserved_names=names)
        previous=state['packages'].get(package_id)
        state['packages'][package_id]=selected['version']
        descriptor,temp=tempfile.mkstemp(prefix='.active-',dir=self.root)
        try:
            with os.fdopen(descriptor,'w') as handle:
                json.dump(state,handle,ensure_ascii=False,indent=2)
                handle.flush();os.fsync(handle.fileno())
            os.replace(temp,self.root/'active.json')
        finally:
            if Path(temp).exists():Path(temp).unlink()
        return {'package_id':package_id,'version':version,'previous_version':previous,
                'status':'activated','service_restarted':False}


def main():
    parser=argparse.ArgumentParser(description='Stage and select business packages; never restarts services')
    parser.add_argument('--store',type=Path,required=True)
    commands=parser.add_subparsers(dest='command',required=True)
    install=commands.add_parser('install');install.add_argument('directory',type=Path)
    activate=commands.add_parser('activate');activate.add_argument('package_id');activate.add_argument('version')
    commands.add_parser('status')
    args=parser.parse_args()
    store=PackageStore(args.store)
    try:
        value=store.install(args.directory) if args.command=='install' else store.activate(args.package_id,args.version) if args.command=='activate' else store.active()
    except (ValueError,OSError) as exc:parser.exit(1,str(exc)+'\n')
    print(json.dumps(value,ensure_ascii=False,indent=2))


if __name__=='__main__':main()
