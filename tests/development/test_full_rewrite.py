"""Full-rewrite scheduler end to end with a scripted agent CLI: plan, parallel run, rework, merge, apply."""
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from grea.development.rewrite import merge, plan, report, scheduler

FAKE = Path(__file__).with_name('rewrite_fake_agent.py')
COMPILE = [sys.executable, '-c', (
    "import pathlib,sys\n"
    "bad=[p for p in pathlib.Path('Assets').rglob('*.cs') if 'COMPILE_ERROR' in p.read_text() or '<<<<<<<' in p.read_text()]\n"
    "print('error CS0001: '+str(bad[0]) if bad else 'Build succeeded.');sys.exit(1 if bad else 0)")]
COMPONENTS = 'Assets/Game/Scripts/Presentation/Components'


def component(name, guid):
    body = '\n'.join(f'    void M{i}() {{ SourceServices.Current.Call("x"); }}' for i in range(5))
    return f'namespace Game {{\npublic sealed class {name} : UnityEngine.MonoBehaviour {{\n    public object state;\n{body}\n}}\n}}\n', \
        f'fileFormatVersion: 2\nguid: {guid}\n'


def make_project(root):
    project = Path(root) / 'Project'
    (project / COMPONENTS).mkdir(parents=True)
    (project / 'Assets/Game/Scripts/Bootstrap').mkdir(parents=True)
    for folder in ('Domain', 'Gameplay', 'Presentation'):
        (project / f'Assets/Game/Scripts/{folder}').mkdir(exist_ok=True)
    (project / 'Assets/Game/Scripts/Bootstrap/NativeFieldOwners.cs').write_text(
        'namespace Game {\nstatic class NativeFieldOwners {\n        // end of wiring\n}\n}\n')
    classes = ['FooBar', 'FooBaz', 'QuxOne', 'QuxTwo', 'SharedButton']
    owners = []
    for index, name in enumerate(classes):
        text, meta = component(name, f'{index:032x}')
        (project / COMPONENTS / f'{name}.cs').write_text(text)
        (project / COMPONENTS / f'{name}.cs.meta').write_text(meta)
        owners.append(dict(className=name, path=f'{COMPONENTS}/{name}.cs'))
    records = project / COMPONENTS / 'Records'
    records.mkdir()
    (records / 'Plain_100.cs').write_text('namespace Game { public static class Plain_100 { public static object run(object __source) => SourceServices.Current.Call("y"); } }\n')
    (records / 'Plain_100.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'f' * 32 + '\n')
    owners.append(dict(className='Plain_100', path=f'{COMPONENTS}/Records/Plain_100.cs', kind='record', classSpan=[100, 200]))
    (project / 'manifest.json').write_text(json.dumps(dict(files=[dict(path=o['path'], owner='generated') for o in owners if 'kind' not in o]), separators=(',', ':')))
    (project / COMPONENTS / 'Game.Components.asmdef').write_text(json.dumps(dict(name='Game.Components', references=['Game.Core']), indent=4))
    analysis = project / 'Analysis/Code'
    analysis.mkdir(parents=True)
    (analysis / 'native-class-owners.json').write_text(json.dumps(dict(classes=owners)))
    bindings = [dict(codeRegion=f'pkg:game.js#SharedButton@{i}', sourceAsset=f'prefab:{i}') for i in range(5)]
    bindings += [dict(codeRegion='pkg:game.js#FooBar@1', sourceAsset='prefab:foo'),
                 dict(codeRegion='pkg:game.js#FooBaz@2', sourceAsset='prefab:foo')]
    (analysis / 'component-code-bindings.json').write_text(json.dumps(dict(bindings=bindings)))
    return project


def profile(root):
    path = Path(root) / 'agent.json'
    path.write_text(json.dumps(dict(
        start=[sys.executable, str(FAKE)], resume=[sys.executable, str(FAKE), '--resume', '{thread}'],
        thread=dict(type='thread.started', field='thread_id'), usage=dict(type='turn.completed', field='usage'))))
    return str(path)


class FullRewriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.project = make_project(self.root)
        self.log = self.root / 'agent-log.jsonl'
        os.environ['FAKE_AGENT_LOG'] = str(self.log)
        os.environ['FAKE_AGENT_MODE'] = 'good'

    def tearDown(self):
        self.tmp.cleanup()

    def plan(self, **settings):
        values = dict(agent=profile(self.root), jobs=2, maxItemLines=40, minItemLines=15, reworkLimit=1,
                      timeoutMinutes=5, idleMinutes=5)
        values.update(settings)
        return plan.create(self.project, self.root / 'run', compile_command=COMPILE, settings=values)

    def calls(self):
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def test_plan_orders_shared_layer_features_and_removal(self):
        result = self.plan()
        data = json.loads(Path(result['report']).read_text())
        phases = [(i['phase'], [f['name'] for f in i['features']]) for i in data['items']]
        self.assertEqual(phases, [('service', ['Core']), ('core', ['SharedButton']), ('feature', ['FooBar']),
                                  ('feature', ['Qux']), ('record', ['Shared01']), ('removal', [])])
        self.assertEqual([c['className'] for c in data['items'][2]['features'][0]['classes']], ['FooBar', 'FooBaz'])
        self.assertEqual((data['settings']['model'], data['settings']['effort']), ('gpt-6.2-sol', 'high'))
        self.assertEqual(len(list((self.root / 'run/compile-slots').iterdir())), data['settings']['compileSlots'])
        base = self.root / 'run/base'
        self.assertTrue((base / 'Assets/Game/Scripts/Presentation/FooBar.meta').is_file())
        self.assertTrue((base / 'Analysis').is_symlink())
        self.assertTrue((base / 'GreaRewrite/REWRITE-SPEC.md').is_file())

    def test_oversized_prefab_cluster_splits_into_features_named_by_prefix(self):
        rows = [dict(className=n, path=f'{COMPONENTS}/{n}.cs', lines=30) for n in ('HubView', 'RaceWindow', 'RaceItem', 'ShopPanel')]
        usage = {n: {'prefab:hub'} for n in ('HubView', 'RaceWindow', 'RaceItem', 'ShopPanel')}
        items = plan.items(rows, usage, {}, dict(plan.DEFAULTS, maxItemLines=60, minItemLines=31))
        names = [[f['name'] for f in i['features']] for i in items if i['phase'] == 'feature']
        self.assertEqual(sorted(n for group in names for n in group), ['HubView', 'Race', 'ShopPanel'])
        self.assertTrue(all(sum(c['lines'] for f in i['features'] for c in f['classes']) <= 60 for i in items))

    def test_feature_split_across_items_gets_distinct_folder_names(self):
        rows = [dict(className='HubViewMain', path=f'{COMPONENTS}/HubViewMain.cs', lines=100),
                dict(className='HubViewItem', path=f'{COMPONENTS}/HubViewItem.cs', lines=30)]
        items = plan.items(rows, {}, {}, dict(plan.DEFAULTS, maxItemLines=60, minItemLines=10))
        names = [f['name'] for i in items for f in i['features'] if i['phase'] == 'feature']
        self.assertEqual(sorted(names), ['HubView', 'HubView2'])

    def test_json_records_merge_by_structure(self):
        base = dict(files=[dict(path='a', sha='1'), dict(path='b', sha='1')], refs=['x'], count=2)
        ours = dict(files=[dict(path='a', sha='2'), dict(path='b', sha='1'), dict(path='c', sha='1')], refs=['x', 'y'], count=2)
        theirs = dict(files=[dict(path='a', sha='1'), dict(path='d', sha='1')], refs=['x', 'z'], count=2)
        merged = merge.merge_values(base, ours, theirs)
        self.assertEqual(merged['files'], [dict(path='a', sha='2'), dict(path='c', sha='1'), dict(path='d', sha='1')])
        self.assertEqual(merged['refs'], ['x', 'y', 'z'])
        with self.assertRaises(merge.Unmergeable):
            merge.merge_values(dict(count=1), dict(count=2), dict(count=3))

    def test_run_merges_every_item_and_applies_to_project(self):
        self.plan()
        result = scheduler.execute_all(self.root / 'run')
        self.assertEqual(result['counts'], {'merged': 6}, result)
        integration = self.root / 'run/integration'
        self.assertTrue((integration / 'Assets/Game/Scripts/Presentation/FooBar/FooBar.cs').is_file())
        self.assertFalse((integration / COMPONENTS / 'FooBar.cs').exists())
        manifest = json.loads((integration / 'manifest.json').read_text())
        self.assertIn('Assets/Game/Scripts/Presentation/Qux/QuxOne.cs', [f['path'] for f in manifest['files']])
        self.assertIn('Assets/Game/Scripts/Presentation/FooBar/FooBar.cs', [f['path'] for f in manifest['files']])
        asmdef = json.loads((integration / COMPONENTS / 'Game.Components.asmdef').read_text())
        self.assertEqual(sorted(asmdef['references']), ['Game.Core', 'Game.FooBar', 'Game.Qux', 'Game.SharedButton'])
        self.assertTrue((integration / 'Assets/Game/Scripts/Gameplay/Core/CoreServices.cs').is_file())
        self.assertIn('Plain_100Rules.Run()', (integration / COMPONENTS / 'Records/Plain_100.cs').read_text())
        self.assertFalse(any(c['merge'] for c in self.calls()))
        summary = report.build(self.root / 'run')['summary']
        self.assertEqual((summary['accepted'], summary['firstPassAccepted'], summary['failed']), (4, 4, 0))
        self.assertEqual(summary['totals']['output_tokens'], 300)
        self.assertEqual(summary['phases']['record'], dict(items=1, merged=1, failed=0, lines=1, agentMinutes=summary['phases']['record']['agentMinutes']))
        applied = merge.apply(self.root / 'run', self.project)
        self.assertEqual(applied['status'], 'ok', applied)
        moved = self.project / 'Assets/Game/Scripts/Presentation/FooBar/FooBar.cs.meta'
        self.assertIn('guid: ' + f'{0:032x}', moved.read_text())
        self.assertFalse((self.project / COMPONENTS / 'FooBar.cs').exists())
        self.assertTrue((self.project / 'Assets/Game/Scripts/Presentation/FooBar.meta').is_file())
        self.assertFalse((self.project / 'Assets/Game/Scripts/Domain/FooBar.meta').exists())
        self.assertTrue(Path(applied['backup'], COMPONENTS, 'FooBar.cs').is_file())
        self.assertIn('Presentation/Qux/QuxOne.cs', (self.project / 'manifest.json').read_text())
        self.assertEqual(merge.apply(self.root / 'run', self.project)['changes'], 0)

    def test_held_comparison_item_waits_for_review_and_uses_its_own_agent(self):
        self.plan()
        run = self.root / 'run'
        data = json.loads((run / 'plan.json').read_text())
        other = Path(profile(self.root)).with_name('other-agent.json')
        other.write_text(Path(profile(self.root)).read_text())
        feature = next(i for i in data['items'] if i['phase'] == 'feature')
        feature.update(hold=True, agent=str(other))
        (run / 'plan.json').write_text(json.dumps(data, ensure_ascii=False, indent=1))
        for phase in ('service', 'core'):
            scheduler.execute_all(run, phase=phase)
        result = scheduler.execute_all(run, phase='feature')
        entry = json.loads((run / 'state.json').read_text())['items'][feature['id']]
        # Verified but not merged, and run by the agent the item names.
        self.assertEqual((entry['status'], entry['agent']), ('held', str(other)))
        self.assertEqual(result['held'], [feature['id']])
        self.assertNotIn(feature['id'], json.loads((run / 'state.json').read_text())['merged'])
        merged = scheduler.verify_item(run, feature['id'])
        self.assertEqual(merged['state'], 'merged', merged)
        # A rework behind the held item keeps its agent but merges on its own once checks pass.
        (self.root / 'rework.md').write_text('rework')
        scheduler.follow_up(run, feature['id'], 'F900-Rework', (self.root / 'rework.md').read_text())
        rework = next(i for i in json.loads((run / 'plan.json').read_text())['items'] if i['id'] == 'F900-Rework')
        self.assertEqual((rework.get('hold'), rework['agent']), (None, str(other)))

    def test_phases_apply_incrementally_and_refuse_edited_project_files(self):
        self.plan()
        scheduler.execute_all(self.root / 'run', phase='service')
        scheduler.execute_all(self.root / 'run', phase='core')
        first = merge.apply(self.root / 'run', self.project)
        self.assertEqual(first['status'], 'ok', first)
        self.assertTrue((self.project / 'Assets/Game/Scripts/Presentation/SharedButton/SharedButton.cs').is_file())
        scheduler.execute_all(self.root / 'run', phase='feature')
        (self.project / COMPONENTS / 'QuxOne.cs').write_text('edited by hand')
        blocked = merge.apply(self.root / 'run', self.project)
        self.assertEqual((blocked['status'], blocked['stale']), ('blocked', [f'{COMPONENTS}/QuxOne.cs']))
        # A project file that already holds the integration result (mirrored there by hand) is not stale.
        integration = self.root / 'run/integration'
        for path in [p for p in blocked['stale']]:
            source, target = integration / path, self.project / path
            if source.is_file():
                target.write_bytes(source.read_bytes())
            else:
                target.unlink()
        second = merge.apply(self.root / 'run', self.project)
        self.assertEqual(second['status'], 'ok', second)
        self.assertEqual(second['alreadyCurrent'], 1)

    def test_running_scheduler_keeps_an_apply_recorded_meanwhile(self):
        self.plan()
        scheduler.execute_all(self.root / 'run', phase='service')
        running = scheduler.Run(self.root / 'run')
        applied = merge.apply(self.root / 'run', self.project)
        self.assertEqual(applied['status'], 'ok', applied)
        running.save()
        state = json.loads((self.root / 'run/state.json').read_text())
        self.assertEqual((state['appliedCommit'], len(state['applies'])), (applied['appliedCommit'], 1))
        self.assertEqual(merge.apply(self.root / 'run', self.project)['changes'], 0)

    def test_failed_check_resumes_the_same_agent_session(self):
        os.environ['FAKE_AGENT_MODE'] = 'rework'
        self.plan()
        result = scheduler.execute_all(self.root / 'run', phase='feature')
        self.assertEqual(result['counts'].get('merged'), 2, result)
        state = json.loads((self.root / 'run/state.json').read_text())
        self.assertEqual(state['items']['F001-FooBar']['attempts'], 2)
        self.assertEqual(sum(1 for c in self.calls() if c['resumed']), 2)
        prompt = (self.root / 'run/items/F001-FooBar/logs/prompt-1.md').read_text()
        self.assertIn('没有连同 .meta 移到', prompt)

    def test_rework_limit_marks_item_failed_without_merging(self):
        os.environ['FAKE_AGENT_MODE'] = 'rework'
        self.plan(reworkLimit=0)
        result = scheduler.execute_all(self.root / 'run', phase='feature', jobs=1)
        self.assertEqual(result['counts'].get('failed'), 2, result)
        self.assertEqual(json.loads((self.root / 'run/state.json').read_text())['merged'], [])

    def test_conflicting_wiring_edits_are_resolved_by_a_merge_agent(self):
        os.environ['FAKE_AGENT_MODE'] = 'conflict'
        self.plan()
        result = scheduler.execute_all(self.root / 'run', phase='feature', jobs=2)
        self.assertEqual(result['counts'].get('merged'), 2, result)
        wiring = (self.root / 'run/integration/Assets/Game/Scripts/Bootstrap/NativeFieldOwners.cs').read_text()
        self.assertIn('// wired FooBar', wiring)
        self.assertIn('// wired Qux', wiring)
        self.assertNotIn('<<<<<<<', wiring)
        self.assertTrue(any(c['merge'] for c in self.calls()))

    def test_limit_starts_only_the_pilot_item(self):
        self.plan()
        scheduler.execute_all(self.root / 'run', limit=1)
        state = json.loads((self.root / 'run/state.json').read_text())
        self.assertEqual(state['items']['S001-CoreServices']['status'], 'merged')
        self.assertEqual(state['items']['C001-SharedButton']['status'], 'pending')
        self.assertEqual(scheduler.status(self.root / 'run')['counts'], {'merged': 1, 'pending': 5})

    def test_record_item_must_keep_its_entry_file(self):
        self.plan()
        item = next(i for i in json.loads((self.root / 'run/plan.json').read_text())['items'] if i['kind'] == 'record')
        work = self.root / 'run/integration'
        (work / COMPONENTS / 'Records/Plain_100.cs').unlink()
        (work / 'GreaRewrite/REPORT.md').write_text('done')
        from grea.development.rewrite import measure
        _, failures = measure.measure(work, item, json.loads((self.root / 'run/plan.json').read_text())['settings'])
        self.assertTrue(any('必须保留在原位置' in f for f in failures), failures)

    def test_protected_paths_need_an_explicit_grant(self):
        self.plan()
        item = next(i for i in json.loads((self.root / 'run/plan.json').read_text())['items'] if i['kind'] == 'feature')
        work = self.root / 'run/integration'
        package = work / 'Packages/com.vendor.official/Runtime'
        package.mkdir(parents=True)
        (package / 'Official.cs').write_text('namespace Vendor { public static class Official { } }\n')
        (work / 'GreaRewrite/REPORT.md').write_text('done')
        from grea.development.rewrite import measure
        settings = json.loads((self.root / 'run/plan.json').read_text())['settings']
        _, failures = measure.measure(work, item, settings)
        self.assertTrue(any('不允许修改的目录' in f for f in failures), failures)
        _, failures = measure.measure(work, dict(item, allowProtected=['Packages/com.vendor.official/']), settings)
        self.assertFalse(any('不允许修改的目录' in f for f in failures), failures)

    def test_compile_slots_hand_out_distinct_locks(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('gate', Path(__file__).parents[2] / 'plugin/skills/grea-develop/assets/full-rewrite/compile_runtime.py')
        gate = importlib.util.module_from_spec(spec); spec.loader.exec_module(gate)
        slots = self.root / 'slots'; slots.mkdir()
        for i in range(2):
            (slots / f'slot-{i}').write_text('')
        config = dict(slots=dict(dir=str(slots), count=2))
        first, second = gate.slot(config), gate.slot(config)
        self.assertNotEqual(first.name, second.name)
        first.close(); second.close()
        self.assertIsNone(gate.slot(dict()))

    def test_second_scheduler_on_the_same_run_is_refused(self):
        self.plan()
        (self.root / 'run/run.lock').write_text(str(os.getpid()))
        with self.assertRaises(Exception) as caught:
            scheduler.execute_all(self.root / 'run')
        self.assertIn('REWRITE_RUN_ACTIVE', str(getattr(caught.exception, 'code', caught.exception)))



class ReleaseWorkTests(unittest.TestCase):
    def test_merged_clone_is_removed_and_report_kept(self):
        from grea.development.rewrite.scheduler import release_work
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'work/GreaRewrite').mkdir(parents=True)
            (folder / 'work/GreaRewrite/REPORT.md').write_text('# report')
            (folder / 'change.patch').write_text('diff')
            release_work(folder)
            self.assertFalse((folder / 'work').exists())
            self.assertEqual((folder / 'REPORT.md').read_text(), '# report')
            self.assertTrue((folder / 'change.patch').exists())
            release_work(folder)


if __name__ == '__main__':
    unittest.main()
