"""A self-made Creator 2.4 package through the real importer: it passes as it is, and every planted defect is found.

The package has what the checks used to misjudge: text in a system font with an outline and a shadow, an ellipse mask,
scripts whose fields name Prefabs that name each other, and two scenes. The second import adds a clip and changes the saved
objects between saving and reading back, as a converter fault would, and expects one finding for each change.
"""
import json
import os
import sys
from pathlib import Path

import pytest

from grea.recovery.io import sha, write_json
from grea.recovery.pipeline.package import convert_package
from recovery.fixtures import normal

from .test_prefab_identity_replay_native import EDITOR, native_import

PANEL, OTHER, CLIP = ('00000000-0000-4000-8000-0000000000' + number for number in ('51', '52', '53'))
SCENES = {'00000000-0000-4000-8000-000000000061': 'Home', '00000000-0000-4000-8000-000000000062': 'Shop'}
LOST = '00000000-0000-4000-8000-000000000054'  # Listed by the package, without a file.
SCRIPT = 'a1b2cD3e4FghijKLmnoPqrS'
IMPORTER = 'Assets/Game/Editor/Conversion/GreaRecoveryImporter.cs'


def node(name, parent, children=(), components=(), size=(200, 80), y=0):
    return dict(__type__='cc.Node', _name=name, _parent={'__id__': parent} if parent is not None else None, _active=True,
                _children=[{'__id__': i} for i in children], _components=[{'__id__': i} for i in components],
                _contentSize=dict(width=size[0], height=size[1]), _anchorPoint=dict(x=.5, y=.5), _trs=[0, y, 0, 0, 0, 0, 1, 1, 1, 1])


def component(kind, owner, **fields):
    return dict(__type__=kind, node={'__id__': owner}, _enabled=True, **fields)


def package(root, animated):
    """Two Prefabs that reference each other and two scenes, all made for this test; with ``animated`` also a clip.

    Playing a clip is a known limit of a project without the compatibility code, so only the second import has one."""
    root.mkdir(parents=True)

    def imported(key, graph):
        path = root / 'import' / key[:2] / (key + '.a.json')
        path.parent.mkdir(parents=True, exist_ok=True)
        write_json(path, normal(graph))

    colour = dict(r=20, g=40, b=60, a=255)
    imported(PANEL, [
        {'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
        node('Panel', None, (2, 3), (4, 5), size=(400, 300)),
        node('Title', 1, (), (6, 7, 8), y=90),
        node('Round', 1, (), (9,), size=(120, 120), y=-60),
        component('cc.Animation', 1, _clips=[{'__uuid__': CLIP}], _defaultClip={'__uuid__': CLIP}, playOnLoad=True)
        if animated else component('cc.BlockInputEvents', 1),
        component(SCRIPT, 1, title={'__id__': 2}, other={'__uuid__': OTHER}, motion={'__uuid__': CLIP} if animated else None),
        component('cc.Label', 2, _string='测试标题', _fontSize=30, _lineHeight=40, _isSystemFontUsed=True, **{'_N$horizontalAlign': 1, '_N$verticalAlign': 1}),
        component('cc.LabelOutline', 2, _color=colour, _width=2),
        component('cc.LabelShadow', 2, _color=colour, _offset=dict(x=3, y=-3), _blur=0),
        component('cc.Mask', 3, _type=1, _segments=32),
    ])
    imported(OTHER, [
        {'__type__': 'cc.Prefab', 'data': {'__id__': 1}},
        node('Other', None, (), (2,)),
        component(SCRIPT, 1, title={'__id__': 1}, other={'__uuid__': PANEL}, motion=None, icon={'__uuid__': LOST}),
    ])
    imported(CLIP, [dict(__type__='cc.AnimationClip', _name='Sway', _duration=1, sample=30, speed=1, wrapMode=2, curveData=dict(paths={
        'Title': dict(props=dict(x=[dict(frame=0, value=0), dict(frame=1, value=30)]))}), events=[])])
    for key, name in SCENES.items():
        imported(key, [
            {'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
            # Creator 2.x stores the scene itself switched off.
            {'__type__': 'cc.Scene', '_name': 'New Node', '_active': False, '_children': [{'__id__': 2}], '_components': []},
            dict(node('Canvas', 1, (3,), (4,), size=(750, 1334)), _id='canvas-' + name),
            node(name + 'Text', 2, (), (5,)),
            component('cc.Canvas', 2, _designResolution=dict(width=750, height=1334)),
            component('cc.Label', 3, _string=name, _fontSize=24, _lineHeight=30, _isSystemFontUsed=True),
        ])
    keys = [PANEL, OTHER, CLIP, *SCENES, LOST]
    write_json(root / 'config.json', dict(
        name='synthetic', engineVersion='2.4.15', uuids=keys, types=['cc.Prefab', 'cc.AnimationClip', 'cc.SpriteFrame'], packs={},
        paths={'0': ['UI/Panel', 0], '1': ['UI/Other', 0], '2': ['UI/Sway', 1], '5': ['UI/Lost', 2]},
        scenes={'db://assets/scenes/' + name + '.fire': 3 + i for i, name in enumerate(SCENES.values())},
        versions=dict({'import': [part for i in range(len(keys)) for part in (i, 'a')]})))
    return root


DEFECTS = r'''
// Test only: the defects a faulty importer could leave in what it saves.
public static class PlantedDefects {
    public static void InPrefab(GameObject root) {
        if (root.name != "Panel") return;
        Object.DestroyImmediate(root.transform.Find("Title").GetComponent<UnityEngine.UI.Text>(), true);
        foreach (var script in root.GetComponents<MonoBehaviour>()) {
            var saved = new SerializedObject(script);
            foreach (var name in new[] {"other"}) {
                var field = saved.GetIterator();
                while (field.NextVisible(true))
                    if (field.propertyType == SerializedPropertyType.ObjectReference && field.name.Contains(name)) field.objectReferenceValue = null;
            }
            saved.ApplyModifiedPropertiesWithoutUndo();
        }
        PrefabUtility.SavePrefabAsset(root);
    }
    public static void InClip(AnimationClip clip) {
        foreach (var binding in AnimationUtility.GetCurveBindings(clip)) {
            var curve = AnimationUtility.GetEditorCurve(clip, binding);
            var keys = curve.keys; keys[keys.Length - 1].value += 50; curve.keys = keys;
            AnimationUtility.SetEditorCurve(clip, binding, curve);
        }
        AssetDatabase.SaveAssetIfDirty(clip);
    }
    public static void InScene(string path) {
        if (!path.EndsWith("Shop.unity")) return;
        var scene = UnityEditor.SceneManagement.EditorSceneManager.OpenScene(path, UnityEditor.SceneManagement.OpenSceneMode.Additive);
        foreach (var root in scene.GetRootGameObjects())
            foreach (var text in root.GetComponentsInChildren<UnityEngine.UI.Text>(true)) { text.text = "changed"; root.SetActive(false); }
        UnityEditor.SceneManagement.EditorSceneManager.SaveScene(scene);
        UnityEditor.SceneManagement.EditorSceneManager.CloseScene(scene, true);
    }
}
'''


def plant(candidate):
    """Call the defects from a copy of the generated project, and list the two changed files in its manifest again."""
    importer = candidate / IMPORTER
    text = importer.read_text(encoding='utf-8')
    for anchor, call in (
            ('LinkSavedPrefabReferences(plan,nodeSpecs);\n',
             'foreach(var planted in plan.sourcePrefabs)PlantedDefects.InPrefab(AssetDatabase.LoadAssetAtPath<GameObject>(planted.path));\n'),
            ('var saved=AssetDatabase.LoadAssetAtPath<AnimationClip>(spec.path);\n', 'PlantedDefects.InClip(saved);\n')):
        assert text.count(anchor) == 1, anchor
        text = text.replace(anchor, anchor + call)
    importer.write_text(text, encoding='utf-8', newline='\n')
    scenes = importer.with_name('UnityLaunchScene.cs')
    text = scenes.read_text(encoding='utf-8')
    anchor = 'scene = EditorSceneManager.OpenScene(spec.path, OpenSceneMode.Additive);\n'
    assert text.count(anchor) == 1
    scenes.write_text(text.replace(anchor, 'PlantedDefects.InScene(spec.path);\n' + anchor), encoding='utf-8', newline='\n')
    planted = importer.with_name('PlantedDefects.cs')
    planted.write_text('using UnityEditor;\nusing UnityEngine;\nnamespace Grea {' + DEFECTS + '}\n', encoding='utf-8', newline='\n')
    manifest = json.loads((candidate / 'manifest.json').read_bytes())
    rows = {row['path']: row for row in manifest['files']}
    for path in (importer, scenes, planted):
        name, raw = path.relative_to(candidate).as_posix(), path.read_bytes()
        rows[name] = dict(rows.get(name, dict(path=name, owner='generated')), sha256=sha(raw), bytes=len(raw))
    manifest['files'] = [rows[name] for name in sorted(rows)]
    write_json(candidate / 'manifest.json', manifest)


def imported(candidate, output):
    code = native_import(candidate, output, os.environ.get('GREA_UNITY_EDITOR', EDITOR))
    result = json.loads((output / 'execution-result.json').read_bytes())
    return code, result


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_a_sound_import_passes_and_every_planted_defect_is_found(tmp_path):
    convert_package(package(tmp_path / 'source', animated=False), 'unity6', tmp_path / 'converted')
    code, result = imported(tmp_path / 'converted/UnityProject', tmp_path / 'sound')
    assert code == 0 and result['product']['complete'] is True, result.get('failures') or result
    open_work = {row['code']: row.get('details') for row in result['followUps']}
    assert open_work['SUBSTITUTE_COMPONENTS'] == {'cc.Label': 3, 'cc.LabelOutline': 1, 'cc.LabelShadow': 1, 'cc.Mask': 1}
    assert next(row['count'] for row in result['followUps'] if row['code'] == 'SOURCE_ASSETS_MISSING') == 1  # Named, and not a fault.
    project = tmp_path / 'sound/UnityProject'
    scenes = sorted(path.stem for path in (project / 'Assets/Game/Scenes/Source').glob('*.unity'))
    assert scenes == ['Home', 'Shop']

    convert_package(package(tmp_path / 'animated', animated=True), 'unity6', tmp_path / 'broken-converted')
    broken = tmp_path / 'broken-converted/UnityProject'
    plant(broken)
    code, result = imported(broken, tmp_path / 'broken')
    assert code == 1 and result['product']['complete'] is False
    causes = {row['code']: row for row in result['failures']}
    # The animation component is a known limit; the removed text component is the planted one.
    assert causes['COMPONENT_NOT_CONVERTED']['types'] == {'cc.Animation': 1, 'cc.Label': 1}, causes
    assert 'synthetic:' + PANEL + '#5' in causes['REFERENCE_EMPTY']['examples']  # The emptied field.
    assert causes['ANIMATION_DIFFERS']['count'] == 1  # The moved key.
    assert causes['TEXT_DIFFERS']['count'] == 1  # The rewritten text in one scene; the other scene still passes.
    assert causes['CONTENT_DIFFERS']['codes']['SOURCE_SCENE_HIDDEN'] == 1  # The same scene, switched off.
    assert 'UNEXPECTED' not in causes and all(row['effect'] and row['action'] for row in result['failures'])
