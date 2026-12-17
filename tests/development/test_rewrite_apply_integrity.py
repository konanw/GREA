"""rewrite-apply writes exactly one integration commit, previews and backs up the asset edits it causes, and the
structured merge never lets one side's record silently replace the other's field edits."""
import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path, PurePosixPath, PureWindowsPath
from types import SimpleNamespace
from unittest import mock

from grea.development.rewrite import merge, scheduler, serialized_types
from grea.development.rewrite.merge import MISSING, Unmergeable, merge_documents, merge_values

GIT = ['-c', 'user.name=t', '-c', 'user.email=t@localhost', '-c', 'commit.gpgsign=false', '-c', 'core.autocrlf=false']


def git(repo, *args):
    return subprocess.run(['git', '-C', str(repo), *GIT, *args], capture_output=True, text=True, check=True).stdout.strip()


def write(root, files):
    for rel, text in files.items():
        path = Path(root, rel)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8')


class RecordMergeTests(unittest.TestCase):
    def files(self, **record):
        return dict(files=[dict(path='p', **record)])

    def test_field_edits_on_one_path_record_both_survive(self):
        base, ours, theirs = self.files(a=1, b=1), self.files(a=2, b=1), self.files(a=1, b=2)
        self.assertEqual(merge_values(base, ours, theirs), self.files(a=2, b=2))
        self.assertEqual(merge_values(base, theirs, ours), self.files(a=2, b=2))

    def test_same_field_edited_differently_is_a_conflict_with_its_location(self):
        with self.assertRaises(Unmergeable) as raised:
            merge_values(self.files(a=1, b=1), self.files(a=2, b=1), self.files(a=3, b=1))
        self.assertIn('[p].a', str(raised.exception))

    def test_removed_record_edited_on_the_other_side_is_a_conflict(self):
        base, removed, edited = self.files(a=1, b=1), dict(files=[]), self.files(a=1, b=2)
        for ours, theirs in ((removed, edited), (edited, removed)):
            with self.assertRaises(Unmergeable):
                merge_values(base, ours, theirs)
        self.assertEqual(merge_values(base, removed, base), removed)

    def test_null_is_a_value_not_an_absence(self):
        self.assertEqual(merge_values(dict(a=1), dict(a=None), dict(a=1)), dict(a=None))
        self.assertEqual(merge_values(dict(a=1), dict(a=1), dict()), dict())
        with self.assertRaises(Unmergeable):
            merge_values(dict(a=1), dict(a=None), dict())
        self.assertIs(merge_values(MISSING, MISSING, MISSING), MISSING)

    def test_duplicate_paths_in_one_list_are_refused(self):
        twice = dict(files=[dict(path='p', a=1), dict(path='p', a=2)])
        with self.assertRaises(Unmergeable):
            merge_values(self.files(a=1), twice, self.files(a=3))

    def test_plain_lists_keep_set_semantics(self):
        self.assertEqual(merge_values(dict(r=['x']), dict(r=['x', 'y']), dict(r=['z'])), dict(r=['y', 'z']))


class ApplyIntegrityTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.run_dir, self.project = self.root / 'run', self.root / 'project'
        self.integration = self.run_dir / 'integration'
        self.integration.mkdir(parents=True)
        git(self.integration, 'init', '-q')

    def commit(self, files, removed=()):
        write(self.integration, files)
        for rel in removed:
            (self.integration / rel).unlink()
        git(self.integration, 'add', '-A')
        git(self.integration, 'commit', '-q', '-m', 'c')
        return git(self.integration, 'rev-parse', 'HEAD')

    def start(self, files):
        base = self.commit(files)
        shutil.copytree(self.integration, self.project, ignore=shutil.ignore_patterns('.git'))
        (self.run_dir / 'plan.json').write_text(json.dumps(dict(project=str(self.project), baseCommit=base)))
        (self.run_dir / 'state.json').write_text('{}')
        return base

    def test_writes_the_commit_fixed_at_start_not_the_working_tree(self):
        odd = 'Assets/中文 目录/a b.txt'
        self.start({'go.mod': 'module t\n', 'Assets/keep.txt': 'base\n', odd: 'old\n', 'Assets/gone.txt': 'x\n'})
        target = self.commit({'Assets/keep.txt': 'committed\n', odd: 'new\n'}, removed=['Assets/gone.txt'])
        # A scheduler half way through the next merge leaves uncommitted bytes in the integration copy.
        (self.integration / 'Assets/keep.txt').write_text('uncommitted merge in progress\n')
        preview = merge.apply(self.run_dir, self.project, dry_run=True)
        self.assertEqual((preview['appliedCommit'], preview['counts']), (target, dict(A=0, M=2, D=1, serializedOnly=0)))
        applied = merge.apply(self.run_dir, self.project)
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertEqual((self.project / 'Assets/keep.txt').read_text(), 'committed\n')
        self.assertEqual((self.project / odd).read_text(), 'new\n')
        self.assertFalse((self.project / 'Assets/gone.txt').exists())
        self.assertEqual(Path(applied['backup'], odd).read_text(), 'old\n')
        state = json.loads((self.run_dir / 'state.json').read_text())
        self.assertEqual((state['appliedCommit'], applied['appliedCommit']), (target, target))
        self.assertEqual(merge.apply(self.run_dir, self.project)['changes'], 0)

    @unittest.skipUnless(os.name == 'posix', 'Tabs in filenames require POSIX')
    def test_git_paths_with_tabs_are_preserved_on_apply(self):
        path = 'Assets/中文 目录/a\tb.txt'
        self.start({'go.mod': 'module t\n', path: 'old\n'})
        self.commit({path: 'new\n'})
        applied = merge.apply(self.run_dir, self.project)
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertEqual((self.project / path).read_text(), 'new\n')
        self.assertEqual(Path(applied['backup'], path).read_text(), 'old\n')

    def test_asset_edits_caused_by_moved_types_are_previewed_backed_up_and_recorded(self):
        prefab = 'Assets/Ui/Hud.prefab'
        reference = '  type: {class: Gauge, ns: Game, asm: Game.Old}\n'
        self.start({'Assets/Old/Game.Old.asmdef': json.dumps(dict(name='Game.Old')),
                    'Assets/New/Game.New.asmdef': json.dumps(dict(name='Game.New')),
                    'Assets/New/Game.New.asmdef.meta': 'fileFormatVersion: 2\nguid: ' + 'a' * 32 + '\n',
                    'Assets/Old/Gauge.cs': 'namespace Game { class Gauge {} }\n', prefab: reference})
        self.commit({'Assets/New/Gauge.cs': 'namespace Game { class Gauge {} }\n'}, removed=['Assets/Old/Gauge.cs'])
        preview = merge.apply(self.run_dir, self.project, dry_run=True)
        self.assertEqual([e['path'] for e in preview['serializedTypes']['edits']], [prefab])
        self.assertEqual((self.project / prefab).read_text(), reference)
        applied = merge.apply(self.run_dir, self.project, expect_plan=preview['planSha256'])
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertIn('asm: Game.New}', (self.project / prefab).read_text())
        self.assertEqual(Path(applied['backup'], prefab).read_text(), reference)
        self.assertEqual(applied['serializedTypes']['edits'], preview['serializedTypes']['edits'])

    def test_asmref_guid_resolves_to_the_definition_name(self):
        project = self.root / 'unity'
        write(project, {'Assets/Core/Core.asmdef': json.dumps(dict(name='Game.Core')),
                        'Assets/Core/Core.asmdef.meta': 'guid: ' + 'b' * 32 + '\n',
                        'Assets/Extra/Extra.asmref': json.dumps(dict(reference='GUID:' + 'b' * 32)),
                        'Assets/Extra/Thing.cs': 'namespace G { class Thing {} }\n',
                        'Assets/Lost/Lost.asmref': json.dumps(dict(reference='GUID:' + 'c' * 32)),
                        'Assets/Lost/Gone.cs': 'namespace G { class Gone {} }\n',
                        'Assets/x.asset': '  type: {class: Thing, ns: G, asm: Assembly-CSharp}\n'
                                          '  type: {class: Gone, ns: G, asm: Assembly-CSharp}\n'})
        content_dir = self.root / 'staged'
        content_dir.mkdir()
        planned = serialized_types.plan(project, content_dir=content_dir)
        self.assertEqual(serialized_types.declared_types(project)[('G', 'Thing')], {'Game.Core'})
        self.assertEqual(planned['moves'], {'G.Thing': ['Assembly-CSharp', 'Game.Core']})
        self.assertIn('G.Gone', planned['unresolved'])
        staged = content_dir / planned['edits'][0]['after']
        self.assertIn(b'class: Gone, ns: G, asm: Assembly-CSharp', staged.read_bytes())


class StructuredConflictTests(unittest.TestCase):
    def test_shortcuts_still_refuse_duplicate_paths(self):
        base = dict(files=[dict(path='p', a=1)])
        twice = dict(files=[dict(path='p', a=1), dict(path='p', a=2)])
        with self.assertRaises(Unmergeable):
            merge_documents(base, twice, base)

    def test_different_additions_under_one_key_conflict(self):
        with self.assertRaises(Unmergeable):
            merge_values(dict(files=[]), dict(files=[dict(path='p', guid='g')]), dict(files=[dict(path='p', owner='o')]))
        with self.assertRaises(Unmergeable):
            merge_values(dict(), dict(x=dict(a=1)), dict(x=dict(b=2)))
        self.assertEqual(merge_values(dict(), dict(x=1), dict(x=1)), dict(x=1))

    def test_json_type_changes_are_not_equal_values(self):
        with self.assertRaises(Unmergeable):
            merge_values(dict(a=1), dict(a=True), dict(a=2))
        self.assertIs(merge_values(dict(a=1), dict(a=True), dict(a=1))['a'], True)


class SchedulerConflictGateTests(unittest.TestCase):
    """A structured conflict reaches 'merged' only when the item's version is merged in or a note explains it."""
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.integration, self.work = self.root / 'run/integration', self.root / 'work'
        self.integration.mkdir(parents=True)
        git(self.integration, 'init', '-q')
        write(self.integration, {'manifest.json': json.dumps(dict(files=[dict(path='p', a=1, b=1)]), indent=2) + '\n'})
        git(self.integration, 'add', '-A'); git(self.integration, 'commit', '-q', '-m', 'base')
        subprocess.run(['git', *GIT, 'clone', '-q', str(self.integration), str(self.work)], check=True)
        # The integration copy and the item edit the same field differently.
        write(self.integration, {'manifest.json': json.dumps(dict(files=[dict(path='p', a=2, b=1)]), indent=2) + '\n'})
        git(self.integration, 'commit', '-qam', 'ours')
        write(self.work, {'manifest.json': json.dumps(dict(files=[dict(path='p', a=3, b=1)]), indent=2) + '\n'})
        self.updates = {}
        (self.root / 'run/items/I1').mkdir(parents=True)
        self.run_ = SimpleNamespace(path=self.root / 'run', state=dict(items={'I1': {}}, merged=[]), lock=threading.RLock(),
                                    settings=dict(reworkLimit=0, agent='fake', timeoutMinutes=1, idleMinutes=1),
                                    item_dir=lambda i: self.root / 'run/items' / i,
                                    update=lambda i, **v: self.updates.setdefault(i, {}).update(v))

    def integrate(self, agent):
        item = dict(id='I1')
        with mock.patch.object(scheduler, 'latest', return_value=(self.run_, item)), \
             mock.patch.object(scheduler, 'template', return_value='prompt'), \
             mock.patch.object(scheduler, 'merge_problems', return_value=[]), \
             mock.patch.object(scheduler, 'settle_smoke'), mock.patch.object(scheduler, 'release_work'), \
             mock.patch.object(scheduler.agents, 'profile', return_value={}), \
             mock.patch.object(scheduler.agents, 'launch', side_effect=agent):
            scheduler.integrate(self.run_, item, self.work)
        return self.updates['I1']['status']

    def test_agent_that_exits_with_an_error_leaves_the_item_failed(self):
        status = self.integrate(lambda *a, **k: dict(usage={}, exitCode=7, reason=None))
        self.assertEqual(status, 'merge-failed')
        self.assertTrue(any('结构化冲突未解决' in f for f in self.updates['I1']['failures']))

    def test_agent_that_keeps_one_side_without_a_note_leaves_the_item_failed(self):
        self.assertEqual(self.integrate(lambda *a, **k: dict(usage={}, exitCode=0, reason=None)), 'merge-failed')

    def test_a_resolution_note_lets_the_chosen_value_merge(self):
        def agent(*a, **k):
            write(self.integration, {'manifest.json': json.dumps(dict(files=[dict(path='p', a=3, b=1)]), indent=2) + '\n',
                                     'GreaRewrite/.baseline/manifest.json.resolution.md': '本项取值 3 覆盖集成侧的 2。\n'})
            return dict(usage={}, exitCode=0, reason=None)
        self.assertEqual(self.integrate(agent), 'merged')

    def test_integration_deleting_a_file_the_item_edits_is_a_conflict(self):
        git(self.integration, 'rm', '-q', 'manifest.json'); git(self.integration, 'commit', '-qm', 'drop')
        failed = merge.merge_structured(self.work, self.integration, self.root)
        self.assertEqual([p for p, _ in failed], ['manifest.json'])


class ApplyTransactionTests(ApplyIntegrityTests):
    def test_git_folder_meta_paths_use_posix_semantics_on_either_host(self):
        existing = 'Assets/Existing.meta'
        added = 'Assets/Existing/New.meta'
        self.start({'go.mod': 'module t\n', existing: 'existing folder\n', 'Assets/Existing/base.txt': 'base\n'})
        (self.project / existing).unlink()
        self.commit({added: 'new folder\n', 'Assets/Existing/New/file.txt': 'new file\n'})

        for host in (PurePosixPath, PureWindowsPath):
            with self.subTest(host=host), mock.patch.object(
                merge, 'Path', side_effect=lambda value: Path(value) if Path(value).is_absolute() else host(value)
            ):
                preview = merge.apply(self.run_dir, self.project, dry_run=True)
                self.assertEqual({op['path'] for op in preview['operations']},
                                 {existing, added, 'Assets/Existing/New/file.txt'})
        applied = merge.apply(self.run_dir, self.project, expect_plan=preview['planSha256'])
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertEqual((self.project / existing).read_text(), 'existing folder\n')
        self.assertEqual((self.project / added).read_text(), 'new folder\n')

    def test_apply_streams_large_regular_file_identities_and_preserves_binary_bytes(self):
        rel = 'Assets/data.bin'
        base = b'a\0\n' * (400 * 1024)
        target = b'b\n\0' * (400 * 1024)
        (self.integration / 'Assets').mkdir()
        (self.integration / rel).write_bytes(base)
        self.start({'go.mod': 'module t\n'})
        (self.integration / rel).write_bytes(target)
        self.commit({})

        read_bytes = Path.read_bytes

        def reject_whole_file_read(path):
            if path.stat().st_size >= len(base):
                self.fail(f'apply read a large file into memory: {path}')
            return read_bytes(path)

        with mock.patch.object(Path, 'read_bytes', reject_whole_file_read):
            preview = merge.apply(self.run_dir, self.project, dry_run=True)
            applied = merge.apply(self.run_dir, self.project, expect_plan=preview['planSha256'])
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertEqual((self.project / rel).read_bytes(), target)
        self.assertEqual(Path(applied['backup'], rel).read_bytes(), base)

    def test_external_edit_after_planning_rolls_back_every_written_file(self):
        self.start({'go.mod': 'module t\n', 'Assets/a.txt': 'a0\n', 'Assets/b.txt': 'b0\n'})
        self.commit({'Assets/a.txt': 'a1\n', 'Assets/b.txt': 'b1\n'})
        real = merge._write
        def write_then_edit(path, op):
            real(path, op)
            if path.name == 'a.txt':
                (self.project / 'Assets/b.txt').write_text('edited by hand\n')
        with mock.patch.object(merge, '_write', side_effect=write_then_edit):
            result = merge.apply(self.run_dir, self.project)
        self.assertEqual((result['status'], result['path']), ('blocked', 'Assets/b.txt'))
        self.assertEqual((self.project / 'Assets/a.txt').read_text(), 'a0\n')
        self.assertEqual((self.project / 'Assets/b.txt').read_text(), 'edited by hand\n')
        self.assertNotIn('appliedCommit', json.loads((self.run_dir / 'state.json').read_text()))
        self.assertEqual(json.loads(Path(result['journal']).read_text())['status'], 'rolled-back')

    def test_failed_write_restores_files_and_removes_additions(self):
        self.start({'go.mod': 'module t\n', 'Assets/a.txt': 'a0\n'})
        self.commit({'Assets/a.txt': 'a1\n', 'Assets/new.txt': 'n\n', 'Assets/z.txt': 'z\n'})
        real = merge._write
        def fail_last(path, op):
            if path.name == 'z.txt':
                raise OSError(28, 'No space left on device', str(path))
            real(path, op)
        with mock.patch.object(merge, '_write', side_effect=fail_last):
            result = merge.apply(self.run_dir, self.project)
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual((self.project / 'Assets/a.txt').read_text(), 'a0\n')
        self.assertFalse((self.project / 'Assets/new.txt').exists())
        self.assertEqual(merge.apply(self.run_dir, self.project)['status'], 'ok')

    def test_readback_rolls_back_a_corrupted_staged_asset_and_discards_the_spool(self):
        asset = 'Assets/Data.prefab'
        reference = 'type: {class: Thing, ns: , asm: Assembly-CSharp}\n'
        self.start({'Assets/Thing.cs': 'class Thing {}', asset: reference})
        self.commit({'Assets/Core.asmdef': '{"name":"Core"}'})
        preview = merge.apply(self.run_dir, self.project, dry_run=True)
        real_write = merge._write
        staged = []

        def corrupt_asset(path, op):
            staged.append(op['source'])
            if op['path'] == asset:
                op['source'].write_bytes(b'corrupted staged content')
            real_write(path, op)

        with mock.patch.object(merge, '_write', side_effect=corrupt_asset):
            result = merge.apply(self.run_dir, self.project, expect_plan=preview['planSha256'])
        self.assertEqual(result['status'], 'blocked')
        self.assertEqual(result['reason'], 'written file does not read back as planned')
        self.assertEqual(result['path'], asset)
        self.assertEqual((self.project / asset).read_text(), reference)
        self.assertFalse((self.project / 'Assets/Core.asmdef').exists())
        self.assertEqual(json.loads((self.run_dir / 'state.json').read_text()), {})
        self.assertEqual(json.loads(Path(result['journal']).read_text())['status'], 'rolled-back')
        self.assertEqual(len(staged), 2)
        self.assertFalse(staged[0].parent.exists())

    def test_preview_hash_binds_the_apply(self):
        self.start({'go.mod': 'module t\n', 'Assets/a.txt': 'a0\n'})
        self.commit({'Assets/a.txt': 'a1\n'})
        preview = merge.apply(self.run_dir, self.project, dry_run=True)
        self.commit({'Assets/a.txt': 'a2\n'})
        refused = merge.apply(self.run_dir, self.project, expect_plan=preview['planSha256'])
        self.assertEqual(refused['status'], 'blocked')
        self.assertEqual((self.project / 'Assets/a.txt').read_text(), 'a0\n')
        again = merge.apply(self.run_dir, self.project, dry_run=True)
        self.assertEqual(merge.apply(self.run_dir, self.project, expect_plan=again['planSha256'])['status'], 'ok')

    @unittest.skipIf(os.name == 'nt', 'Windows files have no executable bit')
    def test_transactions_get_distinct_directories_and_modes_follow_the_commit(self):
        self.start({'go.mod': 'module t\n', 'tool.sh': 'echo\n'})
        os.chmod(self.integration / 'tool.sh', 0o755); git(self.integration, 'add', '-A'); git(self.integration, 'commit', '-qm', 'x')
        os.chmod(self.project / 'tool.sh', 0o755)
        state = json.loads((self.run_dir / 'state.json').read_text()); state['appliedCommit'] = git(self.integration, 'rev-parse', 'HEAD')
        (self.run_dir / 'state.json').write_text(json.dumps(state))
        os.chmod(self.integration / 'tool.sh', 0o644)
        first = self.commit({'tool.sh': 'echo 2\n'})
        applied = merge.apply(self.run_dir, self.project)
        self.assertEqual(applied['status'], 'ok', applied)
        self.assertFalse(os.stat(self.project / 'tool.sh').st_mode & 0o111)
        os.chmod(self.integration / 'tool.sh', 0o755)
        self.commit({})
        second = merge.apply(self.run_dir, self.project)
        self.assertEqual(second['status'], 'ok', second)
        self.assertTrue(os.stat(self.project / 'tool.sh').st_mode & 0o100)
        self.assertNotEqual(Path(applied['report']).parent, Path(second['report']).parent)

    def test_a_script_turned_into_a_link_no_longer_declares_its_types(self):
        prefab = 'Assets/Ui/Hud.prefab'
        reference = '  type: {class: Gone, ns: G, asm: Assembly-CSharp}\n'
        self.start({'Assets/Old/Gone.cs': 'namespace G { class Gone {} }\n', 'Assets/Old/Other.txt': 'no types\n',
                    prefab: reference})
        (self.integration / 'Assets/Old/Gone.cs').unlink()
        os.symlink('Other.txt', self.integration / 'Assets/Old/Gone.cs')
        self.commit({'Assets/Core/Core.asmdef': json.dumps(dict(name='Core')), 'Assets/Old/Core.asmref': json.dumps(dict(reference='Core'))})
        preview = merge.apply(self.run_dir, self.project, dry_run=True)
        self.assertEqual(preview['serializedTypes']['edits'], [])
        self.assertIn('G.Gone', preview['serializedTypes']['unresolved'])

    def test_serialized_edits_on_git_paths_are_accepted_as_the_next_original(self):
        prefab = 'Assets/Ui/Hud.prefab'
        self.start({'Assets/Old/Game.Old.asmdef': json.dumps(dict(name='Game.Old')),
                    'Assets/New/Game.New.asmdef': json.dumps(dict(name='Game.New')),
                    'Assets/Old/Gauge.cs': 'namespace Game { class Gauge {} }\n',
                    prefab: '  type: {class: Gauge, ns: Game, asm: Game.Old}\n'})
        self.commit({'Assets/New/Gauge.cs': 'namespace Game { class Gauge {} }\n',
                     prefab: '  type: {class: Gauge, ns: Game, asm: Game.Old}\n  other: 1\n'}, removed=['Assets/Old/Gauge.cs'])
        first = merge.apply(self.run_dir, self.project)
        self.assertEqual(first['status'], 'ok', first)
        self.assertIn('asm: Game.New}', (self.project / prefab).read_text())
        self.commit({prefab: '  type: {class: Gauge, ns: Game, asm: Game.New}\n  other: 2\n'})
        second = merge.apply(self.run_dir, self.project)
        self.assertEqual(second['status'], 'ok', second)
        self.assertIn('other: 2', (self.project / prefab).read_text())


class SerializedIndexTests(unittest.TestCase):
    def test_preview_retains_only_edit_metadata(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            asset = 'Assets/Data.prefab'
            reference = 'type: {class: Thing, ns: , asm: Assembly-CSharp}\n'
            write(root, {'Assets/Core.asmdef': '{"name":"Core"}', 'Assets/Thing.cs': 'class Thing {}',
                         asset: reference, 'Assets/Copy.prefab': reference})
            preview = serialized_types.plan(root)
            self.assertEqual(preview['files'], 2)
            self.assertEqual(set(preview['edits'][0]), {'path', 'references', 'before', 'after'})
            self.assertIn('asm: Assembly-CSharp', (root / asset).read_text())

            content_dir = root / 'staged'
            content_dir.mkdir()
            planned = serialized_types.plan(root, content_dir=content_dir)
            self.assertEqual(planned, preview)
            staged = content_dir / planned['edits'][0]['after']
            self.assertEqual(list(content_dir.iterdir()), [staged])
            self.assertEqual(staged.read_text(), reference.replace('Assembly-CSharp', 'Core'))

    def test_duplicate_guids_and_cross_root_references(self):
        root = Path(tempfile.mkdtemp()); self.addCleanup(shutil.rmtree, root)
        write(root, {'Assets/A/A.asmdef': json.dumps(dict(name='A')), 'Assets/A/A.asmdef.meta': 'guid: ' + 'd' * 32 + '\n',
                     'Assets/B/B.asmdef': json.dumps(dict(name='B')), 'Assets/B/B.asmdef.meta': 'guid: ' + 'd' * 32 + '\n',
                     'Assets/X/X.asmref': json.dumps(dict(reference='GUID:' + 'd' * 32)),
                     'Assets/X/T.cs': 'namespace N { class T {} }\n',
                     'Packages/p/P.asmdef': json.dumps(dict(name='Pkg')), 'Packages/p/P.asmdef.meta': 'guid: ' + 'e' * 32 + '\n',
                     'Assets/Y/Y.asmref': json.dumps(dict(reference='GUID:' + 'e' * 32)),
                     'Assets/Y/U.cs': 'namespace N { class U {} }\n'})
        types = serialized_types.declared_types(root)
        self.assertTrue(next(iter(types[('N', 'T')])).startswith(serialized_types.UNRESOLVED_GUID))
        self.assertEqual(types[('N', 'U')], {'Pkg'})


if __name__ == '__main__':
    unittest.main()
