import json
from pathlib import Path

import pytest

from grea.features.project import third_party_scripts as tp
from grea.kernel.unity_script_identity import _md4, plugin_script_file_id


def test_md4_and_unity_plugin_file_ids_match_known_values():
    assert _md4(b'').hex() == '31d6cfe0d16ae931b73c59d7e0c089c0'
    assert _md4(b'message digest').hex() == 'd9130a8164549fe818874806e1c7014b'
    # Unity 5 shipped UI as a DLL; these fileIDs appear in every prefab of that era.
    assert plugin_script_file_id('UnityEngine.UI', 'Image') == -765806418
    assert plugin_script_file_id('UnityEngine.UI', 'Text') == 708705254
    assert plugin_script_file_id('UnityEngine.UI', 'Button') == 1392445389


def project_with_slots(tmp_path, ugui='2.7.0'):
    project = tmp_path/'project'
    (project/'Packages').mkdir(parents=True)
    (project/'Packages/manifest.json').write_text(json.dumps({'dependencies': {'com.unity.ugui': ugui}}))
    slots = {}
    for i, source in enumerate(('Assets/Scripts/UnityEngine.UI/UnityEngine/UI/Mask.cs', 'Assets/Scripts/Spine/Spine/Unity/SkeletonGraphic.cs',
                                'Assets/Scripts/GameLogic/Shop.cs', 'Assets/Scripts/Other/Lonely.cs')):
        meta = project/'SourceRecovery/Code/Provider'/(source + '.meta')
        meta.parent.mkdir(parents=True, exist_ok=True)
        meta.write_text(f'guid: {str(i+1)*32}\n')
        slots[source] = meta
    dll = project/'Assets/GreaRecoveredRuntime/Plugins/spine-unity.dll'
    dll.parent.mkdir(parents=True)
    dll.write_bytes(b'MZ')
    libraries = [dict(name='spine-unity', path='Assets/GreaRecoveredRuntime/Plugins/spine-unity.dll', sha256='0'*64, kind='target-reference')]
    return project, slots, libraries


@pytest.fixture
def fake_dll(monkeypatch):
    monkeypatch.setattr(tp, 'inspect_managed', lambda data: {'types': ['Spine.Unity.SkeletonGraphic', 'Spine.Unity.SkeletonGraphic+Nested']})


def test_slots_bind_to_package_scripts_and_unique_provider_types(tmp_path, fake_dll):
    project, slots, libraries = project_with_slots(tmp_path)
    guids, written = tp.library_metas(project, libraries)
    assert written == ['Assets/GreaRecoveredRuntime/Plugins/spine-unity.dll.meta']
    assert tp.library_metas(project, libraries) == (guids, [])                    # stable, existing meta kept
    bindings, mapped, unmapped = tp.bindings_for(project, slots, {'GameLogic'}, libraries, guids)
    catalog = tp.ugui_catalog(project)['UnityEngine.UI']['UnityEngine.UI.Mask']
    assert bindings[('1'*32, 11500000, 3)] == (catalog, 11500000, 3)
    assert bindings[('2'*32, 11500000, 3)] == (guids['spine-unity'], plugin_script_file_id('Spine.Unity', 'SkeletonGraphic'), 3)
    assert ('3'*32, 11500000, 3) not in bindings                                    # recovered game assembly: its own source
    assert unmapped == [dict(script='Lonely', assembly='Other', reason='no provider')]
    assert mapped['Spine.Unity.SkeletonGraphic']['kind'] == 'plugin'


def test_package_scripts_are_not_bound_to_a_different_ui_package_version(tmp_path, fake_dll):
    project, slots, libraries = project_with_slots(tmp_path, ugui='1.0.0')
    guids, _ = tp.library_metas(project, libraries)
    _, mapped, unmapped = tp.bindings_for(project, slots, set(), libraries, guids)
    assert 'UnityEngine.UI.Mask' not in mapped and {'script': 'UnityEngine.UI.Mask', 'assembly': 'UnityEngine.UI', 'reason': 'no provider'} in unmapped


def test_only_exact_script_references_in_text_assets_are_rewritten(tmp_path):
    project = tmp_path/'project'
    prefab = project/'Assets/UI/Panel.prefab'
    prefab.parent.mkdir(parents=True)
    old, new, other = '1'*32, 'a'*32, '9'*32
    prefab.write_bytes(('%YAML 1.1\n--- !u!114 &1\nMonoBehaviour:\n'
                        f'  m_Script: {{fileID: 11500000, guid: {old}, type: 3}}\n'
                        f'  m_Sprite: {{fileID: 11500000, guid: {old}, type: 3}}\n'
                        '--- !u!114 &2\nMonoBehaviour:\n'
                        f'  m_Script: {{fileID: 11500000, guid: {other}, type: 3}}\n').encode())
    png = project/'Assets/UI/Panel.png'
    png.write_bytes(b'not yaml ' + old.encode())
    changed, counts = tp.rebind_assets(project, {(old, 11500000, 3): (new, -42, 3)})
    text = prefab.read_text()
    assert changed == ['Assets/UI/Panel.prefab'] and counts == {new: 1}
    assert f'm_Script: {{fileID: -42, guid: {new}, type: 3}}' in text
    assert f'm_Sprite: {{fileID: 11500000, guid: {old}, type: 3}}' in text and other in text
    assert png.read_bytes() == b'not yaml ' + old.encode()
