import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class DeployScriptTests(unittest.TestCase):
    def setup_bundle(self,root):
        for name in ['gateway.sh','.env.example']:
            shutil.copyfile(Path('deploy')/name,root/name)
        (root/'image-ref.txt').write_text('gateway:release\n')
        fake=root/'bin';fake.mkdir()
        (fake/'docker').write_text('#!/bin/sh\nif [ "$1" = info ]; then echo aarch64;fi\nexit 0\n')
        (fake/'docker').chmod(0o755)
        return dict(os.environ,PATH=str(fake)+os.pathsep+os.environ['PATH'])

    def run_script(self,root,env,*args):
        return subprocess.run(['sh',str(root/'gateway.sh'),*args],cwd=root,env=env,text=True,capture_output=True)

    def test_switch_backend_preserves_token_and_uses_separate_state(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);env=self.setup_bundle(root)
            snapshot=root/'snapshot with space';snapshot.mkdir()
            for n in ['metadata.sqlite','data.sqlite']:(snapshot/n).touch()
            r=self.run_script(root,env,'configure','--backend','sqlite','--sqlite-dir',str(snapshot),'--public-host','127.0.0.1','--port','18002','--project-name','isolated')
            self.assertEqual(r.returncode,0,r.stderr)
            first=(root/'.env').read_text();token=next(x for x in first.splitlines() if x.startswith('DATA_GATEWAY_TOKEN='))
            management=next((x for x in first.splitlines() if x.startswith('DATA_GATEWAY_MANAGEMENT_TOKEN=')),None)
            self.assertIsNotNone(management)
            self.assertGreater(len(management.split('=',1)[1]),32)
            self.assertNotEqual(token.split('=',1)[1],management.split('=',1)[1])
            self.assertIn('DATA_GATEWAY_STATE_VOLUME=isolated-sqlite-state',first)
            self.assertIn('DATA_GATEWAY_MODEL_VOLUME=isolated-models', first)
            connection=root/'private.json';connection.write_text(json.dumps({'user':'u','password':'secret','server':'db','port':5236}))
            r=self.run_script(root,env,'configure','--backend','dameng','--dameng-config',str(connection))
            self.assertEqual(r.returncode,0,r.stderr)
            second=(root/'.env').read_text()
            self.assertIn(token,second);self.assertIn('DATA_GATEWAY_STATE_VOLUME=isolated-dameng-state',second)
            self.assertIn(management,second)
            self.assertNotIn(management.split('=',1)[1],r.stdout+r.stderr)
            self.assertIn('DATA_GATEWAY_MODEL_VOLUME=isolated-models', second)
            self.assertEqual((root/'.env').stat().st_mode&0o777,0o600)
            self.assertEqual((root/'secrets').stat().st_mode&0o777,0o700)
            self.assertNotIn('secret',r.stdout+r.stderr)

    def test_missing_snapshot_rejected_before_docker_service_launch(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);env=self.setup_bundle(root)
            r=self.run_script(root,env,'start','--backend','sqlite','--sqlite-dir',str(root/'missing'),'--public-host','127.0.0.1')
            self.assertNotEqual(r.returncode,0)
            self.assertIn('complete metadata.sqlite/data.sqlite',r.stderr)
            self.assertFalse((root/'missing').exists())

    def test_install_updates_image_and_architecture_but_preserves_existing_secrets(self):
        import hashlib
        with tempfile.TemporaryDirectory() as d:
            root=Path(d);env=self.setup_bundle(root)
            shutil.copyfile('deploy/install.sh',root/'install.sh');(root/'gateway.sh').chmod(0o755)
            configs=root/'config/business';configs.mkdir(parents=True)
            for n in ['gateway.json','gateway.sqlite.json','gateway.dameng.json','scan.json','dameng-connection.example.json']:
                (root/'config'/n).write_text('{}')
            for n in ['model-selection.json','model-demo.json']:(configs/n).write_text('{}')
            private=root/'config/private-user.json';private.write_text('{"private":true}');private.chmod(0o600)
            image=root/'images/data-gateway-linux-arm64.tar';image.parent.mkdir();image.write_bytes(b'fake offline image')
            (root/'source-fingerprint.txt').write_text('f'*64+'\n')
            sums=[]
            for p in [image,root/'image-ref.txt',root/'source-fingerprint.txt']:
                sums.append(hashlib.sha256(p.read_bytes()).hexdigest()+'  '+str(p.relative_to(root)))
            (root/'SHA256SUMS').write_text('\n'.join(sums)+'\n')
            (root/'.env').write_text('DATA_GATEWAY_IMAGE=old\nDATA_GATEWAY_TOKEN=retain-this-token\nDATA_GATEWAY_BACKEND=sqlite\nDEEPSEEK_API_KEY=retain-key\n')
            docker=root/'bin/docker'
            docker.write_text('#!/bin/sh\ncase "$1 $2" in "info --format") echo aarch64;; "image inspect") case "$4" in *Architecture*) echo arm64;; *) printf "%064d\\n" 0 | tr 0 f;; esac;; esac\nexit 0\n')
            r=subprocess.run(['sh',str(root/'install.sh'),'--public-host','127.0.0.1'],env=env,cwd=root,text=True,capture_output=True)
            self.assertEqual(r.returncode,0,r.stderr)
            configured=(root/'.env').read_text()
            self.assertIn('DATA_GATEWAY_IMAGE=gateway:release-arm64',configured)
            self.assertIn('DATA_GATEWAY_PLATFORM=linux/arm64',configured)
            self.assertIn('DATA_GATEWAY_TOKEN=retain-this-token',configured)
            self.assertIn('DEEPSEEK_API_KEY=retain-key',configured)
            self.assertNotIn('retain-this-token',r.stdout+r.stderr)
            self.assertEqual(private.stat().st_mode&0o777,0o600)
