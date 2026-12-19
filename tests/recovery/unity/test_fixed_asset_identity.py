"""Independently import a repeated Prefab hierarchy and read its real native object IDs."""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from grea.recovery.unity.unity_fixed_asset_identity import compare
from tests.recovery.fixtures import FRAME, LAUNCH_SCENE, PREFAB, fixture, normal

# The importer saves its own preview content without a fixed GUID, so these three change with every export. Giving them
# one changes recovery signature files; do it together with the next change there, then remove this set.
PREVIEW_WITHOUT_FIXED_ID = {
    'Assets/Game/Content/Prefabs/Preview/ContentPreview.prefab.meta',
    'Assets/Game/Content/Prefabs/Preview/EditableProbe.prefab.meta',
    'Assets/Game/Scenes/Preview/ContentPreview.unity.meta',
}


def source_tree(source):
    config = fixture(source)
    bundle = json.loads(config.read_bytes())
    scene_url = 'db://assets/scenes/entry.fire'
    scene_index = len(bundle['uuids'])
    bundle['uuids'].append(LAUNCH_SCENE)
    bundle['scenes'] = {scene_url: scene_index}
    bundle['versions']['import'].extend([scene_index, 'a'])
    write_json(config, bundle)
    write_json(source/'import'/LAUNCH_SCENE[:2]/(LAUNCH_SCENE+'.a.json'), normal([
        {'__type__': 'cc.SceneAsset', 'scene': {'__id__': 1}},
        {'__type__': 'cc.Scene', '_name': 'Entry', '_children': [], '_components': []},
    ]))
    (source/'app.js').write_text('window._CCSettings={launchScene:'+json.dumps(scene_url)+'};')
    (source/'game.js').write_text('define("game.js",function(require,module,exports){module.exports={started:true};});require("game.js");')
    ref = lambda i: {'__id__': i}
    objects = [
        {'__type__': 'cc.Prefab', 'data': ref(1)},
        {'__type__': 'cc.Node', '_name': 'Owner', '_children': [ref(2), ref(4)], '_components': []},
    ]
    for index in (2, 4):
        objects.extend([
            {'__type__': 'cc.Node', '_name': 'Same name', '_parent': ref(1), '_children': [], '_components': [ref(index+1)]},
            {'__type__': 'cc.Sprite', 'node': ref(index), '_spriteFrame': {'__uuid__': FRAME}},
        ])
    write_json(next((source / 'import').rglob(PREFAB + '.*.json')), normal(objects))


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_native_sprite_and_each_prefab_object_across_clean_exports(tmp_path):
    source = tmp_path / 'source'
    source_tree(source)
    projects = []
    all_metadata = []
    editor = os.environ.get('GREA_UNITY_EDITOR', '/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity')
    for name in ('first', 'second'):
        out = tmp_path / name
        convert_package(source, 'unity6', out, offline=True)
        project = out / 'UnityProject'
        mapping = json.loads((project/'Analysis/Mappings/authored-asset-slots.json').read_bytes())
        assert len(mapping['slots']) == 2 and all(slot['status'] == 'import_planned' for slot in mapping['slots'])
        graph = project/mapping['slots'][0]['graph']
        # The graph is a conversion input outside Assets; fixed assets are written into the prefab the full import makes.
        assert graph.is_file() and graph.relative_to(project).parts[:2] == ('SourceRecovery', 'Graphs')
        for method in ('GreaRecoveryImporter.ImportBatchAsync', 'NativeAssetAdoption.Verify'):
            log = tmp_path / f'{name}-{method}.log'
            with TemporaryDirectory(prefix='grea-edit-',dir='/tmp') as temp:
                run = subprocess.run([editor, '-batchmode', '-nographics', *(['-quit'] if method.endswith('.Verify') else []),
                                      '-projectPath', str(project), '-executeMethod', 'Grea.'+method,
                                      '-logFile', str(log)], env={**os.environ, 'TMPDIR': str(temp)}, capture_output=True, timeout=360)
            assert run.returncode == 0, log.read_text(errors='replace')[-8000:]
        readback = project / 'Analysis/Readback'
        assets = json.loads((readback/'native-asset-readback.json').read_bytes())
        assert assets['adopted'] == 2 and assets['unresolved'] == 0
        assert {row['consumer'] for row in assets['slots']} == {'Image.sprite'}
        prefab, = json.loads((readback/'native-prefab-identities.json').read_bytes())['prefabs']
        keys = {row['key'] for row in prefab['objects']}
        ids = {row['fileId'] for row in prefab['objects']}
        assert len(keys) == len(ids) == len(prefab['objects']) and 0 not in ids
        assert len([key for key in keys if key.endswith('/gameObject')]) >= 3
        assert sum('/component/UnityEngine.UI.Image/' in key for key in keys)==2
        projects.extend((project, hashlib.sha256((project/'manifest.json').read_bytes()).hexdigest()))
        metadata = {file.relative_to(project).as_posix(): re.search(rb'^guid: ([a-f0-9]{32})$', file.read_bytes(), re.M)[1]
                    for file in (project/'Assets').rglob('*.meta')}
        assert 'Assets/Game/Scenes/Boot/Boot.unity.meta' in metadata
        all_metadata.append(metadata)
    assert all_metadata[0].keys() == all_metadata[1].keys()
    changed_ids = {path for path in all_metadata[0] if all_metadata[0][path] != all_metadata[1][path]}
    assert changed_ids <= PREVIEW_WITHOUT_FIXED_ID
    # Unity numbers the objects of a new prefab itself, so only those differ between two fresh exports; a reimport keeps
    # them with --prefab-identity-baseline (test_prefab_identity_replay_native.py).
    result = compare(*projects, tmp_path/'comparison')
    counts = result['counts']
    assert result['status'] == 'partial' and counts['slots']['compared'] == 2 and counts['containers']['compared'] == 1
    for table in ('slots', 'containers'):
        assert not any(counts[table][key] for key in ('changed', 'beforeOnly', 'afterOnly')), counts[table]
    assert counts['objects']['compared'] == len(prefab['objects'])
    assert not counts['objects']['beforeOnly'] and not counts['objects']['afterOnly']
    same = tmp_path/'same'
    shutil.copytree(projects[0], same, ignore=shutil.ignore_patterns('Library', 'Temp', 'Logs'))
    assert compare(*projects[:2], same, projects[1], tmp_path/'matched')['status'] == 'matched'
    # A changed reference in just one cold read must surface by its source field.
    assets['slots'][0]['fileId'] += 1
    write_json(readback/'native-asset-readback.json', assets)
    changed = compare(*projects, tmp_path/'changed')
    assert changed['status'] == 'partial' and changed['counts']['slots']['changed'] == 1
    assert changed['counts']['slots']['examples'][0]['key'][1] == assets['slots'][0]['component']
