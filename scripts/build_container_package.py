#!/usr/bin/env python3
"""Build matching multi-architecture images and checksum-only public offline payloads."""
import argparse
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tomllib
import tempfile
import os

ROOT=Path(__file__).resolve().parents[1]
PUBLIC_CONFIG=['gateway.json','gateway.sqlite.json','gateway.dameng.json','scan.json','dameng-connection.example.json']
BUSINESS_CONFIG=['model-selection.json','model-demo.json']
HOST_FILES=['compose.yaml','compose.sqlite.yaml','compose.dameng.yaml','.env.example','install.sh','gateway.sh','README.md']


def source_paths():
    paths = [ROOT / name for name in ('Dockerfile', 'pyproject.toml', 'uv.lock', 'README.md',
                                     'engines/pypsa/pyproject.toml', 'engines/pypsa/uv.lock')]
    for folder in ('src', 'providers/epri-service-bus/src', 'providers/grid-database/src',
                   'providers/epri-national-dispatch-bus/src', 'providers/epri-national-dispatch-bus/contracts'):
        paths.extend(p for p in (ROOT / folder).rglob('*') if p.is_file()
                     and '__pycache__' not in p.parts and p.suffix not in {'.pyc', '.pyo'})
    paths.extend((ROOT / 'config/task-presets').glob('*.json'))
    paths.extend(ROOT / 'config/business' / name for name in BUSINESS_CONFIG)
    paths.extend(ROOT / 'deploy/config' / name for name in PUBLIC_CONFIG)
    return sorted(paths)


def stage_source(destination):
    files = {}
    digest = hashlib.sha256()
    for source in source_paths():
        relative = source.relative_to(ROOT)
        target = destination / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        content = source.read_bytes()
        target.write_bytes(content)
        name = relative.as_posix()
        files[name] = hashlib.sha256(content).hexdigest()
        digest.update(name.encode() + b'\0' + content + b'\0')
    manifest = {'manifest_version': 1, 'source_sha256': digest.hexdigest(), 'files_sha256': files}
    (destination / 'release.json').write_text(json.dumps(manifest, indent=2) + '\n')
    return manifest


def payload_paths(package, records):
    paths=[Path(record['archive']) for record in records]
    paths += [Path(name) for name in [*HOST_FILES,'image-ref.txt','source-fingerprint.txt','package.json']]
    paths += [Path('config')/name for name in PUBLIC_CONFIG]
    paths += [Path('config/business')/name for name in BUSINESS_CONFIG]
    source_manifest = package / 'source/release.json'
    if source_manifest.is_file():
        paths.append(Path('debug-source-v1.zip'))
        paths.append(Path('source/release.json'))
        paths.extend(Path('source') / name for name in json.loads(source_manifest.read_text())['files_sha256'])
    return paths


def archive_payload(package, target, payload):
    with tarfile.open(target,'w:gz',compresslevel=3) as tar:
        for relative in [*payload,Path('SHA256SUMS')]:
            tar.add(package/relative,arcname=str(Path(package.name)/relative),recursive=False)


def main():
    with tempfile.TemporaryDirectory(prefix='data-gateway-source-') as temp:
        staged = Path(temp)
        manifest = stage_source(staged)
        from data_gateway.debug_source import build_source_bundle
        build_source_bundle(staged, manifest)
        build_package(staged, manifest['source_sha256'])


def build_package(staged, fingerprint):
    version=tomllib.loads((staged/'pyproject.toml').read_text())['project']['version']
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--release',default=version+'-'+datetime.now().strftime('%Y%m%d')+'-'+fingerprint[:8])
    parser.add_argument('--image',help='Base image reference without the architecture suffix')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'dist/container-deployment')
    parser.add_argument('--architectures',nargs='+',choices=['amd64','arm64'],default=['amd64','arm64'])
    parser.add_argument('--skip-build',action='store_true',help='Package existing images only if their source fingerprint matches')
    parser.add_argument('--base-image',help='Override the pinned Docker base using a verified internal mirror')
    args=parser.parse_args()
    image=args.image or 'data-gateway:'+args.release
    if not re.fullmatch('[A-Za-z0-9._-]+',args.release):parser.error('Release must be a simple filename label')
    if not re.fullmatch('[A-Za-z0-9./:_-]+',image):parser.error('Unsupported image reference characters')
    from data_gateway.release_manifest import require_checked_code, verify_build
    checked_inputs = verify_build(ROOT, source_paths)
    require_checked_code(checked_inputs, json.loads((staged / 'release.json').read_text()))
    output=args.output_dir.resolve();package=output/('data-gateway-'+args.release)
    source = package / 'source'
    if source.exists() and not (source / 'release.json').is_file():
        raise ValueError('Existing source directory has no release manifest')
    if source.exists() and (source / 'release.json').read_bytes() != (staged / 'release.json').read_bytes():
        raise ValueError('Release label already has different sources; choose a new label')
    images=package/'images';images.mkdir(parents=True,exist_ok=True)
    records=[]
    for arch in dict.fromkeys(args.architectures):
        target=images/f'data-gateway-linux-{arch}.tar';tag=image+'-'+arch
        command=['docker','buildx','build','--platform','linux/'+arch,'--tag',tag,'--provenance=false',
            '--progress','plain','--load','--build-arg','BUILD_FINGERPRINT='+fingerprint,
            '--build-arg','RELEASE_VERSION='+args.release]
        if args.base_image:command+=['--build-arg','PYTHON_IMAGE='+args.base_image]
        command.append(str(staged))
        if not args.skip_build:subprocess.run(command,check=True)
        inspected=json.loads(subprocess.check_output(['docker','image','inspect',tag],text=True))[0]
        if inspected['Architecture']!=arch or inspected['Os']!='linux':raise ValueError('Image architecture mismatch: '+tag)
        if inspected.get('Config',{}).get('Labels',{}).get('io.data-gateway.source-fingerprint')!=fingerprint:
            raise ValueError('Image source fingerprint is stale; rebuild '+tag)
        for name in ('release.json', 'debug-source-v1.zip'):
            embedded = subprocess.check_output(['docker', 'run', '--rm', '--platform', 'linux/'+arch,
                                                '--network', 'none', '--entrypoint', 'cat', tag,
                                                '/opt/data-gateway/'+name])
            if embedded != (staged / name).read_bytes():
                raise ValueError(f'Image {name} differs from the source snapshot: {tag}')
        subprocess.run(['docker','image','save','--output',str(target),tag],check=True)
        records.append({'platform':'linux/'+arch,'image':tag,'archive':str(target.relative_to(package)),
                        'image_id':inspected['Id'],'image_uncompressed_bytes':inspected['Size']})
    shutil.copytree(staged, source, dirs_exist_ok=True, ignore=shutil.ignore_patterns('debug-source-v1.zip'))
    shutil.copyfile(staged / 'debug-source-v1.zip', package / 'debug-source-v1.zip')
    for name in HOST_FILES:
        shutil.copyfile(ROOT/'deploy'/name,package/name)
    readme=package/'README.md'
    readme.write_text(readme.read_text().replace('@RELEASE@',args.release))
    for name in ['install.sh','gateway.sh']:(package/name).chmod(0o755)
    (package/'config/business').mkdir(parents=True,exist_ok=True)
    for name in PUBLIC_CONFIG:shutil.copyfile(ROOT/'deploy/config'/name,package/'config'/name)
    for name in BUSINESS_CONFIG:shutil.copyfile(ROOT/'config/business'/name,package/'config/business'/name)
    (package/'image-ref.txt').write_text(image+'\n');(package/'source-fingerprint.txt').write_text(fingerprint+'\n')
    info={'version':version,'release':args.release,'source_fingerprint':fingerprint,'source_sha256':fingerprint,'images':records,
          'backends':['sqlite','dameng'],'model_sdk_baseline':{'pandapower':'3.4.0','pypsa':'1.3.0'},
          'dameng_driver':'dmPython==2.6.1','business_snapshot_included':False,'real_credentials_included':False}
    (package/'package.json').write_text(json.dumps(info,indent=2)+'\n')
    payload=payload_paths(package,records)
    entries=[]
    for relative in payload:
        with (package/relative).open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        entries.append(f'{digest}  {relative}')
    (package/'SHA256SUMS').write_text('\n'.join(entries)+'\n')
    label='-'.join(r['platform'].split('/')[-1] for r in records)
    combined=output/('data-gateway-'+args.release+'-linux-'+label+'.tar.gz')
    archive_payload(package,combined,payload)
    archives=[combined]
    if len(records)>1:
        for record in records:
            arch=record['platform'].split('/')[-1]
            part=output/('data-gateway-'+args.release+'-linux-'+arch+'.tar.gz')
            with tempfile.TemporaryDirectory(prefix='package-'+arch+'-',dir=output) as temp:
                single=Path(temp)/package.name;single.mkdir()
                subset=payload_paths(package,[record])
                for relative in subset:
                    target=single/relative;target.parent.mkdir(parents=True,exist_ok=True)
                    if relative==Path(record['archive']):os.link(package/relative,target)
                    else:shutil.copy2(package/relative,target)
                single_info={**info,'images':[record]}
                (single/'package.json').write_text(json.dumps(single_info,indent=2)+'\n')
                sums=[]
                for relative in subset:
                    with (single/relative).open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
                    sums.append(digest+'  '+str(relative))
                (single/'SHA256SUMS').write_text('\n'.join(sums)+'\n')
                archive_payload(single,part,subset)
            archives.append(part)
    checks=[]
    for path in archives:
        with path.open('rb') as f:digest=hashlib.file_digest(f,'sha256').hexdigest()
        checks.append(digest+'  '+path.name)
    (output/(args.release+'-SHA256SUMS')).write_text('\n'.join(checks)+'\n')
    print(json.dumps({'package':str(combined),'archives':[str(p) for p in archives],
        'release':args.release,'source_fingerprint':fingerprint,'platforms':[r['platform'] for r in records]},ensure_ascii=False))


if __name__=='__main__':main()
