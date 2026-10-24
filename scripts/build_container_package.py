#!/usr/bin/env python3
"""Build Docker-loadable amd64/arm64 images and assemble an offline deployment bundle."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tomllib

ROOT=Path(__file__).resolve().parents[1]


def payload_paths(package, records):
    """Ship only declared build outputs; never include an existing runtime .env/state."""
    paths=[Path(record['archive']) for record in records]
    paths += [Path(name) for name in ['compose.yaml','compose.sqlite.yaml','.env.example','install.sh','README.md','image-ref.txt','package.json']]
    paths += [Path('config')/name for name in ['gateway.json','gateway.sqlite.json','scan.json']]
    return paths


def main():
    version=tomllib.loads((ROOT/'pyproject.toml').read_text())['project']['version']
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--image',default=f'data-gateway:{version}')
    parser.add_argument('--output-dir',type=Path,default=ROOT/'dist/container-deployment')
    parser.add_argument('--architectures',nargs='+',choices=['amd64','arm64'],default=['amd64','arm64'])
    parser.add_argument('--skip-build', action='store_true', help='Package existing local architecture images after validation')
    parser.add_argument('--base-image',help='Override Dockerfile base image, for an internal registry mirror')
    args=parser.parse_args()
    if not re.fullmatch(r'[A-Za-z0-9./:_-]+',args.image):parser.error('Unsupported image reference characters')
    output=args.output_dir.resolve();package=output/f'data-gateway-{version}'
    images=package/'images';images.mkdir(parents=True,exist_ok=True)
    records=[]
    for arch in dict.fromkeys(args.architectures):
        target=images/f'data-gateway-linux-{arch}.tar';tag=f'{args.image}-{arch}'
        command=['docker','buildx','build','--platform',f'linux/{arch}','--tag',tag,
                 '--provenance=false','--progress','plain','--load']
        if args.base_image:command+=['--build-arg',f'PYTHON_IMAGE={args.base_image}']
        command.append(str(ROOT))
        if not args.skip_build:
            subprocess.run(command,check=True)
        inspected=json.loads(subprocess.check_output(['docker','image','inspect',tag],text=True))[0]
        if inspected['Architecture'] != arch or inspected['Os'] != 'linux':
            raise ValueError('Image platform differs from requested archive: '+tag)
        subprocess.run(['docker','image','save','--output',str(target),tag],check=True)
        records.append({'platform':f'linux/{arch}','image':tag,'archive':str(target.relative_to(package)), 'image_id':inspected['Id']})
    shutil.copytree(ROOT/'deploy/config',package/'config',dirs_exist_ok=True)
    for name in ['compose.yaml','compose.sqlite.yaml','.env.example','install.sh','README.md']:
        shutil.copyfile(ROOT/'deploy'/name,package/name)
    (package/'install.sh').chmod(0o755)
    (package/'image-ref.txt').write_text(args.image+'\n')
    (package/'package.json').write_text(json.dumps({'version':version,'images':records},indent=2)+'\n')
    entries=[]
    payload=payload_paths(package,records)
    for relative in payload:
        with (package/relative).open('rb') as handle: digest=hashlib.file_digest(handle,'sha256').hexdigest()
        entries.append(f'{digest}  {relative}')
    (package/'SHA256SUMS').write_text('\n'.join(entries)+'\n')
    architecture_label='-'.join(record['platform'].split('/')[-1] for record in records)
    archive=output/f'data-gateway-{version}-linux-{architecture_label}.tar.gz'
    with tarfile.open(archive,'w:gz') as tar:
        for relative in [*payload,Path('SHA256SUMS')]:
            tar.add(package/relative,arcname=str(Path(package.name)/relative),recursive=False)
    print(json.dumps({'package':str(archive),'platforms':[r['platform'] for r in records]},ensure_ascii=False))


if __name__=='__main__':main()
