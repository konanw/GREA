import json
import shutil
from pathlib import Path

import pytest

from grea.development.rewrite import lifted_residue, scheduler, serialized_layout, unityspec, workspace

VIEW = 'Assets/Presentation/View.cs'
VIEW_GUID = 'a' * 32
DATA_GUID = 'b' * 32
MOVE_GUID = 'c' * 32

VIEW_SOURCE = """using UnityEngine;
using UnityEngine.Serialization;
using Count = System.Int32;
using System.Collections.Generic;
namespace Fixture;
public partial class View : Root
{
    [SerializeField, FormerlySerializedAs("early" + "Count")] private Count count;
    public int removed;
    public int amount;
    [SerializeField] public int marked;
    public List<NestedData> data;
    [SerializeReference] private object managed;
    [System.NonSerialized] public int ignored;
    public Dictionary<string, int> unsupported;
    public static int unused;
    public readonly int constantLayoutIrrelevant = 1;
    public int Property { get; set; }
    [field: SerializeField] public int StoredProperty { get; set; }
    [System.Serializable] public struct NestedData { public Payload item; }
}
"""
ROOT_SOURCE = """using UnityEngine;
namespace Fixture;
public class Root : MonoBehaviour { [SerializeField] private int inherited; }
"""
PAYLOAD_SOURCE = """namespace Fixture;
[System.Serializable] public partial class Payload { public int first; }
[System.Serializable] public class DynamicData { public int dynamicValue; }
"""


def write(root, rel, text):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding='utf-8')
    return path


def metadata(project, rel, guid):
    write(project, rel + '.meta', f'fileFormatVersion: 2\nguid: {guid}\n')


def project(root):
    write(root, 'Assets/Models/Models.asmdef', json.dumps(dict(name='Models')))
    metadata(root, 'Assets/Models/Models.asmdef', DATA_GUID)
    write(root, 'Assets/Presentation/Presentation.asmdef', json.dumps(dict(name='Presentation', references=['GUID:' + DATA_GUID])))
    metadata(root, 'Assets/Presentation/Presentation.asmdef', MOVE_GUID)
    write(root, VIEW, VIEW_SOURCE)
    metadata(root, VIEW, VIEW_GUID)
    write(root, 'Assets/Presentation/Root.cs', ROOT_SOURCE)
    write(root, 'Assets/Models/Payload.cs', PAYLOAD_SOURCE)
    write(root, 'Assets/Models/Payload.Part.cs', 'namespace Fixture; public partial class Payload { public float second; }')
    write(root, 'Assets/View.prefab', '%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n'
          f'  m_Script: {{fileID: 11500000, guid: {VIEW_GUID}, type: 3}}\n'
          '  references:\n    RefIds:\n    - rid: 1\n      type: {class: DynamicData, ns: Fixture, asm: Models}\n')
    return root


def test_default_lifted_residue_counts_owners_and_deduplicates_scopes(tmp_path):
    root = project(tmp_path)
    write(root, 'Assets/Outside.cs', 'greaStateValue999')
    write(root, 'Assets/Bridge/Presentation.asmref', json.dumps(dict(reference='GUID:' + MOVE_GUID)))
    folder_script = 'Assets/Bridge/Second.cs'
    write(root, folder_script, '@greaStateValue1 = greaAlias2 + greaPhi3;\n'
          'GreaGap GreaInstanceField14 GreaWasmFloat32 recoveredBacking_value\n'
          'throw new NotSupportedException("GREA unrecovered source method 2");\n'
          'using static global::Grea.Recovery.SourceHostCallsabcde;\n')
    result = lifted_residue.inspect(root, scopes=['Assets/Bridge/', folder_script])
    assert (result['status'], result['files'], result['lines'], result['matches']) == ('partial', 1, 4, 10)
    assert result['assemblies'][0]['name'] == 'Presentation'
    assert result['assemblies'][0]['topFiles'] == [{'path': folder_script, 'matches': 10}]
    assert {row['line'] for row in result['examples']} == {1, 2, 3, 4}
    assert lifted_residue.inspect(root)['matches'] == 11


def test_lifted_residue_overrides_and_reasoned_exceptions(tmp_path):
    write(tmp_path, 'A.cs', 'greaAlias1 Custom Custom')
    write(tmp_path, 'B.cs', 'greaAlias2 Custom')
    pattern = r'\bCustom\b'
    allowed = [dict(path='A.cs', pattern=pattern, reason='Preserve the provider adapter until its replacement.')]
    result = lifted_residue.inspect(tmp_path, config=dict(liftedResidueAllowed=allowed),
                                    settings=dict(liftedResiduePatterns=[pattern]))
    assert (result['matches'], result['allowedMatches']) == (1, 2)
    assert result['exceptions'] == [dict(allowed[0], matches=2)]
    assert result['examples'][0]['path'] == 'B.cs'
    assert lifted_residue.inspect(tmp_path, scopes=['A.cs'],
                                  config=dict(liftedResiduePatterns=[pattern], liftedResidueAllowed=allowed))['status'] == 'ok'


@pytest.mark.parametrize('config', [
    {'liftedResiduePatterns': ['(']},
    {'liftedResiduePatterns': []},
    {'liftedResiduePatterns': ['x'], 'liftedResidueAllowed': [{'path': 'A.cs', 'pattern': 'x', 'reason': '  '}]},
    {'liftedResiduePatterns': ['x'], 'liftedResidueAllowed': [{'path': '../A.cs', 'pattern': 'x', 'reason': 'testing'}]},
    {'liftedResiduePatterns': ['x'], 'liftedResidueAllowed': [{'path': 'A.cs', 'pattern': 'y', 'reason': 'testing'}]},
])
def test_lifted_residue_rejects_invalid_rules(tmp_path, config):
    with pytest.raises(ValueError):
        lifted_residue.inspect(tmp_path, config=config)


def test_layout_keeps_partial_nested_managed_and_inherited_fields(tmp_path):
    baseline = project(tmp_path / 'baseline')
    external = '9' * 32
    write(baseline, 'Assets/Plugin.prefab', '%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n'
          f'  m_Script: {{fileID: -23, guid: {external}, type: 3}}\n')
    current = tmp_path / 'current'
    shutil.copytree(baseline / 'Assets', current / 'Assets', ignore=shutil.ignore_patterns('*.prefab'))
    # Preserve identity across a folder move through an asmref. Change order and source spelling, but not field types.
    moved = 'Assets/Moved/View.cs'
    write(current, 'Assets/Moved/Presentation.asmref', json.dumps(dict(reference='GUID:' + MOVE_GUID)))
    new = VIEW_SOURCE.replace('private Count count;', 'private int count;').replace('    public int amount;\n', '')
    new = new.replace('    public int removed;', '    public int amount;\n    public int removed;\n    public int added;')
    new = new.replace('public int ignored;', 'public string ignored;')
    write(current, moved, new)
    (current / VIEW).unlink()
    (current / (VIEW + '.meta')).rename(current / (moved + '.meta'))
    report = tmp_path / 'layout.json'
    result = serialized_layout.compare(baseline, current, report_path=report)
    assert result['status'] == 'ok', result['changes']
    assert result['typesCompared'] == 4
    assert result['baselineCoverage']['mappedScriptGuids'] == 1
    assert result['assets']['unownedScriptGuids'] == {external: 1}
    assert [f['field'] for f in result['addedFields']] == ['added']
    layout = json.loads(report.read_text())['baselineLayout']
    view = next(t for t in layout if t['type'] == 'Fixture.View')
    assert {f['name'] for f in view['fields']} == {
        'count', 'removed', 'amount', 'marked', 'data', 'managed', 'inherited', '<StoredProperty>k__BackingField'}
    assert any(f['formerlySerializedAs'] == ['earlyCount'] for f in view['fields'])
    payload = next(t for t in layout if t['type'] == 'Fixture.Payload')
    assert {f['name'] for f in payload['fields']} == {'first', 'second'}


def test_layout_rejects_name_assembly_guid_and_field_changes(tmp_path):
    baseline = project(tmp_path / 'baseline')
    current = project(tmp_path / 'current')
    text = VIEW_SOURCE.replace('class View', 'class RenamedView').replace(
        '    public int removed;\n', '').replace('public int amount;', 'public long amount;')
    text = text.replace('private Count count;', 'private Count renamed;').replace(
        'FormerlySerializedAs("early" + "Count")', 'FormerlySerializedAs("count")')
    write(current, VIEW, text.replace('[SerializeField] public int marked;', 'public int marked;'))
    write(current, 'Assets/Presentation/Presentation.asmdef',
          json.dumps(dict(name='Moved', references=['Models'])))
    write(current, 'Assets/Models/Payload.Part.cs', 'namespace Fixture; public partial class Payload {}')
    write(current, 'Assets/Models/Payload.cs', PAYLOAD_SOURCE.replace('[System.Serializable] public partial', 'public partial'))
    # Change the GUID on a second, still identifiable type.
    config = 'Assets/Presentation/Configuration.cs'
    for root, value in ((baseline, 'd' * 32), (current, 'e' * 32)):
        write(root, config, 'namespace Fixture; public class Configuration : UnityEngine.ScriptableObject { public int value; }')
        metadata(root, config, value)
    write(baseline, 'Assets/Configuration.asset', '%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n'
          f'  m_Script: {{fileID: 11500000, guid: {"d" * 32}, type: 3}}\n')
    result = serialized_layout.compare(baseline, current)
    assert result['status'] == 'partial'
    problems = {(r['code'], r.get('type'), r.get('field')) for r in result['changes']}
    assert ('typeNameChanged', 'Fixture.View', None) in problems
    assert ('assemblyChanged', 'Fixture.View', None) in problems
    assert ('scriptGuidChanged', 'Fixture.Configuration', None) in problems
    assert ('fieldRenamed', 'Fixture.View', 'count') in problems
    assert ('fieldMissing', 'Fixture.View', 'removed') in problems
    assert ('fieldTypeChanged', 'Fixture.View', 'amount') in problems
    assert ('fieldAttributesChanged', 'Fixture.View', 'marked') in problems
    assert ('serializationKindChanged', 'Fixture.Payload', None) in problems
    assert ('fieldMissing', 'Fixture.Payload', 'second') in problems


def test_layout_rejects_code_only_baseline_and_removed_script(tmp_path):
    baseline = project(tmp_path / 'baseline')
    current = project(tmp_path / 'current')
    (current / VIEW).unlink()
    (current / (VIEW + '.meta')).unlink()
    result = serialized_layout.compare(baseline, current)
    assert any(r['code'] == 'typeMissing' and r['type'] == 'Fixture.View' for r in result['changes'])
    (baseline / 'Assets/View.prefab').unlink()
    with pytest.raises(ValueError, match='readable Unity YAML assets'):
        serialized_layout.compare(baseline, current)


def test_layout_snapshot_preserves_each_guid_of_a_partial_component(tmp_path):
    baseline = project(tmp_path / 'baseline')
    part = 'Assets/Presentation/View.Part.cs'
    part_guid = 'e' * 32
    write(baseline, part, 'namespace Fixture; public partial class View { public int additional; }')
    metadata(baseline, part, part_guid)
    write(baseline, 'Assets/Partial.prefab', '%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n'
          f'  m_Script: {{fileID: 11500000, guid: {part_guid}, type: 3}}\n')
    report = tmp_path / 'self.json'
    original = serialized_layout.compare(baseline, baseline, report_path=report)
    assert original['status'] == 'ok'
    assert original['baselineCoverage']['scriptBindings'] == 2
    current = tmp_path / 'current'
    shutil.copytree(baseline / 'Assets', current, ignore=shutil.ignore_patterns('*.prefab'))
    (current / Path(part).relative_to('Assets')).with_suffix('.cs.meta').unlink()
    result = serialized_layout.compare(report, current)
    assert result['status'] == 'partial'
    assert any(c['code'] == 'scriptBindingMissing' and c['guid'] == part_guid for c in result['changes'])


def test_round_spec_validates_gates_and_resolves_baseline_relative_to_spec(tmp_path):
    source = dict(schemaVersion=1, serializedLayoutBaseline='baseline', items=[
        dict(id='F001-Fixture', phase='feature', title='Fixture', goal='Rewrite it', scope=[VIEW],
             liftedResidue=True, serializedLayout=True, residue=False)])
    spec_file = write(tmp_path, 'spec.json', json.dumps(source))
    spec, _ = unityspec.read_spec(spec_file)
    assert Path(spec['serializedLayoutBaseline']) == tmp_path / 'baseline'
    source['items'][0]['liftedResidueAllowed'] = [dict(path=VIEW, pattern='missing', reason='example')]
    spec_file.write_text(json.dumps(source), encoding='utf-8')
    with pytest.raises(ValueError, match='active pattern'):
        unityspec.read_spec(spec_file)


def test_scheduler_rework_receives_both_failures_and_merges_fixed_item(tmp_path, monkeypatch):
    baseline = project(tmp_path / 'baseline')
    run_dir = tmp_path / 'run'
    integration = run_dir / 'integration'
    shutil.copytree(baseline / 'Assets', integration / 'Assets', ignore=shutil.ignore_patterns('*.prefab'))
    write(integration, 'GreaRewrite/compile_runtime.py', 'print("Build succeeded.")')
    workspace.baseline(integration, 'baseline')
    item = dict(id='F001-Fixture', phase='feature', kind='feature', title='Fixture', goal='Rewrite it',
                scope=[VIEW], liftedResidue=True, serializedLayout=True, residue=False)
    settings = dict(unityspec.DEFAULTS, profile=unityspec.PROFILE, serializedLayoutBaseline=str(baseline),
                    keepMergedWork=True, reworkLimit=1)
    write(run_dir, 'plan.json', json.dumps(dict(items=[item], settings=settings)))
    write(run_dir, 'state.json', json.dumps(dict(items={item['id']: dict(status='pending', attempts=0)}, merged=[])))
    prompts = []

    def launch(profile, work, logs, prompt, **options):
        prompts.append(prompt)
        text = (VIEW_SOURCE.replace('    public int removed;', '    public int greaAlias123;') if len(prompts) == 1
                else VIEW_SOURCE.replace('public int Property { get; set; }', 'public int Property => 42;'))
        write(work, VIEW, text)
        write(work, 'GreaRewrite/REPORT.md', '# Finished\n')
        return dict(usage={}, thread='fixture', minutes=0, exitCode=0, reason='done')

    monkeypatch.setattr(scheduler.agents, 'launch', launch)
    run = scheduler.Run(run_dir)
    scheduler.execute(run, item, integration)
    assert run.state['items'][item['id']]['status'] == 'merged'
    assert len(prompts) == 2
    assert 'greaAlias123' in prompts[1]
    assert '字段缺失' in prompts[1] and 'Fixture.View.removed' in prompts[1]
    verify = json.loads((run.item_dir(item['id']) / 'verify.json').read_text())
    assert verify['failures'] == []
    assert verify['metrics']['liftedResidue']['matches'] == 0
    assert verify['metrics']['serializedLayout']['status'] == 'ok'
