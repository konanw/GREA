import importlib.util
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location('public_tree', ROOT / 'scripts/audit_public_tree.py')
public_tree = importlib.util.module_from_spec(spec)
spec.loader.exec_module(public_tree)


class PublicTreeTests(unittest.TestCase):
    def test_rejects_private_material_without_echoing_values(self):
        token = 'gh' + 'p_' + 'a' * 36
        findings = public_tree.inspect('config.txt', token.encode())
        self.assertTrue(any(x['code'] == 'access_token' for x in findings))
        self.assertNotIn(token, repr(findings))
        self.assertTrue(public_tree.inspect('.private/notes.txt', b'private'))
        self.assertTrue(public_tree.inspect('bundle.dll', b'\0data'))
        self.assertTrue(public_tree.inspect('linked.txt', b'outside', '120000'))

    def test_only_pinned_self_made_pictures_are_accepted(self):
        self.assertTrue(public_tree.SELF_MADE_IMAGES)
        for name in public_tree.SELF_MADE_IMAGES:
            with self.subTest(name=name):
                data = (ROOT / name).read_bytes()
                self.assertEqual(public_tree.inspect(name, data), [])
                self.assertTrue(public_tree.inspect(name, data + b'\0'))
                self.assertTrue(public_tree.inspect('docs/images/other.png', data))

    def test_names_on_the_local_list_are_found_in_files_paths_and_messages(self):
        # The list itself is private: CI and contributors have none, and no finding repeats a name.
        with tempfile.TemporaryDirectory() as tmp, patch.dict('os.environ'):
            root = Path(tmp) / 'main'
            def git(*args, at=root):
                subprocess.run(['git', '-C', str(at), '-c', 'user.name=t', '-c', 'user.email=t@example.com', *args], check=True, capture_output=True)
            os.environ.pop('GREA_PRIVATE_TERMS', None)
            root.mkdir()
            git('init', '-q')
            (root / '.gitignore').write_text('.private/\n')
            (root / 'notes.md').write_text('one\nabout 某个游戏 here\n', encoding='utf-8')
            git('add', '-A')
            result = public_tree.audit(root)
            self.assertEqual((result['ok'], result['privateTerms']), (True, 'no_list'))
            (root / '.private').mkdir()
            (root / '.private/private-terms.txt').write_text('# comment\n某个游戏\nSecretGame\n', encoding='utf-8')
            result = public_tree.audit(root)
            self.assertEqual(result['findings'], [{'file': 'notes.md', 'code': 'private_name', 'line': 2}])
            self.assertNotIn('某个游戏', repr(result))
            (root / 'notes.md').write_text('a Unity game\n')
            git('add', '-A')
            git('commit', '-qm', 'Try it on secretgame')
            [found] = public_tree.audit(root)['findings']
            self.assertEqual((found['code'], len(found['commit'])), ('private_name', 12))
            git('commit', '-q', '--amend', '-m', 'Try it on a Unity game')
            self.assertTrue(public_tree.audit(root)['ok'])
            # A linked worktree uses the list of the main checkout.
            tree = Path(tmp) / 'linked'
            git('worktree', 'add', '-q', str(tree))
            (tree / 'SecretGame.txt').write_text('x')
            git('add', '-A', at=tree)
            result = public_tree.audit(tree)
            self.assertEqual(([row['code'] for row in result['findings']], result['privateTerms']), (['private_name'], 'checked'))
            self.assertNotIn('SecretGame', repr(result))

    def test_scans_staged_bytes_not_worktree_or_ignored_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            def git(*args):
                subprocess.run(['git', '-C', tmp, *args], check=True, capture_output=True)
            git('init', '-q')
            (root / 'safe.txt').write_text('safe')
            git('add', 'safe.txt')
            (root / 'safe.txt').write_text('gh' + 'p_' + 'b' * 36)
            (root / '.env').write_text('not part of the index')
            self.assertTrue(public_tree.audit(root)['ok'])
            git('add', 'safe.txt')
            self.assertFalse(public_tree.audit(root)['ok'])

    def test_third_party_notice_names_server_dependencies(self):
        notice = (ROOT / 'THIRD_PARTY.md').read_text(encoding='utf-8')
        gomod = (ROOT / 'tools/server-go/framework/go.mod').read_text(encoding='utf-8')
        direct = [line.split()[0] for line in gomod.splitlines()
                  if line.startswith('\t') and '// indirect' not in line and len(line.split()) == 2]
        self.assertTrue(direct)
        self.assertEqual([m for m in direct if m not in notice], [])
        lock = json.loads((ROOT / 'providers.lock.json').read_text(encoding='utf-8'))
        nuget = [p for p in lock['providers'] if 'nuget.org' in json.dumps(p.get('artifacts', {}))]
        self.assertTrue(nuget)
        for p in nuget:
            self.assertTrue(p.get('license'), p['tool_id'])
            self.assertIn(p['upstream'].rstrip('/').split('/')[-2] + ' ' + p['version'], notice)

    def test_safe_documentation_and_loopback(self):
        self.assertEqual(public_tree.inspect('README.md', b'https://github.com/example/tool 127.0.0.1:5000 Python 3.10.2'), [])


if __name__ == '__main__':
    unittest.main()
