"""A fresh Unity-source run uses the existing scheduler and a per-assembly scoped gate."""
import json
from pathlib import Path
from unittest import mock

import pytest

from grea.development.rewrite import scheduler, unitysource, unitysource_index, unitysource_verify, workspace
from grea.kernel.errors import DevelopmentError

SCRIPTS = 'Assets/Game/Scripts/'
LIB = SCRIPTS + 'OriginalContracts/'
APP = SCRIPTS + 'OriginalClient/'
WINDOW = APP + 'MarketWindow.cs'
PART = APP + 'MarketWindow.Fields.cs'
BASE = LIB + 'BaseView.cs'
PLAIN = LIB + 'Ledger.cs'
SHARED = APP + 'SharedView.cs'
LEGACY = APP + 'OldHost.cs'
RECOVERY_HELPER = APP + 'GreaRuntime/GreaGap.cs'
GUID = '1' * 32
SHARED_GUID = '2' * 32
DATA_GUID = '3' * 32
BASE_GUID = '4' * 32
PART_GUID = '5' * 32
YAML = '%%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n  m_Script: {fileID: 11500000, guid: %s, type: 3}\n'


def put(root, path, content):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding='utf-8')
    return target


@pytest.fixture
def source_project(tmp_path):
    project = tmp_path / 'source'
    editor = tmp_path / 'Editor'
    (editor / 'Data/Managed/UnityEngine').mkdir(parents=True)
    contract = put(project, LIB + 'Contracts.asmdef', json.dumps(dict(name='Original.Contracts')))
    put(project, contract.relative_to(project).as_posix() + '.meta', 'guid: ' + 'a' * 32 + '\n')
    put(project, APP + 'Client.asmdef', json.dumps(dict(name='Original.Client', references=['GUID:' + 'a' * 32])))
    put(project, 'Assets/Alias/Contracts.asmref', json.dumps(dict(reference='Original.Contracts')))
    put(project, 'Assets/Alias/Utility.cs', 'namespace Sample { public class Utility {} }\n')
    put(project, LIB + 'Engine.cs', '''namespace UnityEngine {
public class MonoBehaviour {} public class ScriptableObject {}
public class SerializeField : System.Attribute {} public class SerializeReference : System.Attribute {}
}''')
    put(project, BASE, '''using UnityEngine; namespace Sample {
public abstract class BaseView : MonoBehaviour {
    [SerializeField] private int savedId;
    public static int Ignored;
    [System.NonSerialized] public int transient;
}
}
''')
    put(project, BASE + '.meta', 'guid: ' + BASE_GUID + '\n')
    put(project, PLAIN, 'namespace Sample { public class Ledger { public int Count; } }')
    put(project, WINDOW, '''using Sample;
namespace Demo.Store {
public partial class MarketWindow : BaseView {
    public int count;
    public Ledger Read() { int greaStateValue1 = 2; return new Ledger { Count = greaStateValue1 }; }
}
}
''')
    put(project, PART, '''using UnityEngine;
namespace Demo.Store {
public partial class MarketWindow {
    [SerializeReference] private object data;
    [field: SerializeField] public int Rank { get; private set; }
#if INCLUDE_LABEL
    public string label;
#endif
}
}
''')
    put(project, PART + '.meta', 'guid: ' + PART_GUID + '\n')
    put(project, WINDOW + '.meta', 'guid: ' + GUID + '\n')
    put(project, APP + 'MarketDataMgr.cs', 'namespace Demo.Store { public class MarketDataMgr { } }\n')
    put(project, SHARED, 'namespace Demo.Shared { public class SharedView : UnityEngine.MonoBehaviour {} }')
    put(project, SHARED + '.meta', 'guid: ' + SHARED_GUID + '\n')
    data = APP + 'Settings.cs'
    put(project, data, 'namespace Demo.Store { public class Settings : UnityEngine.ScriptableObject {} }')
    put(project, data + '.meta', 'guid: ' + DATA_GUID + '\n')
    put(project, LEGACY, 'namespace Demo.Store { public class OldHost {} }')
    put(project, RECOVERY_HELPER, 'namespace Grea.Recovery { internal class GreaGap {} }')
    put(project, 'Assets/Unrelated/Other.cs', 'class Other { Undefined Missing; }\n')
    put(project, 'Assets/Scenes/First.unity', YAML % GUID + YAML % GUID)
    put(project, 'Assets/Settings.asset', YAML % DATA_GUID)
    for i in range(2):
        put(project, f'Assets/Widgets/Widget{i}.prefab', YAML % SHARED_GUID)
    return project, editor


@pytest.fixture
def source_run(source_project, tmp_path):
    project, editor = source_project
    spec = put(tmp_path, 'override.json', json.dumps({
        'schemaVersion': 1, 'groups': {'Shop': {'phase': 'feature', 'members': ['Original.Client::Demo.Store.MarketWindow',
                                                                              'Demo.Store.MarketDataMgr']}},
        'keep': ['Assets/Alias/'], 'remove': [LEGACY],
    }))
    output = tmp_path / 'run'
    result = unitysource.create(project, output, unity_editor=editor, spec=spec, defines=['INCLUDE_LABEL'],
                                settings=dict(commonPrefabs=2, minItemLines=3, maxItemLines=30, compileSlots=1))
    assert result['status'] == 'ok'
    return scheduler.Run(output)


def test_fresh_source_plan_and_reference_contract(source_run):
    run = source_run
    index_path = Path(run.plan['sourceIndex'])
    inventory = json.loads(index_path.read_text())
    store = next(i for i in run.items.values() if i['groups'] == ['Shop'])
    shell, = [inventory['shells'][n] for n in store['componentShells']]
    assert [p for p in store['sourceFiles'] if 'MarketWindow' in p] == [PART, WINDOW]
    assert store['phase'] == 'feature'
    assert {f['name'] for f in shell['fields']} == {'count', 'data', 'savedId', '<Rank>k__BackingField', 'label'}
    assert shell['assets'] == {'Assets/Scenes/First.unity': 2}
    assert shell['path'] == WINDOW
    assert shell['guid'] == GUID
    assert shell['kind'] == 'MonoBehaviour'
    assert PLAIN in inventory['files'][WINDOW]['references']
    assert inventory['files']['Assets/Alias/Utility.cs']['assembly'] == 'Original.Contracts'
    assert any(i['phase'] == 'core' and SHARED in i['sourceFiles'] for i in run.items.values())
    assert any(s['kind'] == 'ScriptableObject' and s['assets'] == {'Assets/Settings.asset': 1} for s in inventory['shells'])
    assert run.plan['baselineErrors'] == 1
    assert set(run.items['R001-Removal']['removedPaths']) == {LEGACY, RECOVERY_HELPER}
    assert all(i['gate'] == 'scoped' for i in run.items.values())
    assert not (run.path / 'base/Assets/Scenes/First.unity').exists()
    assert (index_path.parent / WINDOW).stat().st_mode & 0o222 == 0
    assert workspace.head(run.path / 'base') == workspace.head(run.path / 'integration') == run.plan['baseCommit']
    prompt = scheduler.template('feature-prompt.md', store, run.settings)
    assert all(word in prompt for word in (GUID, 'Sample.BaseView.savedId', str(index_path.parent / WINDOW), 'self_check.py'))
    assert 'Build succeeded.' not in prompt


def test_scheduler_seeds_and_merges_foundation_with_an_outside_error(source_run):
    run = source_run
    feature = next(i for i in run.items.values() if i['groups'] == ['Shop'])

    def finish(profile, work, logs, prompt, **options):
        put(work, 'GreaRewrite/REPORT.md', '# Synthetic rewrite')
        if '改写项 C0' in prompt:
            put(work, SHARED, (work / SHARED).read_text().replace('{}', '{ public int ViewOrder => 1; }'))
        elif f'改写项 {feature["id"]}' in prompt:
            put(work, WINDOW, (work / WINDOW).read_text().replace('greaStateValue1', 'initialCount'))
        return dict(thread=None, usage={}, minutes=0, exitCode=0, reason=None)

    with mock.patch.object(scheduler.agents, 'available', return_value=True), \
            mock.patch.object(scheduler.agents, 'launch', side_effect=finish) as launch:
        assert scheduler.execute_all(run.path, phase='core')['counts'] == {'pending': len(run.items)}
        launch.assert_not_called()
        out = scheduler.execute_all(run.path, limit=1)
        assert out['counts']['merged'] == 1, out
        out = scheduler.execute_all(run.path, phase='core')
        assert out['counts']['merged'] == 2, out
        out = scheduler.execute_all(run.path, phase='feature', only=[feature['id']])
    assert out['counts']['merged'] == 3, out
    assert 'initialCount' in (run.path / 'integration' / WINDOW).read_text()
    assert all((run.path / 'integration' / p).is_file() for p in unitysource.layer_paths().values())
    applied = scheduler.merge.apply(run.path, run.plan['project'], dry_run=True)
    assert applied['counts']['A'] == 10


def test_shell_and_removal_guards_use_original_contract(source_run):
    run = source_run
    foundation = run.items['B001-Foundation']
    work = run.path / 'integration'
    unitysource.seed(work, foundation)
    workspace.git(work, 'add', '-A')
    workspace.git(work, 'commit', '-qm', 'foundation')
    store = next(i for i in run.items.values() if i['groups'] == ['Shop'])
    original = (work / WINDOW).read_text()
    put(work, WINDOW, original.replace('int count', 'long count'))
    put(work, WINDOW + '.meta', 'guid: ' + 'f' * 32 + '\n')
    found = unitysource_verify.problems(work, store, run)
    assert any('类型/GUID 改变' in failure for failure in found)
    put(work, WINDOW + '.meta', 'guid: ' + GUID + '\n')
    assert any('MarketWindow.count' in f for f in unitysource_verify.problems(work, store, run))
    restored = original.replace('greaStateValue1', 'initialCount')
    put(work, WINDOW, restored)
    assert unitysource_verify.problems(work, store, run) == []
    put(work, BASE, (work / BASE).read_text().replace('savedId', 'relabeled'))
    assert any('BaseView.savedId' in f for f in unitysource_verify.problems(work, store, run))
    workspace.git(work, 'restore', '--', BASE)
    moved = SCRIPTS + 'Presentation/Shop/MarketWindow.cs'
    (work / moved).parent.mkdir(parents=True)
    (work / WINDOW).rename(work / moved)
    (work / (WINDOW + '.meta')).rename(work / (moved + '.meta'))
    assert unitysource_verify.problems(work, store, run) == []
    workspace.git(work, 'add', '-A')
    workspace.git(work, 'commit', '-qm', 'move the shell')
    put(work, moved, restored.replace('int count', 'long count'))
    assert any('MarketWindow.count' in f for f in unitysource_verify.problems(work, store, run))
    removal = run.items['R001-Removal']
    assert any('仍有明确要求删除' in f for f in unitysource_verify.problems(work, removal, run))


def test_features_override_and_invalid_or_ambiguous_selector(tmp_path):
    rows = {path: dict(path=path, assembly=assembly, lines=10, references=[], types=[
        dict(name='View', fullName='Example.View', ns='Example', nested=False, partial=False)])
        for path, assembly in ((APP + 'View.cs', 'Original.Client'), (LIB + 'View.cs', 'Original.Contracts'))}
    grouping = put(tmp_path, 'features.json', json.dumps({'Windows': ['Original.Client::Example.View']}))
    planned = unitysource.classify(rows, [], unitysource.units(rows), [APP], unitysource.read_overrides(grouping, None), 4)
    item, = planned
    assert (item['phase'], item['group'], item['reason']) == ('feature', 'Windows', 'override')
    with pytest.raises(DevelopmentError, match='Ambiguous type'):
        unitysource.classify(rows, [], unitysource.units(rows), [APP], ({}, ['View'], []), 4)
    with pytest.raises(DevelopmentError, match='component shell'):
        unitysource.classify(rows, [dict(declarations=[item['path']], baseDeclarations=[], assets={})],
                             unitysource.units(rows), [APP], ({}, [], ['assembly:Original.Client']), 4)
    with pytest.raises(DevelopmentError, match='safe name'):
        unitysource.read_overrides(put(tmp_path, 'bad.json', '{"../escape":["View"]}'), None)


def test_compile_context_reads_matching_cached_player_refs_only(tmp_path):
    managed = tmp_path / 'Editor/Managed/UnityEngine'
    framework = put(tmp_path, 'Editor/UnityReferenceAssemblies/Runtime/mscorlib.dll', '')
    for folder, editor in [('BundleA.dag', False), ('BundleZ.dag', True)]:
        put(tmp_path, f'Library/Bee/artifacts/{folder}/Module.rsp',
            ('-define:UNITY_EDITOR\n' if editor else '') +
            f'-r:"Library/Bee/artifacts/{folder}/UnityWidget.ref.dll"\n'
            f'-r:"Library/Bee/artifacts/{folder}/OtherProject.ref.dll"\n-r:"{framework}"\n')
    context = unitysource.cached_compile_context(tmp_path, managed, [Path('UnityWidget.dll')], {'Module'})
    assert context == dict(cachedResponseSet='BundleA.dag', frameworkReferences=[str(framework)],
                           assemblyReferenceHints={'Module': ['UnityWidget']})


def test_duplicate_script_guids_fail_before_asset_grouping(source_project):
    project, _ = source_project
    put(project, SHARED + '.meta', 'guid: ' + GUID + '\n')
    candidates = [str(project / p) for p in (WINDOW, SHARED)]
    with pytest.raises(DevelopmentError, match='Duplicate script GUID'):
        unitysource_index.index(project, project, [dict(name='Client', files=candidates, projects=[])], [])


def test_source_root_and_output_cannot_cross_project_boundaries(source_project):
    project, editor = source_project
    with pytest.raises(DevelopmentError, match='project-relative Assets folder'):
        unitysource.root_paths(project, ['Assets/../'])
    with pytest.raises(DevelopmentError, match='outside the project'):
        unitysource.create(project, project / 'run', unity_editor=editor)
