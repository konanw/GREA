import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

from grea.application import dispatch
from grea.features.server.server_go_project import generate


@unittest.skipIf(shutil.which('go') is None, 'needs the Go toolchain')
class ServerGoScaffold(unittest.TestCase):
    def test_scaffold_uses_the_framework_and_passes_its_scenario(self):
        with tempfile.TemporaryDirectory() as td:
            root = Path(td) / 'new'
            r = generate(root, game='sample', module='example.invalid/sample')
            self.assertEqual(r['options']['profiles'], ['local', 'single', 'distributed'])
            self.assertTrue((root / 'cmd/server/main.go').is_file())
            self.assertTrue((root / 'third_party/grea-server/command/pipeline.go').is_file())
            self.assertTrue((root / 'grea-server.lock.json').is_file())
            self.assertIn('replace grea.dev/server => ./third_party/grea-server', (root / 'go.mod').read_text())
            self.assertNotIn('__GAME__', (root / 'internal/game/module_test.go').read_text())
            self.assertFalse((root / '.local').exists())
            env = dict(os.environ, GOFLAGS='-mod=readonly', GOPROXY='off', GOTOOLCHAIN='local', GOWORK='off')
            test = subprocess.run(['go', 'test', './...'], cwd=root, env=env, capture_output=True, text=True, timeout=600)
            self.assertEqual(test.returncode, 0, test.stdout + test.stderr)
            with self.assertRaises(ValueError):
                generate(root)

    def test_backend_plan_cannot_use_only_identity_for_execution(self):
        r = dispatch('plan_workflow', dict(mode='recover', target_engine='none', backend='go'))
        self.assertEqual(r['status'], 'ok', r)
        self.assertTrue({'rules', 'runtime', 'identity'} <= set(r['result']['required_dimensions']))
