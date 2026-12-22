"""Portable plugins must not depend on the checkout or trust archive paths."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch
import zipfile

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'scripts'))


class PluginBundleTests(unittest.TestCase):
    def source_fixture(self):
        # Works both in a checkout and in a Git-free source release extraction.
        names = ['LICENSE','registry.json','launch.py','launch_tool.py','src/grea/cli.py','src/grea/mcp_server.py',
                 'plugin/version.json','plugin/.codex-plugin/plugin.json','plugin/.claude-plugin/plugin.json',
                 'plugin/.mcp.json',
                 'plugin/skills/grea/references/工具调用与证据契约.md','schemas/operations.json','schemas/unity-project.schema.json']
        for directory in ['tools/unity/framework/packages','tests/unity/reference-project']:
            names.append(next(p.relative_to(ROOT).as_posix() for p in (ROOT/directory).rglob('*') if p.is_file()))
        names.extend(p.relative_to(ROOT).as_posix() for p in (ROOT/'plugin/assets').rglob('*') if p.is_file())
        return {name:((ROOT/name).read_bytes(), 0o100755 if (ROOT/name).stat().st_mode & 0o111 else 0o100644) for name in names}

    def module(self):
        self.assertTrue((ROOT / 'scripts/plugin_bundle.py').is_file(),
                        'Portable plugin builder has not been implemented')
        import plugin_bundle
        return plugin_bundle

    def test_failed_acceptance_preserves_a_nonpassing_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp);archive=root/'invalid.zip';archive.write_bytes(b'not a zip')
            report=root/'failure.json'
            result=subprocess.run([sys.executable,str(ROOT/'scripts/verify_plugin.py'),'--bundle',str(archive),'--report',str(report)],capture_output=True,text=True)
            self.assertNotEqual(result.returncode,0)
            value=json.loads(report.read_text(encoding='utf-8'))
            self.assertEqual(value['status'],'fail');self.assertTrue(value['error']['message'])
            self.assertEqual(value['archive_sha256'],hashlib.sha256(archive.read_bytes()).hexdigest())

    def test_bundle_reproducibility_permissions_and_tamper(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tree = root/'grea'; tree.mkdir()
            (tree/'entry').write_bytes(b'#!/bin/sh\nexit 0\n')
            (tree/'entry').chmod(0o755)
            (tree/'中文.json').write_text('{}')
            manifest = {'schemaVersion':1, 'files':module.inventory(tree)}
            (tree/'plugin-manifest.json').write_text(json.dumps(manifest))
            module.write_archive(tree, root/'a.zip', 1760000000)
            module.write_archive(tree, root/'b.zip', 1760000000)
            self.assertEqual((root/'a.zip').read_bytes(), (root/'b.zip').read_bytes())
            module.verify_archive(root/'a.zip', root/'moved path')
            if os.name!='nt':self.assertTrue((root/'moved path/grea/entry').stat().st_mode & 0o111)
            with zipfile.ZipFile(root/'a.zip', 'a') as archive:
                archive.writestr('grea/unlisted', b'tampered')
            with self.assertRaises(ValueError):
                module.verify_archive(root/'a.zip', root/'unsafe')
            self.assertFalse((root/'unsafe').exists())

    def test_clean_source_rejects_dirty_preview_records_actual_bytes(self):
        module = self.module()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                return subprocess.check_output(['git','-C',str(root),*args], stderr=subprocess.PIPE)
            git('init','-q'); git('config','user.name','Fixture'); git('config','user.email','fixture@example.com')
            (root/'LICENSE').write_text('original')
            (root/'.gitignore').write_text('.private/\n')
            git('add','.'); git('-c','commit.gpgsign=false','commit','-qm','fixture')
            (root/'LICENSE').write_text('preview')
            (root/'new.py').write_text('value = 1\n')
            (root/'.private').mkdir(); (root/'.private/secret').write_text('excluded')
            with self.assertRaises(ValueError): module.read_source(root)
            files, identity = module.read_source(root, worktree=True)
            self.assertEqual(files['LICENSE'][0], b'preview')
            self.assertIn('new.py', files)
            self.assertFalse(any('.private' in name for name in files))
            self.assertTrue(identity['source_dirty'])
            self.assertEqual(len(identity['source_tree_sha256']), 64)

    def test_client_manifests_and_launchers_are_bundled(self):
        self.module()
        for name in ['plugin/.mcp.json','providers.lock.json']:
            self.assertTrue((ROOT/name).is_file(), name)
        codex=json.loads((ROOT/'plugin/.codex-plugin/plugin.json').read_text())
        claude=json.loads((ROOT/'plugin/.claude-plugin/plugin.json').read_text())
        self.assertEqual(codex['mcpServers'], './.mcp.json')
        self.assertIn('${CLAUDE_PLUGIN_ROOT}', ' '.join(claude['mcpServers']['grea']['args']))
        server=json.loads((ROOT/'plugin/.mcp.json').read_text())['mcpServers']['grea']
        self.assertEqual(server['cwd'], '.')
        from plugin_targets import client_launch
        self.assertEqual(server, client_launch('codex'))
        # The client must outwait the longest budget run_tool accepts, or it cancels a run that is still allowed.
        from grea.contracts import CONTRACTS
        budget=CONTRACTS['run_tool'][1]['properties']['timeout_seconds']['maximum']
        self.assertGreater(server['tool_timeout_sec'], budget)

    def test_private_source_install_and_first_launch_keep_only_the_pinned_commit(self):
        spec = importlib.util.spec_from_file_location('grea_bootstrap', ROOT/'launch.py')
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as directory:
            base = Path(directory).resolve()
            checkout = base / 'private checkout'
            checkout.mkdir()
            def git(*args):
                return subprocess.check_output(['git', '-C', checkout, *args], text=True).strip()
            git('init', '-q')
            (checkout/'file').write_text('committed')
            git('add', 'file')
            git('-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.com',
                '-c', 'commit.gpgsign=false', 'commit', '-qm', 'fixture')
            revision = git('rev-parse', 'HEAD')
            manifest = dict(source_kind='commit', source_revision=revision)
            (checkout/'file').write_text('unpublished')
            (checkout/'untracked').touch()
            with patch.dict(os.environ, GREA_OFFLINE='1', GREA_RUNTIME_SOURCE=str(checkout)):
                with patch.object(launcher, 'ROOT', checkout), patch.object(sys, 'argv', ['launch.py', 'install']):
                    self.assertEqual(launcher.source_root(None, base/'from install'), checkout)
                launcher.source_root(manifest, base/'from bundle')
            checkout.rename(base/'moved checkout')
            with patch.dict(os.environ, GREA_OFFLINE='1', GREA_RUNTIME_SOURCE=''):
                for cache in (base/'from install', base/'from bundle'):
                    snapshot = launcher.source_root(manifest, cache)
                    self.assertEqual((snapshot/'file').read_text(), 'committed')
                    self.assertFalse((snapshot/'untracked').exists())
                with self.assertRaisesRegex(ValueError, 'GREA_RUNTIME_SOURCE'):
                    launcher.source_root(manifest, base/'empty cache')

    def test_product_resource_closure_and_manifest_paths(self):
        self.assertTrue((ROOT/'scripts/build_plugin.py').is_file(), 'Complete plugin assembly is missing')
        import build_plugin
        files = self.source_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp)/'grea'
            build_plugin.write_product(files, tree)
            for name in ['registry.json','launch.py','launch_tool.py','src/grea/mcp_server.py',
                         'schemas/unity-project.schema.json','plugin/skills/grea/references/工具调用与证据契约.md',
                         'tools/unity/framework/packages','tests/unity/reference-project']:
                self.assertTrue((tree/name).exists(), name)
            for client in ('.codex-plugin', '.claude-plugin'):
                manifest=json.loads((tree/client/'plugin.json').read_text())
                self.assertEqual(manifest['skills'], './plugin/skills/')
            self.assertEqual(json.loads((tree/'.agents/plugins/marketplace.json').read_text())['plugins'][0]['source']['path'], './')
            self.assertEqual(json.loads((tree/'.claude-plugin/marketplace.json').read_text())['plugins'][0]['source'], './')
            self.assertFalse((tree/'.venv').exists())
            self.assertFalse((tree/'.private').exists())

    def test_bundled_plugin_uses_its_own_root_even_with_a_stale_source_override(self):
        spec = importlib.util.spec_from_file_location('grea_bootstrap', ROOT/'launch.py')
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)/'installed plugin'
            with patch.object(launcher, 'ROOT', root), patch.dict(os.environ, GREA_RUNTIME_SOURCE='missing'), \
                    patch.object(launcher, 'cache_source', side_effect=AssertionError('Unexpected Git access')):
                for kind in ('worktree-preview', 'commit'):
                    manifest = {'source_kind': kind, 'runtime': 'bundled'}
                    self.assertEqual(launcher.source_root(manifest, root/'empty cache'), root)

    def test_plugin_environment_decodes_astc_and_is_rebuilt_when_its_extras_change(self):
        import hashlib
        spec = importlib.util.spec_from_file_location('grea_bootstrap', ROOT/'launch.py')
        launcher = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(launcher)
        calls = []
        with tempfile.TemporaryDirectory() as directory:
            root, home = Path(directory).resolve()/'plugin', Path(directory).resolve()/'home'
            (root/'src/grea/features/system').mkdir(parents=True)
            (root/'src/grea/features/system/commands.py').touch()
            (root/'plugin-manifest.json').write_text('{"runtime": "bundled"}')
            (root/'uv.lock').write_bytes(b'lock')
            earlier = home/'environments'/hashlib.sha256(b'lock').hexdigest()[:24]
            (earlier/'bin').mkdir(parents=True)
            (earlier/'bin/python').touch()
            (earlier/'.grea-ready').touch()
            def provision(argv, env, **_):
                calls.append(argv)
                Path(env['UV_PROJECT_ENVIRONMENT']).mkdir(parents=True)
            with patch.object(launcher, 'ROOT', root), patch.dict(os.environ, GREA_TOOLS_HOME=str(home)), \
                    patch.object(sys, 'argv', ['launch.py', '--version']), patch.object(launcher.shutil, 'which', return_value='uv'), \
                    patch.object(launcher.subprocess, 'run', side_effect=provision), \
                    patch.object(launcher.subprocess, 'call', return_value=0), patch.object(launcher.os, 'execve'):
                launcher.main()
        # An environment made before the decoder was included must not be reused.
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][calls[0].index('--extra')+1], 'astc')

    def test_verifier_resolves_both_client_paths_without_checkout(self):
        self.assertTrue((ROOT/'scripts/verify_plugin.py').is_file(), 'Clean installation verifier is missing')
        import verify_plugin
        import build_plugin
        files = self.source_fixture()
        with tempfile.TemporaryDirectory() as tmp:
            tree=Path(tmp).resolve()/'moved 插件'
            build_plugin.write_product(files, tree)
            commands=[verify_plugin.client_command(tree, client)[0] for client in ['codex','claude']]
            self.assertEqual(commands[0], commands[1])
            self.assertEqual(commands[0][-2:], [str(tree/'launch.py'), 'mcp'])
            self.assertEqual(commands[0][0], 'uv')

    def test_verifier_reports_what_a_failed_launcher_said(self):
        import verify_plugin
        said = "import sys; print('out'); print('the reason', file=sys.stderr); sys.exit(int(sys.argv[1]))"
        with patch.object(sys, 'stderr', io.StringIO()) as errors:
            self.assertEqual(verify_plugin.launcher_output([sys.executable, '-c', said, '0']).strip(), b'out')
            with self.assertRaisesRegex(Exception, 'exited with 2: the reason'):
                verify_plugin.launcher_output([sys.executable, '-c', said, '2'])
        self.assertEqual(errors.getvalue().count('the reason'), 2)
