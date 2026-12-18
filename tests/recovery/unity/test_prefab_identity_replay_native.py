"""Exercise pinned Prefab identity replay through the real GREA Unity importer."""
from datetime import datetime, timedelta, timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from grea.recovery.io import sha, write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.pipeline.package_modules import freeze_native_resources
from grea.recovery.sources.compiled import ParseError
from grea.recovery.unity.unity_prefab_identity_compare import transform_identity
from grea.recovery.unity.unity_prefab_identity_seed import HELPER, _check_mounted_identity, _is_current_helper
from recovery.fixtures import PREFAB, normal
from recovery.test_cocos38 import fixture38
from recovery.test_cocos38_prefabs import info, patch, placeholder, ref, target, value


EDITOR = '/Applications/Unity/Hub/Editor/6000.6.2f1/Unity.app/Contents/MacOS/Unity'
IMPORT_PLAN = 'Assets/Game/Editor/Conversion/import-plan.json'
HOST = '00000000-0000-4000-8000-000000000041'
VARIANT = '00000000-0000-4000-8000-000000000042'


def native_import(candidate, output, editor, baseline=None, execute=True):
    now = datetime.now(timezone.utc)
    stamp = lambda minutes: (now + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')
    cmd = [str(Path(sys.executable).with_name('grea')), 'project', 'native-import',
           '--candidate', str(candidate), '--expected-manifest', sha((candidate/'manifest.json').read_bytes()),
           '--out', str(output), '--editor-path', editor, '--budget-seconds', '600',
           '--deadline-utc', stamp(11), '--window-end-utc', stamp(12)]
    if baseline is not None:
        cmd.extend(['--prefab-identity-baseline', str(baseline), '--expected-prefab-identity-baseline',
                    sha((baseline/'manifest.json').read_bytes())])
    if execute:
        cmd.append('--execute')
    with output.with_suffix('.cli.log').open('wb') as log:
        result = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=720)
    return result.returncode


def source_prefab(source, revision):
    def node(key, name, parent, children, x=0):
        return dict(__type__='cc.Node', _id=key, _name=name,
                    _parent={'__id__':parent} if parent is not None else None,
                    _children=[{'__id__':child} for child in children], _active=True,
                    _components=[], _lpos=dict(x=x, y=0, z=0))

    old = [node('left','Twin',1,[],20), node('right','Twin',1,[],40)]
    new = [node('right','Twin',1,[],40), node('left','Renamed',1,[],70), node('extra','Additional',1,[],80)]
    items = new if revision else old
    graph = [{'__type__':'cc.Prefab','data':{'__id__':1}},
             node('root','Panel',None,list(range(2,2+len(items)))), *items]
    write_json(source/'import'/PREFAB[:2]/(PREFAB + '.a.json'), normal(graph))


def prefab_observation(project):
    readback = json.loads((project/'Analysis/Readback/editor-readback.json').read_bytes())
    prefab, = readback['sourcePrefabs']
    plan = json.loads((project/IMPORT_PLAN).read_bytes())
    ids = {row['sourceId']:row['nodeUuid'] for row in plan['nodes']}
    return prefab, {ids[node['sourceId']]:transform_identity(node) for node in prefab['nodes']}


def adopt_and_check_reference(work, baseline, candidate, prefab_path, editor):
    adopt_references(work, baseline, candidate, editor, {'GREA_TEST_PREFAB': prefab_path}, r'''
public static class ReferenceFixture {
    const string HolderPath = "Assets/ReferenceHolder.prefab";
    static GameObject Subject() => AssetDatabase.LoadAssetAtPath<GameObject>(Environment.GetEnvironmentVariable("GREA_TEST_PREFAB"));
    public static void Write() {
        var node = new GameObject("ReferenceHolder");
        node.AddComponent<ReferenceHolder>().target = Subject().transform.GetChild(0);
        PrefabUtility.SaveAsPrefabAsset(node, HolderPath, out bool saved);
        UnityEngine.Object.DestroyImmediate(node);
        if (!saved) throw new Exception("Could not save external reference fixture");
    }
    public static void Verify() {
        var holder = AssetDatabase.LoadAssetAtPath<GameObject>(HolderPath).GetComponent<ReferenceHolder>();
        var subject = Subject();
        if (!holder.target || holder.target != subject.transform.GetChild(1) || holder.target.name != "Renamed"
            || holder.target.localPosition.x == 0 || subject.transform.childCount != 3)
            throw new Exception("External component reference or adopted update differs");
    }
}
''')


def adopt_references(work, baseline, candidate, editor, paths, fixture_code):
    target = work/'adoption-target'
    shutil.copytree(baseline, target)
    holder_type = target/'Assets/ReferenceHolder.cs'
    holder_type.write_text('using UnityEngine; public sealed class ReferenceHolder : MonoBehaviour { public Transform target, second, variant, mount; public Component mountedComponent; }')
    helper = target/'Assets/Editor/ReferenceFixture.cs'
    helper.parent.mkdir(exist_ok=True)
    helper.write_text('using System; using UnityEditor; using UnityEngine;\n' + fixture_code)
    env = dict(os.environ, **paths)

    def run_editor(method):
        log = work/(method + '.log')
        with log.open('wb') as stream:
            command = [editor, '-batchmode', '-nographics', '-quit', '-projectPath', str(target),
                       '-executeMethod', 'ReferenceFixture.' + method, '-logFile', str(log)]
            result = subprocess.run(command, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=180)
        assert result.returncode == 0, log

    run_editor('Write')
    holder = target/'Assets/ReferenceHolder.prefab'
    holder_before = sha(holder.read_bytes())
    # Keep fixture-specific references and unrelated generated assets in the target.
    selection = work/'selection'
    included = {'Packages/manifest.json', 'ProjectSettings/ProjectVersion.txt'}
    included.update(relative for path in paths.values() for relative in (path, path + '.meta'))
    manifest = json.loads((candidate/'manifest.json').read_bytes())
    for path in included:
        output = selection/path
        output.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(candidate/path, output)
    write_json(selection/'manifest.json', {
        'schemaVersion':1, 'targetProfile':manifest['targetProfile'], 'namespace':manifest['namespace'],
        'projectLayout':manifest['projectLayout'], 'scopeMode':'asset-selection',
        'files':[row for row in manifest['files'] if row['path'] in included],
    })
    cli = str(Path(sys.executable).with_name('grea'))
    plan = work/'adopt-plan'
    with (work/'adopt-plan.log').open('wb') as log:
        result = subprocess.run([cli, 'project', 'adopt-plan', '--candidate', str(selection), '--baseline', str(baseline),
                                 '--target', str(target), '--out', str(plan)], stdout=log, stderr=subprocess.STDOUT, timeout=90)
    assert result.returncode == 0
    plan_path = plan/'adoption-plan.json'
    prepared = json.loads(plan_path.read_bytes())
    assert not prepared['conflicts'], prepared['conflicts']
    assert {op['target'] for op in prepared['operations']} == set(paths.values())
    txn = work/'adopt-transaction'
    with (work/'adopt-apply.log').open('wb') as log:
        result = subprocess.run([cli, 'project', 'adopt-apply', '--plan', str(plan_path),
                                 '--expected-plan', sha(plan_path.read_bytes()), '--editor-path', editor,
                                 '--out', str(txn)], stdout=log, stderr=subprocess.STDOUT, timeout=360)
    assert result.returncode == 0, work/'adopt-apply.log'
    assert sha(holder.read_bytes()) == holder_before
    assert all((target/path).read_bytes() == (candidate/path).read_bytes() for path in paths.values())
    run_editor('Verify')


def creator34_startup(source):
    config = fixture38(source)
    settings = json.loads(config.read_bytes())
    settings.update(engineVersion='3.4.1', hasPreloadScript=False)
    write_json(config, settings)
    write_json(source/'settings.test.json', {'CocosEngine':'3.4.1'})
    engine = source/'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source/'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    return config


def use_legacy_guids(candidate):
    # Simulate a previous native generation before GUIDs were assigned by GREA.
    plan_path = candidate/IMPORT_PLAN
    plan = json.loads(plan_path.read_bytes())
    for row in plan['sourcePrefabs']:
        row.pop('guid')
    write_json(plan_path, plan)
    manifest_path = candidate/'manifest.json'
    manifest = json.loads(manifest_path.read_bytes())
    entry = next(row for row in manifest['files'] if row['path'] == IMPORT_PLAN)
    entry.update(sha256=sha(plan_path.read_bytes()), bytes=plan_path.stat().st_size)
    write_json(manifest_path, manifest)


def freeze_native(project, destination):
    freeze_native_resources(project, sha((project/'manifest.json').read_bytes()),
                            sha((project/'Analysis/Readback/editor-readback.json').read_bytes()), destination)


requires_unity = pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')


@requires_unity
def test_reimport_keeps_the_legacy_guid_and_local_ids_across_a_source_update(tmp_path):
    source = tmp_path/'source'
    creator34_startup(source)
    editor = os.environ.get('GREA_UNITY_EDITOR', EDITOR)

    source_prefab(source, revision=False)
    old_export, old_run = tmp_path/'old-export', tmp_path/'old-native'
    convert_package(source,'unity6',old_export,namespace='identity-test',offline=True)
    old_candidate = old_export/'UnityProject'
    use_legacy_guids(old_candidate)
    assert native_import(old_candidate, old_run, editor) in (0, 1)
    result = json.loads((old_run/'execution-result.json').read_bytes())
    assert result['processExitCode'] == 0, result
    before = old_run/'UnityProject'
    prefab_before, ids_before = prefab_observation(before)
    assert len(ids_before) == 3 and all(ids_before.values())
    frozen = tmp_path/'frozen'
    freeze_native(before, frozen)

    source_prefab(source, revision=True)
    new_export, output = tmp_path/'new-export', tmp_path/'reimport'
    convert_package(source,'unity6',new_export,namespace='identity-test',offline=True)
    candidate = new_export/'UnityProject'
    planned = json.loads((candidate/IMPORT_PLAN).read_bytes())['sourcePrefabs'][0]['guid']
    assert prefab_before['guid'] != planned
    assert native_import(candidate, output, editor, baseline=frozen) in (0, 1)
    result = json.loads((output/'execution-result.json').read_bytes())
    assert result['processExitCode'] == 0 and result.get('prefabIdentity', {}).get('preservedNodes') == 3, result
    prefab_after, ids_after = prefab_observation(output/'UnityProject')
    assert prefab_after['guid'] == prefab_before['guid']
    assert {key:ids_after[key] for key in ids_before} == ids_before
    assert ids_after['extra'] and ids_after['extra'] not in ids_before.values()
    assert any(row['hierarchy']=='Renamed' for row in prefab_after['nodes'])
    assert (frozen/prefab_before['path']).read_bytes() == (before/prefab_before['path']).read_bytes()
    imported = output/'UnityProject'
    updated = tmp_path/'frozen-updated'
    freeze_native(imported, updated)
    adopt_and_check_reference(tmp_path, frozen, updated, prefab_after['path'], editor)


def linked_source_prefabs(source, revision, *, second_instance='second', mounted_component='mounted-widget'):
    template_child = dict(__type__='cc.Node', _name='Detail', _parent=ref(1), _prefab=info('leaf-child'),
                          _id='leaf-child', _children=[], _lpos=value(1, 9 if revision else 2, 0, 0))
    template = [dict(__type__='cc.Node', _name='Base', _children=[ref(2)], _prefab=info('leaf-root'), _id='leaf-root'),
                template_child]
    host = [
        dict(__type__='cc.Node', _name='Host', _children=[ref(2), ref(3)], _prefab=info('host'), _id='host'),
        placeholder(1, 'first', PREFAB, [patch(['_name'], 'Updated' if revision else 'Detail', 'leaf-child'),
                                       patch(['_lpos'], value(1, 26 if revision else 15, 0, 0), 'leaf-child')]),
        placeholder(1, second_instance, PREFAB, []),
        dict(__type__='cc.Node', _name='Mounted', _parent=ref(2), _children=[], _prefab=info('mounted-node'),
             _id='mounted-node', _lpos=value(1, 70 if revision else 35, 0, 0)),
    ]
    mount = host[1]['_prefab']['instance']
    mount['mountedChildren'] = [dict(__type__='cc.MountedChildrenInfo', targetInfo=target('leaf-root'), nodes=[ref(4)])]
    mount['mountedComponents'] = [dict(__type__='cc.MountedComponentsInfo', targetInfo=target('leaf-root'), components=[
        dict(__type__='cc.Widget', node=ref(2), _enabled=False, _alignFlags=32, _right=12 if revision else 4,
             _isAbsRight=True, __prefab=dict(__type__='cc.CompPrefabInfo', fileId=mounted_component))])]
    variant = placeholder(0, 'variant', PREFAB, [] if revision else [patch(['_lpos'], value(1, 33, 0, 0), 'leaf-child')])
    variant['_parent'] = None
    for key, nodes in ((PREFAB, template), (HOST, host), (VARIANT, [variant])):
        graph = [dict(__type__='cc.Prefab', data=ref(1)), *nodes]
        write_json(source/'import'/key[:2]/(key + '.a.json'), normal(graph))


def test_older_mount_plan_requires_unchanged_source_bytes_without_a_component_file_id():
    old_mount = dict(node='old-root', component='mounted-slot', sourceType='cc.Widget', nativeType='NativeRectConstraints')
    new_mount = dict(old_mount, node='new-root', sourceFileId='original-file-id')
    before = dict(root='old-root', mountedComponents=[old_mount])
    after = dict(root='new-root', mountedComponents=[new_mount])
    pairs = {'old-root': 'new-root'}

    _check_mounted_identity(before, after, pairs, identical_source=True)
    with pytest.raises(ParseError, match='PREFAB_IDENTITY_SEED_MOUNTS'):
        _check_mounted_identity(before, after, pairs, identical_source=False)


def test_a_fresh_candidate_carries_the_current_identity_helper(tmp_path):
    source = tmp_path/'source'
    creator34_startup(source)
    source_prefab(source, revision=False)
    convert_package(source, 'unity6', tmp_path/'export', namespace='identity-test', offline=True)
    candidate = tmp_path/'export/UnityProject'
    manifest = json.loads((candidate/'manifest.json').read_bytes())
    helper = Path(IMPORT_PLAN).with_name(HELPER).as_posix()
    entry, = [row for row in manifest['files'] if row['path'] == helper]
    body = (candidate/helper).read_bytes()

    assert entry['sha256'] == sha(body) and b'namespace Grea' in body
    assert _is_current_helper(entry, manifest)
    assert not _is_current_helper(dict(entry, sha256=sha(body + b'// changed')), manifest)
    # A helper that is not in the namespace the manifest records cannot extend the importer.
    assert not _is_current_helper(entry, dict(manifest, generatedCodeRootNamespace=None))


@requires_unity
def test_reimport_and_adopt_preserve_nested_variant_and_mounted_references(tmp_path):
    source = tmp_path/'source'
    config = creator34_startup(source)
    data = json.loads(config.read_bytes())
    data['uuids'].extend([HOST, VARIANT])
    data['paths'].update({'4':['Container',3], '5':['Variant',3]})
    data['versions']['import'].extend([4,'a',5,'a'])
    write_json(config, data)
    editor = os.environ.get('GREA_UNITY_EDITOR', EDITOR)
    linked_source_prefabs(source, revision=False)
    old_export, old_run = tmp_path/'old-export', tmp_path/'old-native'
    convert_package(source, 'unity6', old_export, namespace='linked-test', offline=True)
    old_candidate = old_export/'UnityProject'
    use_legacy_guids(old_candidate)
    assert native_import(old_candidate, old_run, editor) in (0, 1)
    result = json.loads((old_run/'execution-result.json').read_bytes())
    assert result['processExitCode'] == 0, result
    before = old_run/'UnityProject'
    frozen = tmp_path/'frozen'
    freeze_native(before, frozen)

    linked_source_prefabs(source, revision=True)
    new_export, output = tmp_path/'new-export', tmp_path/'reimport'
    convert_package(source, 'unity6', new_export, namespace='linked-test', offline=True)
    assert native_import(new_export/'UnityProject', output, editor, baseline=frozen) in (0, 1)
    result = json.loads((output/'execution-result.json').read_bytes())
    assert result['processExitCode'] == 0 and result.get('prefabIdentity', {}).get('preservedNodes') == 10, result
    imported = output/'UnityProject'
    prior = json.loads((before/'Analysis/Readback/editor-readback.json').read_bytes())['sourcePrefabs']
    current = json.loads((imported/'Analysis/Readback/editor-readback.json').read_bytes())['sourcePrefabs']
    by_source = {row['sourceId'].split(':')[-1]:row for row in current}
    assert by_source[VARIANT]['nativePrefabType'] == 'Variant'
    assert len(by_source[HOST]['prefabInstances']) == 2
    assert len(by_source[VARIANT]['prefabInstances']) == 1
    mount, = [row for row in by_source[HOST]['prefabInstances'] if row['mountedRootCount']]
    assert mount['mountedRootCount'] == mount['mountedComponentCount'] == 1
    assert mount['mountedChildrenVerified'] and mount['mountedComponentsVerified']
    for old, new in zip(prior, current, strict=True):
        assert old['sourceId'] == new['sourceId'] and old['guid'] == new['guid']
        assert {node['sourceId']:transform_identity(node) for node in old['nodes']} == {
            node['sourceId']:transform_identity(node) for node in new['nodes']}

    updated = tmp_path/'frozen-updated'
    freeze_native(imported, updated)
    adopt_references(tmp_path, frozen, updated, editor, {
        'GREA_TEST_PREFAB': by_source[HOST]['path'],
        'GREA_TEST_VARIANT': by_source[VARIANT]['path'],
        'GREA_TEST_BASE': by_source[PREFAB]['path'],
    }, r'''
public static class ReferenceFixture {
    const string HolderPath = "Assets/ReferenceHolder.prefab";
    static GameObject Read(string key) => AssetDatabase.LoadAssetAtPath<GameObject>(Environment.GetEnvironmentVariable(key));
    static Transform Child(GameObject host, int index) => host.transform.GetChild(index).GetChild(0);
    public static void Write() {
        var node = new GameObject("ReferenceHolder");
        var link = node.AddComponent<ReferenceHolder>();
        var host = Read("GREA_TEST_PREFAB");
        link.target = Child(host, 0);
        link.second = Child(host, 1);
        link.variant = Read("GREA_TEST_VARIANT").transform.GetChild(0);
        var instance = host.transform.GetChild(0);
        link.mount = instance.GetChild(1);
        var constraint = instance.GetComponent<Grea.NativeRectConstraints>();
        link.mountedComponent = constraint;
        if (link.target.name != link.second.name || ((RectTransform)link.variant).anchoredPosition.x != 33
            || ((RectTransform)link.mount).anchoredPosition.x != 35 || !constraint || constraint.Maximum.x != 4)
            throw new Exception("Fixture did not save the original linked identities and variant override");
        PrefabUtility.SaveAsPrefabAsset(node, HolderPath, out bool saved);
        UnityEngine.Object.DestroyImmediate(node);
        if (!saved) throw new Exception("Could not save external reference fixture");
    }
    public static void Verify() {
        var link = AssetDatabase.LoadAssetAtPath<GameObject>(HolderPath).GetComponent<ReferenceHolder>();
        var host = Read("GREA_TEST_PREFAB");
        var variant = Read("GREA_TEST_VARIANT");
        var template = Read("GREA_TEST_BASE");
        var instance = host.transform.GetChild(0);
        var constraint = instance.GetComponent<Grea.NativeRectConstraints>();
        if (!link.target || !link.second || !link.variant
            || !link.mount || !link.mountedComponent || !constraint
            || link.target != Child(host, 0) || link.target.name != "Updated"
            || link.second != Child(host, 1) || link.second.name != "Detail"
            || link.variant != variant.transform.GetChild(0)
            || link.mount != instance.GetChild(1) || link.mountedComponent != constraint
            || ((RectTransform)link.mount).anchoredPosition.x != 70 || constraint.Maximum.x != 12
            || ((RectTransform)link.target).anchoredPosition.x != 26
            || ((RectTransform)link.second).anchoredPosition.x != 9
            || ((RectTransform)link.variant).anchoredPosition.x != 9
            || PrefabUtility.GetCorrespondingObjectFromSource(link.target) != template.transform.GetChild(0)
            || PrefabUtility.GetCorrespondingObjectFromSource(link.variant) != template.transform.GetChild(0)
            || PrefabUtility.GetPrefabAssetType(variant) != PrefabAssetType.Variant)
            throw new Exception("External references, inherited fields or native Prefab links differ after adoption");
    }
}
''')

    for label, source_changes, diagnostic in (
            ('topology', {'second_instance': 'replacement'}, 'PREFAB_IDENTITY_SEED_TOPOLOGY'),
            ('mount', {'mounted_component': 'replacement-widget'}, 'PREFAB_IDENTITY_SEED_MOUNTS')):
        linked_source_prefabs(source, revision=True, **source_changes)
        changed = tmp_path/('changed-' + label)
        convert_package(source, 'unity6', changed, namespace='linked-test', offline=True)
        blocked = tmp_path/('blocked-' + label)
        assert native_import(changed/'UnityProject', blocked, editor, baseline=frozen, execute=False) != 0
        assert diagnostic in blocked.with_suffix('.cli.log').read_text()
        assert not blocked.exists()
