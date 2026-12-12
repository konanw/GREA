from pathlib import Path

import pytest

from grea.features.project import source_assembly as sa
from grea.kernel.io import write_json
from grea.recovery.code.wasm.corpus_replay import hash_file


def converted(tmp_path):
    """A converted project: one relocated field-schema script and two quarantined original script slots."""
    project = tmp_path/'project'
    scripts = project/'Assets/Game/Scripts'
    (scripts/'GameLogic').mkdir(parents=True)
    field = scripts/'GameLogic/Shop/ShopView.cs'
    field.parent.mkdir(parents=True)
    field.write_text('public class ShopView : UnityEngine.MonoBehaviour { public int price; }')
    Path(str(field)+'.meta').write_text('guid: ' + '1'*32 + '\n')
    preserved = project/'SourceRecovery/Code/Provider/Assets/Scripts/GameLogic/Audio'
    preserved.mkdir(parents=True)
    for name, g in (('AudioEntity.cs', '2'), ('Missing.cs', '3')):
        (preserved/name).write_text('// quarantined')
        (preserved/(name+'.meta')).write_text('guid: ' + g*32 + '\n')
    write_json(project/'Analysis/Code/unity-code-quarantine.json', dict(providerCode=[
        dict(source='Assets/Scripts/GameLogic/Audio/'+n, preserved='SourceRecovery/Code/Provider/Assets/Scripts/GameLogic/Audio/'+n,
             state='quarantined') for n in ('AudioEntity.cs', 'Missing.cs')] + [
        dict(source='Assets/Editor/Patch.cs', preserved='SourceRecovery/Code/Provider/Assets/Editor/Patch.cs', state='quarantined')]))
    write_json(project/'Analysis/Mappings/unity-relocation.json', dict(moves=[dict(
        kind='script', source='Assets/Scripts/GameLogic/Shop/ShopView.cs', target='Assets/Game/Scripts/GameLogic/Shop/ShopView.cs')]))
    known = {'Assets/Game/Scripts/GameLogic/Shop/ShopView.cs': hash_file(field)}
    return project, known


def source(tmp_path, rel, text):
    path = tmp_path/'replay'/rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    return Path(rel), path, hash_file(path)


def test_scripts_root_must_match_the_conversion_relocation(tmp_path):
    project, _ = converted(tmp_path)
    assert sa.scripts_root_of(project, 'Assets/Game/Scripts/') == 'Assets/Game/Scripts'
    with pytest.raises(ValueError, match='relocated elsewhere'):
        sa.scripts_root_of(project, 'Assets/Code')
    with pytest.raises(ValueError, match='Canonical'):
        sa.scripts_root_of(project, 'Assets/../Code')


def test_recovered_sources_take_the_quarantined_script_identity(tmp_path):
    project, known = converted(tmp_path)
    slots = sa.quarantined_slots(project)
    assert set(slots) == {'Assets/Scripts/GameLogic/Audio/AudioEntity.cs', 'Assets/Scripts/GameLogic/Audio/Missing.cs'}
    files = [source(tmp_path, 'Audio/AudioEntity.cs', 'public class AudioEntity : UnityEngine.ScriptableObject {}'),
             source(tmp_path, 'Shop/ShopView.cs', 'public class ShopView : UnityEngine.MonoBehaviour { public int price; void Start() {} }'),
             source(tmp_path, 'Pure/Rules.cs', 'public static class Rules {}')]
    definition = dict(predefined=False, asmdef=dict(name='GameLogic', references=['GameBase']))
    report = sa.place_assembly(project, 'Assets/Game/Scripts', 'GameLogic', files, known, slots, definition)
    root = project/'Assets/Game/Scripts/GameLogic'
    assert (root/'Audio/AudioEntity.cs.meta').read_text() == 'guid: ' + '2'*32 + '\n'
    assert (root/'Shop/ShopView.cs.meta').read_text() == 'guid: ' + '1'*32 + '\n'   # the converted script keeps its own meta
    assert 'void Start' in (root/'Shop/ShopView.cs').read_text()
    assert not (root/'Pure/Rules.cs.meta').exists()                                     # Unity assigns a new identity
    assert report['restoredSlots'] == 1 and report['files'] == 3
    assert report['replacedDeclarations'] == ['Assets/Game/Scripts/GameLogic/Shop/ShopView.cs']
    assert sa.document(root/'GameLogic.asmdef')['name'] == 'GameLogic'


def test_occupied_non_generated_source_and_nested_definitions_are_rejected(tmp_path):
    project, known = converted(tmp_path)
    hand = project/'Assets/Game/Scripts/GameLogic/Shop/ShopView.cs'
    hand.write_text('// edited by hand')
    files = [source(tmp_path, 'Shop/ShopView.cs', 'public class ShopView {}')]
    definition = dict(predefined=False, asmdef=dict(name='GameLogic'))
    with pytest.raises(ValueError, match='not a generated declaration'):
        sa.place_assembly(project, 'Assets/Game/Scripts', 'GameLogic', files, known, {}, definition)
    project2, known2 = converted(tmp_path/'b')
    (project2/'Assets/Game/Scripts/GameLogic/Shop/Inner.asmdef').write_text('{"name":"Inner"}')
    with pytest.raises(ValueError, match='Nested assembly definition'):
        sa.place_assembly(project2, 'Assets/Game/Scripts', 'GameLogic', [], known2, {}, definition)


def test_generated_declaration_of_an_already_declared_type_keeps_the_original_file(tmp_path):
    project, known = converted(tmp_path)
    before = (project/'Assets/Game/Scripts/GameLogic/Shop/ShopView.cs').read_bytes()
    files = [source(tmp_path, 'DeclarationClosure/Shop.ShopView.cs', 'public class ShopView { /* declaration only */ }')]
    report = sa.place_assembly(project, 'Assets/Game/Scripts', 'GameLogic', files, known, {}, dict(predefined=False, asmdef=dict(name='GameLogic')))
    assert report['retainedDeclarations'] == ['Assets/Game/Scripts/GameLogic/Shop/ShopView.cs'] and report['files'] == 0
    assert (project/'Assets/Game/Scripts/GameLogic/Shop/ShopView.cs').read_bytes() == before


def test_predefined_assembly_has_no_definition_and_cannot_sit_inside_another(tmp_path):
    project, known = converted(tmp_path)
    (project/'Assets/Game/Scripts/Outer.asmdef').write_text('{"name":"Outer"}')
    files = [source(tmp_path, 'Boot.cs', 'class Boot {}')]
    with pytest.raises(ValueError, match='inside another assembly'):
        sa.place_assembly(project, 'Assets/Game/Scripts', 'Assembly-CSharp', files, known, {}, dict(predefined=True, unsafe=True))


def test_superseded_root_moves_only_generated_declarations(tmp_path):
    project, known = converted(tmp_path)
    spine = project/'Assets/Game/Scripts/Spine'
    spine.mkdir()
    (spine/'Spine.asmdef').write_text('{"name":"Spine"}')
    stub = spine/'SkeletonGraphic.cs'
    stub.write_text('public class SkeletonGraphic {}')
    known['Assets/Game/Scripts/Spine/SkeletonGraphic.cs'] = hash_file(stub)
    moved = sa.supersede(project, 'Assets/Game/Scripts', 'Assets/Game/Scripts/Spine', known)
    assert moved['preserved'] == 'SourceRecovery/Code/ReplacedByProvider/Assets/Game/Scripts/Spine'
    assert not spine.exists() and (project/moved['preserved']/'SkeletonGraphic.cs').is_file()
    other = project/'Assets/Game/Scripts/Other'
    other.mkdir()
    (other/'Hand.cs').write_text('class Hand {}')
    with pytest.raises(ValueError, match='non-generated source'):
        sa.supersede(project, 'Assets/Game/Scripts', 'Assets/Game/Scripts/Other', known)
    with pytest.raises(ValueError, match='below the scripts root'):
        sa.supersede(project, 'Assets/Game/Scripts', 'Assets/Elsewhere', known)


def test_unsafe_code_switch_changes_exactly_one_player_setting(tmp_path):
    settings = tmp_path/'ProjectSettings/ProjectSettings.asset'
    settings.parent.mkdir()
    settings.write_bytes(b'PlayerSettings:\n  allowUnsafeCode: 0\n  other: 0\n')
    assert sa.allow_unsafe(tmp_path) is True
    assert settings.read_bytes() == b'PlayerSettings:\n  allowUnsafeCode: 1\n  other: 0\n'
    assert sa.allow_unsafe(tmp_path) is False
    settings.write_bytes(b'PlayerSettings:\n  other: 0\n')
    with pytest.raises(ValueError, match='Exactly one'):
        sa.allow_unsafe(tmp_path)


def test_overrides_of_editor_only_ui_virtuals_are_guarded(tmp_path):
    from grea.features.project.source_assembly import guard_editor_overrides
    text = ('public class Label : UnityEngine.UI.Text {\n'
            '    protected override void OnValidate() { base.@OnValidate(); var s = "}"; }\n'
            '    protected override void Reset() { if (x) { y(); } }\n'
            '    public override void Rebuild(int u) { }\n}\n')
    label = tmp_path/'Label.cs'
    label.write_text(text)
    assert [g['member'] for g in guard_editor_overrides([label])] == ['Reset', 'OnValidate']
    out = label.read_text()
    assert out.count('#if UNITY_EDITOR') == 2 and out.count('#endif') == 2
    assert '#if UNITY_EDITOR\n    protected override void OnValidate() { base.@OnValidate(); var s = "}"; }\n#endif' in out
    assert '#endif\n    public override void Rebuild' in out
    assert guard_editor_overrides([label]) == []   # already guarded
    # A recovered base that declares its own virtual Reset keeps runtime overrides of it.
    base = tmp_path/'Base.cs'
    base.write_text('public class Base { public virtual void Reset() { } }\n')
    item = tmp_path/'Item.cs'
    item.write_text('public class Item : Base {\n    protected override void Reset() { }\n}\n')
    assert guard_editor_overrides([base, item]) == []
