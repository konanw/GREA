"""Every source scene becomes a Unity scene, named by its own address."""
import json

import pytest

from grea.recovery.io import sha
from grea.recovery.sources.compiled import asset_key
from grea.recovery.sources.launch_scene import plan_scenes

MAIN, SECOND = '11111111-1111-4111-8111-111111111111', '22222222-2222-4222-8222-222222222222'


def guid(namespace, name):
    return namespace + '/' + name


def node(sid, children=(), **fields):
    return dict(sourceId=sid, children=list(children), active=True, **fields)


def scene(uuid, **fields):
    """A scene as Creator 2.x stores it: the scene itself is switched off."""
    owner = 'main:' + asset_key(uuid)
    nodes = [node(owner + '#1', [owner + '#2'], name='New Node', **fields), node(owner + '#2', name='Canvas')]
    nodes[0]['active'] = False
    return owner, nodes


@pytest.fixture
def package(tmp_path):
    """Two scenes, the bundle configuration that names them, and published settings that start with the second."""
    bundle = tmp_path / 'game/assets/main'
    bundle.mkdir(parents=True)
    config = json.dumps(dict(name='main', uuids=[MAIN, SECOND], scenes={
        'db://assets/Scenes/Home.fire': 0, 'db://assets/Other/home.fire': 1})).encode()
    (bundle / 'config.json').write_bytes(config)
    settings = tmp_path / 'game/src/settings.json'
    settings.parent.mkdir()
    settings.write_text(json.dumps(dict(launch=dict(launchScene='db://assets/Other/home.fire'))), encoding='utf-8')
    manifest = dict(sourceRoots=dict(main=str(bundle)), inputs=[dict(bundle='main', path='config.json', sha256=sha(config))])
    (first, one), (second, two) = scene(MAIN), scene(SECOND)
    nodes = one + two + [node('main:prefab#1')]
    ir = dict(nodes=[dict(n, **({'sourceType': 'cc.Scene'} if n['name'] == 'New Node' else {})) for n in one + two] + [nodes[-1]])
    plan = dict(namespace='n', nodes=nodes, diagnostics=[], components=[
        dict(sourceId=second + '#2/c', type='cc.Canvas', node=second + '#2', convertible=False),
        dict(sourceId='main:prefab#1/c', type='cc.Canvas', node='main:prefab#1', convertible=False)])
    return plan, ir, manifest, first, second


def test_each_scene_is_planned_once_with_its_own_file_and_start(package):
    plan, ir, manifest, first, second = package
    plan_scenes(plan, ir, manifest, guid)
    rows = {row['sourceId']: row for row in plan['sourceScenes']}
    # Both files are called home; file systems that ignore case must still hold both.
    assert [rows[first]['path'], rows[second]['path']] == ['Assets/Game/Scenes/Source/Home.unity', 'Assets/Game/Scenes/Source/home2.unity']
    assert [rows[first]['launch'], rows[second]['launch']] == [False, True]
    assert rows[second]['nodes'] == [second + '#1', second + '#2'] and rows[second]['canvasNodes'] == [second + '#2']
    assert not plan['diagnostics']


def test_a_scene_stored_switched_off_is_known_to_be_on_screen(package):
    plan, ir, manifest, first, second = package
    plan_scenes(plan, ir, manifest, guid)
    nodes = {n['sourceId']: n for n in plan['nodes']}
    assert nodes[first + '#1']['sceneRoot'] is True and nodes[first + '#1']['active'] is False  # The source value stays as it was.
    assert 'sceneRoot' not in nodes[first + '#2'] and 'sceneRoot' not in nodes['main:prefab#1']


def test_only_a_canvas_inside_a_saved_scene_gets_a_unity_canvas(package):
    plan, ir, manifest, *_ = package
    plan_scenes(plan, ir, manifest, guid)
    assert [(c.get('substitute') or {}).get('kind') for c in plan['components']] == ['canvas', None]


@pytest.mark.parametrize('stored,fit', [
    ({}, 'height'), (dict(v_fitWidth=True), 'all'), (dict(v_fitWidth=True, v_fitHeight=False), 'width'), (dict(v_fitHeight=False), 'cover')])
def test_the_canvas_keeps_the_side_that_fills_the_screen(package, stored, fit):
    plan, ir, manifest, *_ = package
    plan['components'][0]['nativeSourceFields'] = json.dumps(stored)
    plan_scenes(plan, dict(ir, sourceProfile='cocos-2.4.15-bundle'), manifest, guid)
    assert plan['components'][0]['substitute']['fit'] == fit


def test_creator3_scenes_do_not_store_a_fit(package):
    plan, ir, manifest, *_ = package
    plan_scenes(plan, dict(ir, sourceProfile='cocos-3.8.7-bundle'), manifest, guid)
    assert plan['components'][0]['substitute']['fit'] is None


def test_a_scene_with_a_missing_child_is_reported_and_the_other_is_kept(package):
    plan, ir, manifest, first, second = package
    plan['nodes'] = [n for n in plan['nodes'] if n['sourceId'] != first + '#2']
    plan_scenes(plan, ir, manifest, guid)
    assert [row['sourceId'] for row in plan['sourceScenes']] == [second]
    assert [(row['code'], row['sourceId']) for row in plan['diagnostics']] == [('SOURCE_SCENE_GRAPH_INVALID', first)]


def test_a_changed_bundle_configuration_is_refused(package):
    plan, ir, manifest, *_ = package
    manifest['inputs'][0]['sha256'] = '0' * 64
    with pytest.raises(ValueError, match='SOURCE_CHANGED'):
        plan_scenes(plan, ir, manifest, guid)


def test_two_different_settings_declare_no_start(package, tmp_path):
    plan, ir, manifest, *_ = package
    (tmp_path / 'game/src/settings.abc12.json').write_text(json.dumps(dict(launch=dict(launchScene='db://assets/Scenes/Home.fire'))), encoding='utf-8')
    plan_scenes(plan, ir, manifest, guid)
    assert not any(row['launch'] for row in plan['sourceScenes'])


def test_input_without_a_scene_is_untouched():
    plan = dict(nodes=[node('main:prefab#1')], components=[], diagnostics=[])
    plan_scenes(plan, dict(nodes=[node('main:prefab#1')]), {}, guid)
    assert 'sourceScenes' not in plan
