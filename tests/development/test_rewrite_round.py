"""A spec-driven rewrite round on top of an earlier run: plan from its integration, waves, residue checks."""
import json
import os
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

from grea.development.rewrite import plan, scheduler, unityspec

sys.path.insert(0, str(Path(__file__).parent))
from test_full_rewrite import COMPILE, make_project  # noqa: E402

FAKE = Path(__file__).with_name('legacy_round_fake_agent.py')
COMPONENTS = 'Assets/Game/Scripts/Presentation/Components/'


def profile(root):
    path = Path(root) / 'agent.json'
    path.write_text(json.dumps(dict(
        start=[sys.executable, str(FAKE)], resume=[sys.executable, str(FAKE), '--resume', '{thread}'],
        thread=dict(type='thread.started', field='thread_id'), usage=dict(type='turn.completed', field='usage'))))
    return str(path)


class RewriteRoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        project = make_project(self.root)
        plan.create(project, self.root / 'run1', compile_command=COMPILE,
                    settings=dict(agent=profile(self.root), jobs=1, maxItemLines=40, minItemLines=15))
        # The earlier round left a boundary class in the feature it rewrote.
        integration = self.root / 'run1/integration'
        boundary = integration / COMPONENTS / 'ShopLegacyBoundary.cs'
        boundary.write_text('namespace Game { static class ShopLegacyBoundary { static void A() { SourceServices.Current.Call("x"); } } }\n')
        (integration / (COMPONENTS + 'ShopLegacyBoundary.cs.meta')).write_text('fileFormatVersion: 2\nguid: ' + 'a' * 32 + '\n')
        scheduler.workspace.git(integration, 'add', '-A')
        scheduler.workspace.git(integration, 'commit', '-q', '-m', 'round one')
        self.design = self.root / 'design.md'
        self.design.write_text('# Round two\n')
        self.spec = self.root / 'spec.json'
        self.spec.write_text(json.dumps(dict(schemaVersion=1, architecture=str(self.design), phases=['foundation', 'feature'],
            shared=['Assets/Game/Scripts/Gameplay/Core/'],
            items=[dict(id='B1-Core', phase='foundation', title='基座', goal='提供基座。', scope=['Assets/Game/Scripts/Gameplay/Core/']),
                   dict(id='F001-Components', phase='feature', title='组件', goal='移除边界类。', scope=[COMPONENTS])])))
        self.log = self.root / 'agent-log.jsonl'
        os.environ['FAKE_AGENT_LOG'] = str(self.log)
        os.environ['FAKE_AGENT_MODE'] = 'good'

    def tearDown(self):
        self.tmp.cleanup()

    def create(self):
        return unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(agent=profile(self.root), jobs=2,
                                reworkLimit=1, timeoutMinutes=5, idleMinutes=5))

    def test_round_starts_from_the_earlier_integration_with_the_design(self):
        result = self.create()
        run = self.root / 'run2'
        saved = json.loads((run / 'plan.json').read_text())
        self.assertEqual(result['totals']['items'], dict(foundation=1, feature=1))
        self.assertEqual(saved['settings']['profile'], unityspec.PROFILE)
        self.assertTrue((run / 'integration' / COMPONENTS / 'ShopLegacyBoundary.cs').is_file())
        self.assertEqual((run / 'integration/GreaRewrite/ARCHITECTURE.md').read_text(), '# Round two\n')
        self.assertTrue((run / 'integration/GreaRewrite/RULES.md').is_file())
        # Feature items check residue by default; the foundation does not.
        self.assertEqual({i['id']: i['residue'] for i in saved['items']}, {'B1-Core': False, 'F001-Components': True})

    def test_wave_runs_reworks_residue_and_merges(self):
        os.environ['FAKE_AGENT_MODE'] = 'lazy'
        self.create()
        run = self.root / 'run2'
        first = scheduler.execute_all(run, phase='foundation')
        self.assertEqual(first['counts'].get('merged'), 1)
        self.assertEqual(scheduler.Run(run).state['items']['F001-Components']['status'], 'pending')
        result = scheduler.execute_all(run, phase='feature')
        self.assertEqual(result['counts'].get('merged'), 2, result)
        calls = [json.loads(l) for l in self.log.read_text().splitlines()]
        # The lazy first turn left the boundary class; the residue check sent the item back once, in a new session
        # that gets the whole task again plus the failures, and the self-check the agent runs before finishing.
        reworks = [c for c in calls if c['continued']]
        self.assertTrue(reworks)
        self.assertFalse(any(c['resumed'] for c in calls))
        self.assertIn('# 改写项 F001-Components', reworks[0]['prompt'])
        self.assertIn('边界类', reworks[0]['prompt'].split('## 接续上一轮')[1])
        self.assertIn('self_check.py', reworks[0]['prompt'])
        integration = run / 'integration' / COMPONENTS
        self.assertFalse((integration / 'ShopLegacyBoundary.cs').exists())
        self.assertFalse(any('SourceServices' in p.read_text() for p in integration.rglob('*.cs')))

    def test_resume_setting_keeps_the_old_session_for_rework(self):
        os.environ['FAKE_AGENT_MODE'] = 'lazy'
        unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(
            agent=profile(self.root), jobs=1, reworkLimit=1, timeoutMinutes=5, idleMinutes=5, reworkSession='resume'))
        run = self.root / 'run2'
        scheduler.execute_all(run, phase='foundation')
        result = scheduler.execute_all(run, phase='feature')
        self.assertEqual(result['counts'].get('merged'), 2, result)
        calls = [json.loads(l) for l in self.log.read_text().splitlines()]
        self.assertTrue(any(c['resumed'] for c in calls))

    def test_self_check_reports_the_scheduler_failures_without_changing_state(self):
        os.environ['FAKE_AGENT_MODE'] = 'lazy'
        unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(
            agent=profile(self.root), jobs=1, reworkLimit=0, timeoutMinutes=5, idleMinutes=5))
        run = self.root / 'run2'
        scheduler.execute_all(run, phase='foundation')
        scheduler.execute_all(run, phase='feature')
        before = (run / 'state.json').read_text()
        work = run / 'items/F001-Components/work'
        self.assertTrue((work / 'GreaRewrite/self_check.py').is_file())
        done = subprocess.run([sys.executable, 'GreaRewrite/self_check.py'], cwd=work, capture_output=True, text=True,
                              env=dict(os.environ, PYTHONPATH=str(Path(scheduler.__file__).parents[3])))
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn('自检未通过', done.stdout)
        self.assertIn('边界类', done.stdout)
        self.assertEqual((run / 'state.json').read_text(), before)
        (work / COMPONENTS / 'ShopLegacyBoundary.cs').unlink()
        (work / COMPONENTS / 'ShopLegacyBoundary.cs.meta').unlink()
        self.assertEqual(scheduler.check_item(run, 'F001-Components')['failures'], [])

    def test_scheduler_checks_read_the_plan_edited_during_the_run(self):
        self.create()
        path = self.root / 'run2'
        run = scheduler.Run(path)
        item = run.items['F001-Components']
        plan = json.loads((path / 'plan.json').read_text())
        edited = next(i for i in plan['items'] if i['id'] == 'F001-Components')
        edited['legacyAllowed'] = [COMPONENTS + 'ShopLegacyBoundary.cs']
        plan['settings']['marker'] = 1
        (path / 'plan.json').write_text(json.dumps(plan))
        current_run, current = scheduler.latest(run, item)
        self.assertEqual(current['legacyAllowed'], [COMPONENTS + 'ShopLegacyBoundary.cs'])
        self.assertEqual(current_run.settings['marker'], 1)
        self.assertNotIn('legacyAllowed', run.items['F001-Components'])
        (path / 'plan.json').write_text('{broken')
        self.assertIs(scheduler.latest(run, item)[1], item)

    def test_status_lists_legacy_folders_and_wiring_outside_every_scope(self):
        self.create()
        run = self.root / 'run2'
        integration = run / 'integration'
        lost = integration / 'Assets/Game/Scripts/Gameplay/Shared09'
        lost.mkdir(parents=True)
        (lost / 'Flow.cs').write_text('class Flow { void A() { SourceServices.Current.Call("x"); } }\n')
        wiring = integration / 'Assets/Game/Scripts/Bootstrap/Lifecycle/Wiring'
        wiring.mkdir(parents=True, exist_ok=True)
        (wiring / 'Shared09.cs').write_text('class W {}\n')
        found = scheduler.status(run)
        self.assertEqual(found['status'], 'partial')
        self.assertIn(dict(path='Assets/Game/Scripts/Gameplay/Shared09/', legacyFiles=1), found['uncovered']['modules'])
        self.assertIn('Assets/Game/Scripts/Bootstrap/Lifecycle/Wiring/Shared09.cs', found['uncovered']['wiring'])
        self.assertIn('uncovered', found['next'])

    def test_two_assemblies_in_one_folder_are_reported(self):
        from grea.development.rewrite import measure
        tests = self.root / 'asm/Assets/Game/Scripts/Domain/Shared/Tests'
        tests.mkdir(parents=True)
        (tests / 'A.Tests.asmdef').write_text('{"name": "A.Tests"}')
        self.assertEqual(measure.assembly_folder_problems(self.root / 'asm'), [])
        (tests / 'B.Cases.asmdef').write_text('{"name": "B.Cases"}')
        (tests / 'B').mkdir()
        found = measure.assembly_folder_problems(self.root / 'asm')
        self.assertEqual(len(found), 1)
        self.assertIn('Assets/Game/Scripts/Domain/Shared/Tests', found[0])
        self.assertIn('A.Tests.asmdef', found[0])

    def test_an_item_may_override_model_and_effort(self):
        settings = dict(model='m', effort='high')
        self.assertEqual(scheduler.agent_choice(settings, dict(id='A')), ('m', 'high'))
        self.assertEqual(scheduler.agent_choice(settings, dict(id='B', effort='medium')), ('m', 'medium'))

    def test_manual_fix_is_verified_with_the_round_profile_and_merged(self):
        os.environ['FAKE_AGENT_MODE'] = 'lazy'
        unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(
            agent=profile(self.root), jobs=1, reworkLimit=0, timeoutMinutes=5, idleMinutes=5))
        run = self.root / 'run2'
        scheduler.execute_all(run, phase='foundation')
        scheduler.execute_all(run, phase='feature')
        self.assertEqual(scheduler.Run(run).state['items']['F001-Components']['status'], 'failed')
        work = run / 'items/F001-Components/work' / COMPONENTS
        (work / 'ShopLegacyBoundary.cs').unlink()
        (work / 'ShopLegacyBoundary.cs.meta').unlink()
        result = scheduler.verify_item(run, 'F001-Components')
        self.assertEqual((result['status'], result['state']), ('ok', 'merged'), result)
        self.assertFalse((run / 'integration' / COMPONENTS / 'ShopLegacyBoundary.cs').exists())
        self.assertFalse((run / 'run.lock').exists())

    def test_startup_smoke_isolates_the_breaking_merge_and_sends_it_back(self):
        self.spec.write_text(json.dumps(dict(schemaVersion=1, architecture=str(self.design), phases=['foundation'],
            items=[dict(id='B1-Core', phase='foundation', title='基座', goal='提供基座。', scope=['Assets/Game/Scripts/Gameplay/Core/']),
                   dict(id='B2-Other', phase='foundation', title='其他', goal='提供其他。', scope=['Assets/Game/Scripts/Gameplay/Other/'])])))
        os.environ['FAKE_BREAK_ITEM'] = 'B2-Other'
        self.addCleanup(os.environ.pop, 'FAKE_BREAK_ITEM', None)
        smoke = ['sh', '-c', 'if git -C "$GREA_SMOKE_REPO" grep -q BROKEN "$GREA_SMOKE_COMMIT" -- "*.cs"; '
                             'then echo "startup failed: BROKEN"; exit 1; fi; echo started']
        unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(
            agent=profile(self.root), jobs=2, reworkLimit=1, timeoutMinutes=5, idleMinutes=5,
            smoke=dict(command=smoke, every=8, timeoutMinutes=1)))
        run = self.root / 'run2'
        result = scheduler.execute_all(run, phase='foundation')
        self.assertEqual(result['counts'].get('merged'), 2, result)
        state = scheduler.Run(run).state
        # The batch failed; re-applied one by one, B1 passed and B2 failed (merge order varies); the reworked B2 passed.
        runs = [r['ok'] for r in state['smokeRuns']]
        self.assertEqual((runs[0], sorted(runs[1:3]), runs[3:]), (False, [False, True], [True]))
        self.assertEqual(state['items']['B2-Other']['smokeFailures'], 1)
        self.assertNotIn('smokeFailures', state['items']['B1-Core'])
        prompts = [json.loads(l)['prompt'] for l in self.log.read_text().splitlines()]
        self.assertTrue(any('启动冒烟失败' in p for p in prompts))
        integration = run / 'integration'
        self.assertEqual(scheduler.workspace.git(integration, 'grep', '-c', 'BROKEN', 'HEAD', '--', '*.cs', check=False).returncode, 1)
        self.assertEqual(state['smoke']['good'], scheduler.workspace.head(integration))
        log = scheduler.workspace.git(integration, 'log', '--format=%s').stdout
        self.assertIn('B1-Core', log)
        self.assertIn('B2-Other', log)
        # A fix committed by hand between runs is kept when a later smoke failure rolls the batch back.
        (integration / 'Assets/Game/Scripts/Hand.cs').write_text('class Hand {}\n')
        scheduler.workspace.git(integration, 'add', '-A')
        scheduler.workspace.git(integration, 'commit', '-q', '-m', 'acceptance fix')
        scheduler.execute_all(run, phase='foundation')
        self.assertEqual(scheduler.Run(run).state['smoke']['good'], scheduler.workspace.head(integration))
        self.assertTrue((integration / 'Assets/Game/Scripts/Hand.cs').is_file())

    def test_a_smoke_that_cannot_run_stops_the_scheduler_without_blaming_merges(self):
        self.spec.write_text(json.dumps(dict(schemaVersion=1, architecture=str(self.design), phases=['foundation'],
            items=[dict(id='B1-Core', phase='foundation', title='基座', goal='提供基座。', scope=['Assets/Game/Scripts/Gameplay/Core/']),
                   dict(id='B2-Other', phase='foundation', title='其他', goal='提供其他。', scope=['Assets/Game/Scripts/Gameplay/Other/'])])))
        flag = self.root / 'smoke-down'
        flag.write_text('locked')
        smoke = ['sh', '-c', f'if [ -f "{flag}" ]; then echo "storage locked"; exit 3; fi; echo started']
        unityspec.create(self.root / 'run1', self.spec, self.root / 'run2', settings=dict(
            agent=profile(self.root), jobs=2, reworkLimit=1, timeoutMinutes=5, idleMinutes=5,
            smoke=dict(command=smoke, every=8, timeoutMinutes=1)))
        run = self.root / 'run2'
        with self.assertRaises(scheduler.DevelopmentError if hasattr(scheduler, 'DevelopmentError') else Exception) as caught:
            scheduler.execute_all(run, phase='foundation')
        self.assertIn('REWRITE_SMOKE_UNAVAILABLE', str(caught.exception.code if hasattr(caught.exception, 'code') else caught.exception))
        state = scheduler.Run(run).state
        self.assertEqual({k: v['status'] for k, v in state['items'].items()}, {'B1-Core': 'merged', 'B2-Other': 'merged'})
        self.assertEqual(sorted(state['smoke']['pending']), ['B1-Core', 'B2-Other'])
        self.assertEqual([r['ok'] for r in state['smokeRuns']], [None])
        integration = run / 'integration'
        log = scheduler.workspace.git(integration, 'log', '--format=%s').stdout
        self.assertIn('B1-Core', log)
        self.assertIn('B2-Other', log)
        self.assertFalse((run / 'run.lock').exists())
        flag.unlink()
        result = scheduler.execute_all(run, phase='foundation')
        state = scheduler.Run(run).state
        self.assertEqual(state['smoke']['pending'], [])
        self.assertNotIn('unavailable', state['smoke'])
        self.assertEqual(state['smoke']['good'], scheduler.workspace.head(integration))
        self.assertEqual(result['counts'].get('merged'), 2, result)

    def test_budget_paths_count_once_and_tests_are_not_legacy_lines(self):
        work = self.root / 'scratch'
        core = 'Assets/Game/Scripts/Presentation/Components/Core/'
        (work / core / 'Tests').mkdir(parents=True)
        scheduler.workspace.git(work, 'init', '-q')
        (work / core / 'Old.cs').write_text('class Old {\n  int a;\n}\n')
        scheduler.workspace.git(work, 'add', '-A')
        scheduler.workspace.git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'base')
        (work / core / 'Moved.cs').write_text('class Moved {\n  int b;\n}\n')
        (work / core / 'Tests/MovedTests.cs').write_text('class T {\n  void A() {}\n  void B() {}\n}\n')
        item = dict(id='C1', scope=[core], legacyAllowed=[core], legacyBudget=dict(paths=[core], lines=10))
        self.assertEqual(unityspec.legacy_lines(work, [core]), 6)
        self.assertEqual(unityspec.legacy_growth(work, item), 0)

    def test_variant_baseline_item_may_keep_but_not_add_variant_members(self):
        root = 'Assets/Game/Scripts/'
        work = self.root / 'scratch'
        gameplay = work / root / 'Gameplay/Core/PlayerEconomy'
        gameplay.mkdir(parents=True)
        scheduler.workspace.git(work, 'init', '-q')
        model = 'class Profile {\n' + ''.join(f'    internal ProtocolValue V{i} {{ get; }}\n' for i in range(6)) + \
                ''.join(f'    internal int N{i} {{ get; }}\n' for i in range(6)) + '}\n'
        (gameplay / 'Profile.cs').write_text(model)
        scheduler.workspace.git(work, 'add', '-A')
        scheduler.workspace.git(work, '-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'base')
        item = dict(id='C1', scope=[root + 'Gameplay/Core/PlayerEconomy/'], residue=True)
        self.assertTrue(any('通用变体类型' in f for f in unityspec.quality(work, item)[1]))
        item['variantBaseline'] = True
        self.assertFalse(any('通用变体类型' in f for f in unityspec.quality(work, item)[1]))
        (gameplay / 'Profile.cs').write_text(model.replace('}\n', '    internal ProtocolValue Extra { get; }\n}\n', 1)
                                             if False else model[:-2] + '    internal ProtocolValue Extra { get; }\n}\n')
        self.assertTrue(any('通用变体类型' in f for f in unityspec.quality(work, item)[1]))

    def test_restricted_types_only_in_allowed_files(self):
        root = 'Assets/Game/Scripts/'
        work = self.root / 'scratch'
        feature = work / root / 'Gameplay/Shop'
        feature.mkdir(parents=True)
        (feature / 'ShopFlow.cs').write_text('class ShopFlow { ProtocolValue Price; }\n')
        (feature / 'ShopBuyRequest.cs').write_text('class ShopBuyRequest { ProtocolRecord Body; }\n')
        (feature / 'ShopNotes.cs').write_text('// ProtocolValue is only named in a comment\nclass Notes { int A; }\n')
        (feature / 'Tests').mkdir()
        (feature / 'Tests/ShopTests.cs').write_text('class T { ProtocolValue V; }\n')
        records = work / root / 'Presentation/Components/Records'
        records.mkdir(parents=True)
        (records / 'Plain_1.cs').write_text('class R { ProtocolValue V; }\n')
        item = dict(id='M1', scope=[root + 'Gameplay/Shop/', root + 'Presentation/Components/Records/'], residue=True)
        self.assertFalse(any('协议收发结构' in f for f in unityspec.quality(work, item)[1]))
        settings = dict(quality=dict(restrictedTypes=[dict(types=['ProtocolValue', 'ProtocolRecord'],
                                                           fileWords=['Request', 'Response'],
                                                           paths=[root + 'Presentation/Components/Records/'])]))
        metrics, found = unityspec.quality(work, item, settings)
        self.assertEqual(metrics['restrictedFiles'], 1)
        self.assertTrue(any('ShopFlow.cs（ProtocolValue）' in f for f in found), found)
        whole = unityspec.restricted(work, settings)
        self.assertEqual([h['path'] for h in whole['examples']], [root + 'Gameplay/Shop/ShopFlow.cs'])

    def test_obsolete_free_item_lists_obsolete_uses_in_scope(self):
        root = 'Assets/Game/Scripts/'
        work = self.root / 'scratch'
        (work / 'GreaRewrite').mkdir(parents=True)
        uses = [dict(path=root + 'Gameplay/Shop/ShopFlow.cs', line=12, message="'IWindowNavigation.Open(WindowKey)' is obsolete: '改用 Open(WindowId)'"),
                dict(path=root + 'Gameplay/Shop/ShopFlow.cs', line=30, message="“ICurrencyService.Coin”已过时:“改用 CoinBalance”"),
                dict(path=root + 'Gameplay/Shop/Tests/ShopTests.cs', line=3, message="'A' is obsolete"),
                dict(path=root + 'Gameplay/Other/Other.cs', line=3, message="'B' is obsolete")]
        (work / 'GreaRewrite/compile_runtime.py').write_text(
            'import json, os\nfrom pathlib import Path\n'
            'if os.environ.get("GREA_REWRITE_OBSOLETE") == "1":\n'
            '    Path("GreaRewrite/.build").mkdir(exist_ok=True)\n'
            f'    Path("GreaRewrite/.build/obsolete.json").write_text(json.dumps({uses!r}))\n'
            'print("Build succeeded.")\n')
        compiled = scheduler.workspace.compile_work(work, obsolete=True)
        self.assertTrue(compiled['ok'])
        self.assertEqual(len(compiled['obsolete']), 4)
        self.assertNotIn('obsolete', scheduler.workspace.compile_work(work))
        item = dict(id='M1', scope=[root + 'Gameplay/Shop/'], obsoleteFree=True)
        found = unityspec.obsolete_uses(item, compiled['obsolete'])
        self.assertEqual(len(found), 1)
        self.assertIn('2 处', found[0])
        self.assertIn('IWindowNavigation.Open(WindowKey)', found[0])
        self.assertIn('ICurrencyService.Coin', found[0])
        self.assertNotIn('Other.cs', found[0])
        self.assertEqual(unityspec.obsolete_uses(dict(item, obsoleteAllowed=[root + 'Gameplay/Shop/ShopFlow.cs']),
                                                 compiled['obsolete']), [])
        self.assertTrue(unityspec.obsolete_uses(item, None))

    def test_compile_runtime_parses_obsolete_warnings(self):
        import importlib.util
        spec = importlib.util.spec_from_file_location('compile_runtime', Path(scheduler.__file__).parents[4] / 'plugin/skills/grea-develop/assets/full-rewrite/compile_runtime.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        line = "/w/Assets/A.cs(12,5): warning CS0618: 'X.Open(WindowKey)' is obsolete: '改用 Open' [/w/GreaRewrite/.build/G/G.csproj]"
        match = module.WARNING.match(line)
        self.assertEqual((match.group(1), match.group(2)), ('/w/Assets/A.cs', '12'))
        self.assertEqual(match.group(3), "'X.Open(WindowKey)' is obsolete: '改用 Open'")

    def test_obsolete_declarations_do_not_count_as_restricted_or_variant(self):
        code = (
            'class A {\n'
            '    [Obsolete("改用 Open(WindowId)")]\n'
            '    public Task<NavigationOptional<WindowView>> Open(WindowKey key, NavigationOptional<WindowData> data = default)'
            ' { if (x) { y(); } return Open((WindowId)key.Code); }\n'
            '    public Task<WindowView> Open(WindowId id) => null;\n'
            '    [System.Obsolete("x")] public bool Old => a < b && Level(NumberOrText.Missing);\n'
            '    [Obsolete] public ContentKey K { get; set; } = default;\n'
            '    public int Keep;\n'
            '}\n')
        stripped = unityspec.without_obsolete(code)
        self.assertIn('Open(WindowId id)', stripped)
        self.assertIn('int Keep', stripped)
        for name in ('WindowKey', 'NumberOrText', 'ContentKey', 'Obsolete'):
            self.assertNotIn(name, stripped)
        rules = [dict(types=['WindowKey', 'NumberOrText', 'ContentKey'])]
        self.assertEqual(unityspec.restricted_names('Assets/Game/Scripts/Gameplay/X/A.cs', code, rules), [])

    def test_restricted_segments_allow_legacy_ports(self):
        root = 'Assets/Game/Scripts/'
        rules = [dict(types=['ProtocolValue'], segments=['LegacyPorts'])]
        self.assertEqual(unityspec.restricted_names(root + 'Presentation/Shop/LegacyPorts/ShopPort.cs', 'ProtocolValue v;', rules), [])
        self.assertEqual(unityspec.restricted_names(root + 'Presentation/Shop/ShopView.cs', 'ProtocolValue v;', rules), ['ProtocolValue'])
        prompt = unityspec.render('item-prompt.md', dict(id='M', title='t', goal='g', scope=['a/'], residue=True),
                                  dict(quality=dict(restrictedTypes=rules + [dict(types=['NumberOrText'], paths=[root + 'Gameplay/Core/'])])))
        self.assertIn('`NumberOrText` 只允许出现在`' + root + 'Gameplay/Core/`', prompt)
        self.assertIn('`LegacyPorts` 目录', prompt)

    def test_out_of_scope_change_fails_the_item(self):
        self.create()
        work = self.root / 'scratch'
        scheduler.workspace.clone(self.root / 'run2/integration', work)
        (work / 'Assets/Game/Scripts/Other.cs').write_text('namespace Game {}\n')
        (work / 'GreaRewrite/REPORT.md').write_text('done\n')
        item = next(i for i in json.loads((self.root / 'run2/plan.json').read_text())['items'] if i['id'] == 'B1-Core')
        _, failures = unityspec.measure(work, item, dict(tween='keep'))
        self.assertTrue(any('范围之外' in f for f in failures), failures)

    def test_legacy_allowed_files_are_exempt_from_residue(self):
        item = dict(id='F001-Components', scope=[COMPONENTS, 'Assets/Game/Scripts/Bootstrap/Lifecycle/Wiring/Shop.cs'],
                    legacyAllowed=['Assets/Game/Scripts/Bootstrap/Lifecycle/Wiring/Shop.cs'], residue=True)
        work = self.root / 'scratch'
        wiring = work / 'Assets/Game/Scripts/Bootstrap/Lifecycle/Wiring/Shop.cs'
        wiring.parent.mkdir(parents=True)
        wiring.write_text('class W { object A(LegacyValue v) => v; }\n')
        (work / COMPONENTS).mkdir(parents=True)
        (work / COMPONENTS / 'Shop.cs').write_text('class Shop { void A() { SourceServices.Current.Call("x"); } }\n')
        found = unityspec.residue(work, item)
        self.assertEqual(len(found), 1)
        self.assertIn('Shop.cs', found[0])
        self.assertNotIn('Wiring', found[0])
        self.assertIn('Wiring/Shop.cs', unityspec.render('item-prompt.md', dict(item, title='t', goal='g'), dict(tween='keep')))
        ports = work / COMPONENTS / 'LegacyPorts'
        ports.mkdir()
        (ports / 'Ports.cs').write_text('class P {\n\n  void A() {}\n  void B() {}\n}\n')
        self.assertEqual(unityspec.legacy_lines(work, [COMPONENTS + 'LegacyPorts/']), 4)

    def test_residue_patterns_and_removed_paths(self):
        record = 'Assets/Game/Scripts/Presentation/Components/Records/Plain_1.cs'
        item = dict(id='H101-Shop', scope=[COMPONENTS, record], residue=True, removedPaths=[record],
                    residuePatterns=[r'\bBoardSource\.Runtime\b', r'\b__source\b'])
        work = self.root / 'scratch'
        (work / COMPONENTS).mkdir(parents=True)
        (work / COMPONENTS / 'Shop.cs').write_text('class Shop { bool A(object s) => BoardSource.Runtime.Truthy(s); }\n')
        (work / record).parent.mkdir(parents=True)
        (work / record).write_text('static class Plain_1 { }\n')
        found = unityspec.residue(work, item)
        self.assertTrue(any('Plain_1.cs' in f and '应由本项删除' in f for f in found))
        self.assertTrue(any('Shop.cs' in f and 'BoardSource' in f for f in found))
        prompt = unityspec.render('item-prompt.md', dict(item, title='t', goal='g'), dict(tween='keep'))
        self.assertIn('Plain_1.cs', prompt)
        self.assertIn('__source', prompt)
        (work / record).unlink()
        (work / COMPONENTS / 'Shop.cs').write_text('class Shop { bool A(Shop s) => s != null; }\n')
        self.assertEqual(unityspec.residue(work, item), [])

    def test_variant_models_js_coercion_and_upward_references_fail_a_residue_item(self):
        root = 'Assets/Game/Scripts/'
        item = dict(id='F002-Order', scope=[root + 'Gameplay/Order/', root + 'Domain/Order/', root + 'Presentation/Order/'],
                    residue=True)
        work = self.root / 'scratch'
        gameplay = work / root / 'Gameplay/Order'
        gameplay.mkdir(parents=True)
        members = ''.join(f'    internal ProtocolValue V{i} {{ get; set; }}\n' for i in range(4))
        members += ''.join(f'    internal int N{i} {{ get; }}\n' for i in range(8))
        (gameplay / 'OrderModel.cs').write_text('using Grea.Presentation.Components;\nclass OrderModel {\n' + members +
                                                '    bool Done(ProtocolValue s) => s.Loose("finished");\n}\n')
        # A wire payload may stay variant; a view in Presentation may reference anything.
        (gameplay / 'OrderResponse.cs').write_text('class OrderResponse {\n' + members + '}\n')
        presentation = work / root / 'Presentation/Order'
        presentation.mkdir(parents=True)
        (presentation / 'OrderView.cs').write_text('class OrderView { object a; object b; bool C(ProtocolValue v) => v.Truthy(); }\n')
        metrics, found = unityspec.quality(work, item)
        # Four variant properties of twelve, plus the signature of Done: a ProtocolValue parameter and a bool result.
        self.assertEqual((metrics['variantMembers'], metrics['members']), (5, 14))
        self.assertTrue(any('通用变体类型' in f and 'OrderModel.cs' in f for f in found), found)
        self.assertTrue(any('宽松运算' in f and 'OrderModel.cs' in f for f in found), found)
        self.assertTrue(any('依赖方向' in f and 'OrderModel.cs' in f for f in found), found)
        self.assertFalse(any('OrderView.cs' in f or 'OrderResponse.cs' in f for f in found), found)
        (gameplay / 'OrderModel.cs').write_text('class OrderModel {\n' + ''.join(f'    internal int N{i};\n' for i in range(12)) + '}\n')
        self.assertEqual(unityspec.quality(work, item)[1], [])
        # Granting a Presentation test assembly access to internals is not an upward reference.
        (gameplay / 'AssemblyInfo.cs').write_text('[assembly: System.Runtime.CompilerServices.InternalsVisibleTo("Grea.Presentation.Order.Tests")]\n')
        self.assertEqual(unityspec.quality(work, item)[1], [])
        rule = unityspec.render('item-prompt.md', dict(item, title='t', goal='g'), dict(tween='keep'))
        self.assertIn('类型化要求', rule)
        # A helper the file declares with concrete parameters is not coercion; one over a variant is.
        typed = 'class Clock {\n    static bool Truthy(double v) => v != 0;\n    bool On(double t) => Truthy(t);\n}\n'
        self.assertEqual(unityspec.coercion_calls(typed), 0)
        self.assertEqual(unityspec.coercion_calls(typed.replace('double v', 'ProtocolValue v')), 2)
        # A project union named in the run settings counts as a variant type.
        (gameplay / 'OrderModel.cs').write_text('class OrderModel {\n' + ''.join(f'    internal NumberOrText T{i};\n' for i in range(3)) +
                                                ''.join(f'    internal int N{i};\n' for i in range(9)) + '}\n')
        self.assertEqual(unityspec.quality(work, item)[1], [])
        settings = dict(tween='keep', quality=dict(variantTypes=['NumberOrText']))
        metrics, found = unityspec.quality(work, item, settings)
        self.assertEqual(metrics['variantMembers'], 3)
        self.assertTrue(any('NumberOrText' in f for f in found), found)
        # Renaming a coercion helper keeps its variant signature in the count.
        renamed = 'class Q {\n    private static bool Before(NumberOrText a, NumberOrText b) => true;\n}\n'
        self.assertEqual(unityspec.variant_members(renamed, unityspec.variant_types(settings)), (2, 3))
        self.assertIn('`NumberOrText`', unityspec.render('item-prompt.md', dict(item, title='t', goal='g'), settings))
        # A bool method over variants only is loose comparison whatever its name; concrete parameters are fine.
        self.assertEqual(unityspec.coercion_calls(renamed, unityspec.variant_types(settings)), 1)
        self.assertEqual(unityspec.coercion_calls(renamed.replace('NumberOrText', 'int')), 0)
        # A feature's own number-or-text struct is a union under its own name; the foundation's are configured.
        union = ('struct CellKey {\n    internal CellKey(double n) {}\n    internal static CellKey Named(string s) => default;\n}\n'
                 'struct Money {\n    internal Money(double n) {}\n}\n')
        self.assertEqual(unityspec.union_types(union), {'CellKey'})
        (gameplay / 'CellKey.cs').write_text(union)
        core = work / root / 'Gameplay/Core'
        core.mkdir(parents=True)
        (core / 'Label.cs').write_text('struct Label {\n    public static implicit operator Label(double n) => default;\n'
                                       '    public static implicit operator Label(string s) => default;\n}\n')
        self.assertEqual(unityspec.project_unions(work), {'CellKey'})
        (gameplay / 'OrderModel.cs').write_text('class OrderModel {\n' + ''.join(f'    internal CellKey K{i};\n' for i in range(3)) +
                                                ''.join(f'    internal Label L{i};\n' for i in range(3)) +
                                                ''.join(f'    internal int N{i};\n' for i in range(6)) + '}\n')
        metrics, found = unityspec.quality(work, item)
        # Three CellKey fields plus the union's own factory result; the foundation's Label is not counted.
        self.assertEqual(metrics['variantMembers'], 4)
        self.assertTrue(any('自建数字或文本联合 CellKey' in f for f in found), found)

    def test_merge_rechecks_typed_rules_on_the_integration(self):
        root = 'Assets/Game/Scripts/'
        item = dict(id='T001-Grid', scope=[root + 'Gameplay/Grid/'], residue=True)
        integration = self.root / 'integration'
        grid = integration / root / 'Gameplay/Grid'
        grid.mkdir(parents=True)
        # A merge agent restored a deleted coercion helper so another item's caller compiles.
        (grid / 'Scalars.cs').write_text('static class Scalars {\n' + ''.join(f'    internal static int N{i};\n' for i in range(10)) +
                                         '    internal static bool Loose(ProtocolValue a, ProtocolValue b) => true;\n}\n')
        run = types.SimpleNamespace(settings=dict(profile=unityspec.PROFILE))
        with mock.patch.object(scheduler.merge, 'problems', return_value=[]):
            found = scheduler.merge_problems(run, item, integration)
            self.assertTrue(any('宽松运算' in f for f in found), found)
            self.assertEqual(scheduler.merge_problems(run, dict(item, residue=False), integration), [])

    def test_malformed_or_duplicate_meta_guid_fails_the_item(self):
        self.create()
        work = self.root / 'scratch'
        scheduler.workspace.clone(self.root / 'run2/integration', work)
        core = work / 'Assets/Game/Scripts/Gameplay/Core'
        core.mkdir(parents=True, exist_ok=True)
        (core / 'Pool.cs').write_text('class Pool {}\n')
        (core / 'Pool.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'c' * 33 + '\n')
        (core / 'Twin.cs').write_text('class Twin {}\n')
        (core / 'Twin.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'd' * 32 + '\n')
        (core / 'Copy.cs').write_text('class Copy {}\n')
        (core / 'Copy.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'd' * 32 + '\n')
        (work / 'GreaRewrite/REPORT.md').write_text('done\n')
        item = next(i for i in json.loads((self.root / 'run2/plan.json').read_text())['items'] if i['id'] == 'B1-Core')
        _, failures = unityspec.measure(work, item, dict(tween='keep'))
        self.assertTrue(any('没有有效的 guid' in f and 'Pool.cs.meta' in f for f in failures), failures)
        self.assertTrue(any('guid 重复' in f and 'Twin.cs.meta' in f for f in failures), failures)

    def test_await_leaving_the_main_thread_fails_and_self_overload_is_reported(self):
        self.create()
        work = self.root / 'scratch'
        scheduler.workspace.clone(self.root / 'run2/integration', work)
        core = work / 'Assets/Game/Scripts/Gameplay/Core'
        core.mkdir(parents=True, exist_ok=True)
        (core / 'Flow.cs').write_text('class Flow { async System.Threading.Tasks.Task A() { await B().ConfigureAwait(false); } '
                                      'object Read(LegacyValue key) => null; object Map => Read("_map"); }\n')
        (core / 'Flow.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'b' * 32 + '\n')
        (work / 'GreaRewrite/REPORT.md').write_text('done\n')
        item = next(i for i in json.loads((self.root / 'run2/plan.json').read_text())['items'] if i['id'] == 'B1-Core')
        metrics, failures = unityspec.measure(work, item, dict(tween='keep'))
        self.assertTrue(any('ConfigureAwait(false)' in f for f in failures), failures)
        self.assertEqual(metrics['selfOverloadCalls'], ['Assets/Game/Scripts/Gameplay/Core/Flow.cs: Read("...")'])

    def test_follow_up_reruns_the_phase_from_the_current_integration(self):
        self.create()
        run = self.root / 'run2'
        with self.assertRaisesRegex(Exception, 'REWRITE_ITEM_NOT_MERGED'):
            scheduler.follow_up(run, 'B1-Core', 'B1a-Early', 'Too early')
        self.assertNotIn('B1a-Early', (run / 'plan.json').read_text())
        self.assertEqual(scheduler.execute_all(run, phase='foundation')['counts'].get('merged'), 1)
        result = scheduler.follow_up(run, 'B1-Core', 'B1b-Fix', '验收发现：节点偏移。请修正。')
        self.assertEqual(result['phase'], 'foundation')
        plan = json.loads((run / 'plan.json').read_text())
        self.assertEqual([i['id'] for i in plan['items']][:2], ['B1-Core', 'B1b-Fix'])
        self.assertNotIn('foundation', scheduler.Run(run).state['phaseBases'])
        scheduler.execute_all(run, phase='foundation')
        prompt = next((run / 'items/B1b-Fix/logs').glob('prompt-*.md')).read_text()
        self.assertIn('验收发现：节点偏移', prompt)
        # The follow-up started from the integration that already holds B1-Core's merge (its own clone is
        # removed once merged, so look at the phase base it was cloned from).
        base = Path(scheduler.Run(run).state['phaseBases']['foundation']['path'])
        self.assertTrue((base / 'Assets/Game/Scripts/Gameplay/Core/RoundB1Core.cs').is_file())

    def test_resolve_marks_a_hand_applied_item_merged(self):
        self.create()
        run = self.root / 'run2'
        head = scheduler.workspace.head(run / 'integration')
        scheduler.resolve(run, 'B1-Core', head[:10], 'applied by hand')
        entry = scheduler.Run(run).state['items']['B1-Core']
        self.assertEqual((entry['status'], entry['mergedCommit']), ('merged', head))
        with self.assertRaises(Exception):
            scheduler.resolve(run, 'B1-Core', 'deadbeef', 'x')

    def test_spec_rejects_protected_scope_and_bad_ids(self):
        bad = json.loads(self.spec.read_text())
        bad['items'][0]['scope'] = ['Packages/x/']
        self.spec.write_text(json.dumps(bad))
        with self.assertRaises(Exception):
            self.create()


if __name__ == '__main__':
    unittest.main()


class SerializedTypesTest(unittest.TestCase):
    def test_managed_references_follow_their_types_into_new_assemblies(self):
        from grea.development.rewrite import serialized_types
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            code = root / 'Assets/Game/Scripts/Bindings'
            code.mkdir(parents=True)
            (code / 'Values.cs').write_text('namespace Grea { public abstract class Authored { '
                                            '[System.Serializable] public sealed class ButtonValues : Authored { public bool on; } } }\n')
            (code / 'Grea.Bindings.asmref').write_text('{"reference": "Grea.Scene"}')
            (root / 'Assets/Plain.cs').write_text('namespace Grea { class Plain { class Inner {} } }\n')
            prefab = root / 'Assets/Thing.prefab'
            prefab.write_text('references:\n  RefIds:\n  - rid: 1\n    type: {class: Authored/ButtonValues, ns: Grea, asm: Assembly-CSharp}\n'
                              '  - rid: 2\n    type: {class: Plain/Inner, ns: Grea, asm: Assembly-CSharp}\n'
                              '  - rid: 3\n    type: {class: , ns: , asm: }\n'
                              '  - rid: 4\n    type: {class: Gone, ns: Grea, asm: Old}\n')
            types = serialized_types.declared_types(root)
            self.assertEqual(types[('Grea', 'Authored/ButtonValues')], {'Grea.Scene'})
            self.assertEqual(types[('Grea', 'Plain/Inner')], {'Assembly-CSharp'})
            result = serialized_types.migrate(root)
            self.assertEqual((result['files'], result['references']), (1, 1))
            self.assertEqual(result['unresolved'], {'Grea.Gone': []})
            text = prefab.read_text()
            self.assertIn('{class: Authored/ButtonValues, ns: Grea, asm: Grea.Scene}', text)
            self.assertIn('{class: Plain/Inner, ns: Grea, asm: Assembly-CSharp}', text)
            self.assertEqual(serialized_types.migrate(root)['references'], 0)


class ScratchIndexTest(unittest.TestCase):
    def test_changes_do_not_write_under_git(self):
        """An agent sandbox may forbid writes under .git; measuring a workspace must still list its changes."""
        from grea.development.rewrite import measure, workspace
        with tempfile.TemporaryDirectory() as temp:
            work = Path(temp) / 'work'
            (work / 'Assets').mkdir(parents=True)
            (work / 'Assets' / 'Kept.cs').write_text('class Kept {}\n')
            (work / 'Assets' / 'Old.cs').write_text('class Old { int a; int b; int c; }\n')
            workspace.init(work)
            workspace.git(work, 'add', '-A')
            workspace.git(work, 'commit', '--quiet', '-m', 'base')
            (work / 'Assets' / 'Old.cs').rename(work / 'Assets' / 'New.cs')
            (work / 'Assets' / 'Added.cs').write_text('class Added {}\n')
            git_dir = work / '.git'
            modes = {p: p.stat().st_mode for p in [git_dir, *git_dir.rglob('*')] if p.is_dir()}
            try:
                for p in modes:
                    p.chmod(0o555)
                rows = measure.changes(work)
            finally:
                for p, mode in modes.items():
                    p.chmod(mode)
            self.assertEqual(sorted((r['status'], r['path']) for r in rows), [('A', 'Assets/Added.cs'), ('R', 'Assets/New.cs')])
            self.assertEqual(workspace.git(work, 'diff', '--cached', '--name-only').stdout, '')
