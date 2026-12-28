"""Components the compatibility code or a substitute shows, and components that live in a scene.

Each case starts from a complete readback that passes, then removes or changes one thing: the check has to find it.
"""
import copy

import pytest

from grea.recovery.prefab.prefab_component_coverage import assess
from grea.recovery.unity.unity_verification_contract import coverage_readback, unresolved_diagnostics

from .test_prefab_component_identity_coverage import GUID_A, GUID_B, fixture, source_component, target_component

NODE = 'asset:panel#1'


def runtime_label(**extra):
    source = source_component(kind='cc.Label', nativeType=None, convertible=False, text='x')
    return source, saved(source, 'UnityEngine.UI.Text', 'source-runtime-component', **extra)


def saved(source, native_type, representation, guid=GUID_A, local=10, **extra):
    bases = [native_type, 'UnityEngine.UI.Graphic', 'UnityEngine.Component', 'UnityEngine.Object']
    return target_component(dict(source, nativeType=native_type), guid, local, representation=representation, nativeBaseTypes=bases,
                            **dict(dict(sourceVisible=source['type'] != 'cc.Mask'), **extra))


def judged(sources, targets, change=lambda plan, readback: None, note=True):
    plan, readback = fixture(sources, targets)
    for rows in [readback['nodes'], *[owner['nodes'] for owner in readback['sourcePrefabs']]]:
        for node in rows:
            for physical in node['physicalComponents']:
                match = [row for row in targets if row['componentUuid'] == physical['componentUuid']]
                if match:
                    physical['nativeBaseTypes'] = list(match[0]['nativeBaseTypes'])
    readback['diagnostics'] = ['COMPONENT_NOT_IMPORTED: ' + row['sourceId'] + ' ' + row['type'] for row in sources] if note else []
    change(plan, readback)
    coverage = assess(dict(plan, diagnostics=[]), coverage_readback(readback), 'unity')
    return {row['code'] for row in unresolved_diagnostics(coverage['diagnostics'], coverage)['blocking']}


def everywhere(readback, change):
    """Apply a change to the component rows of every saved scope."""
    for rows in [readback['components'], readback['sceneComponents'], *[owner['components'] for owner in readback['sourcePrefabs']]]:
        for row in rows:
            change(row)


def test_a_component_the_compatibility_code_shows_is_imported():
    source, target = runtime_label()
    assert judged([source], [target]) == set()


@pytest.mark.parametrize('field,value,code', [
    ('nativeType', 'UnityEngine.UI.Image', 'NATIVE_COMPONENT_IDENTITY_MISMATCH'),  # A picture is no label.
    ('nativeType', 'Other.UnityEngine.UI.Text', 'NATIVE_COMPONENT_IDENTITY_MISMATCH'),
    ('nativeStaticFieldsVerified', False, 'NATIVE_STATIC_FIELD_READBACK_INCOMPLETE'),  # Its text differs.
    ('persistent', False, 'COMPONENT_PERSISTENT_IDENTITY_INCOMPLETE'),
    ('nativeEnabled', False, 'COMPONENT_NATIVE_ENABLED_MISMATCH'),
])
def test_a_changed_compatibility_component_is_found(field, value, code):
    source, target = runtime_label()

    def change(plan, readback):
        def edit(row):
            row[field] = value
            if field == 'nativeType':
                row['nativeBaseTypes'] = [value, 'UnityEngine.Component']
        everywhere(readback, edit)
    assert code in judged([source], [target], change)


def test_a_removed_component_is_reported_once_as_missing():
    source, target = runtime_label()

    def change(plan, readback):
        everywhere(readback, lambda row: row.update(status='unsupported', nativeType='', representation='no-verified-native-counterpart',
                                                    componentUuid=None, guid=None, localFileId=0, persistent=False, sourceIdentityVerified=False))
        for node in [*readback['nodes'], *readback['sourcePrefabs'][0]['nodes']]:
            node['physicalComponents'] = [row for row in node['physicalComponents'] if row['nativeType'] != 'UnityEngine.UI.Text']
            node['componentTypes'] = [row['nativeType'] for row in node['physicalComponents']]
    found = judged([source], [target], change)
    assert 'COMPONENT_NOT_IMPORTED' in found
    # The two saved scopes agree that it is missing, so their join adds nothing.
    assert not {'COMPONENT_TOP_LEVEL_MIRROR_MISSING', 'COMPONENT_SCENE_OWNER_JOIN_MISSING'} & found


def test_a_component_lost_without_a_note_is_found():
    source, target = runtime_label()

    def lost(plan, readback):
        everywhere(readback, lambda row: row.update(status='unsupported', nativeType='', representation='no-verified-native-counterpart',
                                                    componentUuid=None, guid=None, localFileId=0, persistent=False, sourceIdentityVerified=False))
    assert 'SOURCE_COMPONENT_WITHOUT_NATIVE_DISPOSITION' in judged([source], [target], lost, note=False)


def test_content_missing_only_in_the_saved_owner_is_found():
    source, target = runtime_label()

    def owner_only(plan, readback):
        for row in [*readback['components'], *readback['sourcePrefabs'][0]['components']]:
            row.update(nativeStaticFieldsVerified=False, evidenceGap='text-differs')
    assert 'NATIVE_STATIC_FIELD_READBACK_INCOMPLETE' in judged([source], [target], owner_only)


def test_greas_own_components_are_known_with_and_without_the_root_namespace():
    source = source_component(kind='cc.Widget', nativeType=None)
    for name, expected in (('NativeRectConstraints', set()), ('Grea.NativeRectConstraints', set()),
                           ('Game.NativeRectConstraints', {'NATIVE_COMPONENT_IDENTITY_MISMATCH'})):
        target = saved(source, name, 'native-component', sourceVisible=False)
        target['nativeBaseTypes'] = [name, 'UnityEngine.MonoBehaviour']
        found = judged([source], [target], note=False)
        assert found & {'NATIVE_COMPONENT_IDENTITY_MISMATCH'} == expected, (name, found)


def test_a_substitute_counts_only_where_one_was_planned():
    source = source_component(kind='cc.Label', nativeType=None, convertible=False, text='x', substitute=dict(kind='text', limits=[]))
    target = saved(source, 'UnityEngine.UI.Text', 'substitute-component')
    assert judged([source], [target]) == set()
    assert 'NATIVE_COMPONENT_IDENTITY_MISMATCH' in judged([dict(source, substitute=None)], [target])
    assert 'NATIVE_COMPONENT_IDENTITY_MISMATCH' in judged([dict(source, substitute=dict(kind='mask'))], [target])


def replaced(plan, readback, enabled=False, owner=GUID_A + ':10', kind='replaced-label'):
    for node in [*readback['nodes'], *readback['sourcePrefabs'][0]['nodes']]:
        uuid = GUID_B + ':77'
        node['physicalComponents'].append(dict(
            guid=GUID_B, localFileId=77, componentUuid=uuid, nativeType='TMPro.TextMeshProUGUI', persistent=True, enabledKnown=True,
            enabled=enabled, nativeBaseTypes=['TMPro.TextMeshProUGUI', 'UnityEngine.UI.Graphic'], sourceComponentIds=[], role='engine-auxiliary',
            auxiliaryKind=kind, auxiliaryOwnerComponentUuid=owner, identityOrigin='direct-observation', identityPath=[uuid]))
        node['componentTypes'].append('TMPro.TextMeshProUGUI')


def test_a_label_text_that_another_one_replaced_is_accounted_for():
    source, target = runtime_label()
    assert judged([source], [target], replaced) == set()


@pytest.mark.parametrize('change', [dict(enabled=True), dict(owner=GUID_B + ':5'), dict(kind='input-blocker-surface'), dict(kind='anything')])
def test_any_other_extra_graphic_is_found(change):
    source, target = runtime_label()
    assert 'COMPONENT_UNOWNED_NATIVE_GRAPHIC' in judged([source], [target], lambda plan, readback: replaced(plan, readback, **change))


def test_a_skeleton_renderer_belongs_to_the_component_that_plays_it():
    source = source_component(kind='sp.Skeleton', nativeType=None, convertible=False)
    target = saved(source, 'Grea.CreatorSpinePlayback', 'source-runtime-component')
    renderer = lambda **change: lambda plan, readback: replaced(plan, readback, kind='spine-graphic', **change)
    assert judged([source], [target], renderer(enabled=True)) == set()
    assert 'COMPONENT_UNOWNED_NATIVE_GRAPHIC' in judged([source], [target], renderer(enabled=False))  # It plays, but nothing is drawn.
    assert 'COMPONENT_UNOWNED_NATIVE_GRAPHIC' in judged([source], [target], renderer(enabled=True, owner=GUID_B + ':5'))


def test_a_cached_skeleton_without_a_frame_is_saved_with_its_renderer_off():
    source = source_component(kind='sp.Skeleton', nativeType=None, convertible=False)
    target = saved(source, 'Grea.CreatorSpinePlayback', 'source-runtime-component')
    renderer = lambda **change: lambda plan, readback: replaced(plan, readback, kind='cached-spine-graphic', **change)
    assert judged([source], [target], renderer(enabled=False)) == set()
    assert 'COMPONENT_UNOWNED_NATIVE_GRAPHIC' in judged([source], [target], renderer(enabled=True))
    assert 'COMPONENT_UNOWNED_NATIVE_GRAPHIC' in judged([source], [target], renderer(enabled=False, owner=GUID_B + ':5'))


def test_a_nested_prefab_component_is_known_by_its_own_step_of_the_path():
    source, target = runtime_label()

    def nested(plan, readback, own=True):
        for node in [*readback['nodes'], *readback['sourcePrefabs'][0]['nodes']]:
            for row in node['physicalComponents']:
                row['identityPath'] = [*(row['identityPath'] if own else []), GUID_B + ':900']
    assert judged([source], [target], nested) == set()
    assert 'COMPONENT_PHYSICAL_IDENTITY_INVALID' in judged([source], [target], lambda plan, readback: nested(plan, readback, own=False))


def in_a_scene(plan, readback):
    plan['sourceScenes'], plan['sourcePrefabs'] = plan['sourcePrefabs'], []
    readback['sourceScenes'], readback['sourcePrefabs'] = readback['sourcePrefabs'], []
    for node in readback['sourceScenes'][0]['nodes']:
        node['physicalObservationScope'] = 'saved-source-scene'


def test_a_saved_scene_owns_its_components():
    source, target = runtime_label()
    assert judged([source], [target], in_a_scene) == set()

    def unsaved(plan, readback):
        in_a_scene(plan, readback)
        readback['sourceScenes'] = []
    assert 'COMPONENT_OWNER_READBACK_MISSING' in judged([source], [target], unsaved)

    def unplanned(plan, readback):
        in_a_scene(plan, readback)
        plan['sourceScenes'] = []
    assert 'COMPONENT_SOURCE_OWNER_UNRESOLVED' in judged([source], [target], unplanned)


def test_a_toggle_is_off_only_where_the_plan_says_its_code_owns_it():
    source = source_component(kind='cc.Toggle', nativeType=None, staticToggleBinding=True)
    target = saved(source, 'UnityEngine.UI.Toggle', 'native-component', status='disabled', nativeEnabled=False, sourceVisible=False,
                   disabledReason='static-toggle-business-safety')
    assert judged([source], [target], note=False) == set()
    other = copy.deepcopy(source)
    other.pop('staticToggleBinding')
    assert 'NATIVE_DISABLED_REASON_UNPROVEN' in judged([other], [target], note=False)


def test_a_widget_moves_a_prefab_root_only_along_the_axes_it_aligns():
    from grea.recovery.targets.unity import widget_root_position
    left, top = 8, 1
    assert widget_root_position([1, 2, 3], [50, 60, 70], left) == [50, 2, 3]
    assert widget_root_position([1, 2, 3], [50, 60, 70], left | top) == [50, 60, 3]
    assert widget_root_position([1, 2, 3], [50, 60, 70], 0) == [1, 2, 3]
    assert widget_root_position([1, 2, 3], None, left) == [1, 2, 3]


def test_a_component_unity_cannot_switch_off_needs_no_state():
    source = source_component(kind='cc.ParticleSystem', nativeType=None, convertible=False)
    target = saved(source, 'UnityEngine.ParticleSystem', 'source-runtime-component')

    def stateless(plan, readback):
        for node in [*readback['nodes'], *readback['sourcePrefabs'][0]['nodes']]:
            for physical in node['physicalComponents']:
                physical['enabledKnown'] = False
    assert 'COMPONENT_PHYSICAL_TARGET_ROLE_MISMATCH' not in judged([source], [target], stateless)
    # For a component that has the switch, an unread state is still a gap.
    label, text = runtime_label()
    assert 'COMPONENT_PHYSICAL_TARGET_ROLE_MISMATCH' in judged([label], [text], stateless)


def test_a_text_that_lost_its_room_is_found():
    from grea.recovery.targets.unity import collapsed_texts
    label = lambda node, text='x', kind='cc.Label': dict(sourceId=node + '/c', node=node, type=kind, text=text)
    planned = {name: dict(size=[100, 40]) for name in ('kept', 'flat', 'thin', 'empty', 'picture')}
    planned['free'] = dict(size=[0, 40])
    saved = {'kept': dict(size=[80, 50]), 'flat': dict(size=[0, 0]), 'thin': dict(size=[0, 40]), 'empty': dict(size=[0, 40]),
             'picture': dict(size=[0, 40]), 'free': dict(size=[0, 40])}
    rows = [label('kept'), label('flat'), label('thin', kind='cc.RichText'), label('empty', ' '), label('picture', kind='cc.Sprite'), label('free')]
    assert [row['node'] for row in collapsed_texts(rows, planned, saved)] == ['flat', 'thin']
