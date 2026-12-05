import tempfile
import unittest
from pathlib import Path
from scripts.build_container_package import payload_paths


class ContainerPackageTests(unittest.TestCase):
    def test_existing_runtime_env_and_unselected_images_are_not_packaged(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);(root/'.env').write_text('DATA_GATEWAY_TOKEN=private')
            records=[{'archive':'images/data-gateway-linux-amd64.tar'}]
            names=[str(p) for p in payload_paths(root,records)]
            self.assertNotIn('.env',names)
            self.assertNotIn('images/data-gateway-linux-arm64.tar',names)
            self.assertIn('.env.example',names)
            self.assertIn('images/data-gateway-linux-amd64.tar',names)
            self.assertIn('config/gateway.json',names)
            self.assertIn('config/gateway.sqlite.json',names)
            self.assertIn('compose.sqlite.yaml',names)
            self.assertFalse(any(name.endswith('.sqlite') for name in names))

    def test_source_payload_carries_checked_build_inputs(self):
        import hashlib
        import json
        from scripts.build_container_package import stage_source

        with tempfile.TemporaryDirectory() as directory:
            package = Path(directory)
            source = package / 'source'
            manifest = stage_source(source)
            self.assertEqual(manifest, json.loads((source / 'release.json').read_text()))
            paths = {p.as_posix() for p in payload_paths(package, [])}
            self.assertIn('source/release.json', paths)
            self.assertIn('src/data_gateway/server.py', manifest['files_sha256'])
            for path, digest in manifest['files_sha256'].items():
                self.assertIn('source/' + path, paths)
                self.assertEqual(hashlib.sha256((source / path).read_bytes()).hexdigest(), digest)
