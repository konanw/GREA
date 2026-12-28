"""Every failed check is reported under a cause that says what it means and what to do."""
import re
from pathlib import Path

from grea.recovery.editor.outcome_categories import BY_CODE, CATEGORIES, FIRST, categorise, category, subject
from grea.recovery.editor.native_outcome import open_work

SOURCE = Path(__file__).resolve().parents[3] / 'src/grea/recovery'


def test_one_missing_component_is_one_object_however_many_checks_it_fails():
    name = 'ui:panel#2/components/0'
    rows = [dict(code=code, sourceId=name, message='x') for code in
            ('COMPONENT_NOT_IMPORTED', 'STATIC_PRESENTATION_READBACK_INCOMPLETE', 'COMPONENT_SCENE_OWNER_JOIN_MISSING')]
    entry, = categorise(rows, {name: dict(sourceType='cc.Label')})
    assert (entry['code'], entry['count'], entry['checks']) == ('COMPONENT_NOT_CONVERTED', 1, 3)
    assert entry['types'] == {'cc.Label': 1} and entry['visible'] == 1 and entry['examples'] == [name]
    assert entry['effect'] and entry['action'] and entry['message'].startswith(entry['title'])


def test_a_field_finding_is_about_the_component_that_holds_the_field():
    owner = 'ui:panel'
    for message, expected in (
            ('Static object reference differs: ui:panel#1/components/1/mask', 'ui:panel#1/components/1'),
            ('Saved carrier identity, disabled policy or fields differ: ui:panel#1/components/1', 'ui:panel#1/components/1'),
            ('Persistent reference identity differs: ui:panel#126/lights[0]', 'ui:panel#126'),
            ('Static object reference differs: ui:panel#3/instance/aB+/c/ui:item#7/components/0/icon', 'ui:panel#3/instance/aB+/c/ui:item#7/components/0')):
        assert subject(dict(code='STATIC_FIELD_NATIVE_MISMATCH', sourceId=owner, message=message)) == expected


def test_a_saved_script_with_an_empty_field_is_not_a_missing_component():
    name = 'ui:panel#1/components/1'
    rows = [dict(code='SOURCE_COMPONENT_WITHOUT_NATIVE_DISPOSITION', sourceId=name, message='x'),
            dict(code='STATIC_FIELD_NATIVE_MISMATCH', sourceId='ui:panel', message='Static object reference differs: ' + name + '/icon')]
    saved = {name: dict(sourceType='a1b2c', representation='disabled-source-data-carrier')}
    entry, = categorise(rows, saved)
    assert entry['code'] == 'REFERENCE_EMPTY' and entry['types'] == {'自定义脚本': 1}
    assert categorise(rows)[0]['code'] == 'COMPONENT_NOT_CONVERTED'  # Without a saved script the component itself is missing.


def test_the_content_a_saved_component_lacks_decides_its_cause():
    row = dict(code='NATIVE_STATIC_FIELD_READBACK_INCOMPLETE', sourceId='a#1', message='x')
    found = lambda gap: categorise([row], {'a#1': dict(sourceType='cc.Sprite', evidenceGap=gap)})[0]['code']
    assert [found(gap) for gap in ('sprite-missing', 'text-differs', None)] == ['ASSET_NOT_RECOVERED', 'TEXT_DIFFERS', 'CONTENT_DIFFERS']


def test_an_unknown_code_keeps_its_name():
    entry, = categorise([dict(code='SOMETHING_NEW', location='x', message='m')])
    assert entry['code'] == 'UNEXPECTED' and entry['codes'] == {'SOMETHING_NEW': 1}


def test_every_code_the_editor_and_the_verifier_write_has_a_cause():
    """A new check must be given a cause here before it can reach a report."""
    written = set()
    for name in ('UnityImporter.cs', 'UnitySubstitutes.cs', 'UnityNativeControls.cs', 'UnityNativeAnimations.cs', 'NativeSpineControls.cs'):
        text = (SOURCE / 'targets' / name).read_text(encoding='utf-8')
        written.update(re.findall(r'diagnostics\??\.Add\(\$?"([A-Z][A-Z0-9_]+)', text))
    for name in ('prefab/prefab_component_coverage.py', 'unity/unity_scroll_evidence.py', 'targets/dynamic_ui.py',
                 'prefab/static/prefab_static_readback.py', 'editor/native_readback_contract.py'):
        text = (SOURCE / name).read_text(encoding='utf-8')
        written.update(re.findall(r'''(?:diagnostic|issue)\(\s*['"]([A-Z][A-Z0-9_]+)['"]''', text))
    for name, start in (('targets/unity.py', 'def close('), ('targets/prefabs.py', 'def verify_native_relationships(')):
        text = (SOURCE / name).read_text(encoding='utf-8')
        written.update(re.findall(r"diagnostic\('([A-Z][A-Z0-9_]+)'", text[text.index(start):]))
    # Follow-up work and notes that never count as a failed check.
    written -= {'SOURCE_GAPS', 'LABEL_LINE_METRICS_REQUIRE_REFERENCE', 'BITMAP_QUAD_READBACK_MISMATCH', 'NATIVE_TTF_LINEBOX_HEIGHT',
                'PICTURE_SCALED_DOWN', 'EDITOR_NOT_RUN', 'SPINE_DYNAMIC_BEHAVIOR_INCOMPLETE', 'ANIMATION_DYNAMIC_CURVES_NOT_LOWERED'}
    assert len(written) > 60
    assert sorted(code for code in written if category(dict(code=code)) == 'UNEXPECTED') == []


def test_the_tables_name_the_same_causes():
    assert set(BY_CODE.values()) | {'UNEXPECTED'} == set(CATEGORIES) == set(FIRST)


def test_substitutes_and_switched_off_controls_are_open_work():
    rows = [dict(sourceType='cc.Label', representation='substitute-component'), dict(sourceType='cc.Canvas', representation='substitute-component'),
            dict(sourceType='cc.Toggle', representation='native-component', disabledReason='static-toggle-business-safety')]
    assert [(row['code'], row['count']) for row in open_work(rows)] == [('SUBSTITUTE_COMPONENTS', 1), ('CONTROLS_WAIT_FOR_CODE', 1)]
