"""The saved native inventory must cover metadata for every generated asset root."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import subprocess
import sys

import pytest

from grea.recovery.layout.standard import unity_output_paths


def test_generated_script_identity_survives_independent_exports_and_existing_metadata(tmp_path):
    from grea.recovery.targets.unity_namespaces import apply_generated_root

    snapshots = []
    for name in ('one', 'two'):
        project = tmp_path / name
        scripts = project / 'Assets/Game/Scripts'
        scripts.mkdir(parents=True)
        emitted = scripts / 'Listener.cs'
        emitted.write_text('public class Listener {}')
        owned = scripts / 'Existing.cs'
        owned.write_text('namespace Grea { public class Existing {} }')
        owned.with_suffix('.cs.meta').write_text('fileFormatVersion: 2\nguid: ' + 'a' * 32 + '\n')
        apply_generated_root(project)
        snapshots.append(emitted.with_suffix('.cs.meta').read_text())
        assert owned.with_suffix('.cs.meta').read_text().endswith('a' * 32 + '\n')
    assert snapshots[0] == snapshots[1] and 'a' * 32 not in snapshots[0]


def test_saved_metadata_includes_resources_scripts_and_plugins():
    roots = [PurePosixPath(root) for root in unity_output_paths()['metaRoots']]
    for asset in (
        'Assets/Game/Resources/Example/settings.json.meta',
        'Assets/Game/Scripts/SourcePackage/Example.cs.meta',
        'Assets/Plugins/Example/LICENSE.meta',
    ):
        assert any(PurePosixPath(asset).is_relative_to(root) for root in roots), asset


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_NATIVE_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_NATIVE_TESTS=1 on macOS with Unity installed')
def test_native_import_records_generated_metadata_once_and_can_freeze(tmp_path):
    from recovery.test_cocos38 import fixture38
    from grea.recovery.io import write_json
    from grea.recovery.pipeline.package import convert_package
    from grea.recovery.pipeline.package_modules import freeze_native_resources
    from grea.recovery.candidate_snapshot import snapshot, verify

    source = tmp_path / 'source'
    config = fixture38(source)
    data = json.loads(config.read_bytes())
    data.update(engineVersion='3.4.1', hasPreloadScript=False)
    write_json(config, data)
    write_json(source / 'settings.test.json', {'CocosEngine': '3.4.1'})
    engine = source / 'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source / 'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    inputs = tmp_path / 'inputs.json'
    write_json(inputs, dict(schemaVersion=1, sourceProfile='cocos-3.4.1-bundle', inputs=[dict(id='source', path=str(source))]))
    convert_package(None, 'unity6', tmp_path / 'candidate', input_set_path=inputs, offline=True)
    candidate = tmp_path / 'candidate/UnityProject'
    raw_manifest = (candidate / 'manifest.json').read_bytes()
    manifest = json.loads(raw_manifest)
    originals = [row['path'] for row in manifest['files']]
    resource = next(path for path in originals if path.startswith('Assets/Game/Content/Config/ResourcePackages/') and path.endswith('.json'))
    script = next(path for path in originals if path.startswith('Assets/Game/Scripts/SourcePackage/') and path.endswith('.cs'))
    now = datetime.now(timezone.utc)
    stamp = lambda minutes: (now + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')
    editor = os.environ.get('GREA_UNITY_EDITOR', '/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity')
    out = tmp_path / 'native'
    cmd = [str(Path(sys.executable).parent / 'grea'), 'project', 'native-import', '--candidate', str(candidate),
           '--expected-manifest', hashlib.sha256(raw_manifest).hexdigest(), '--output', str(out),
           '--editor-path', editor, '--budget-seconds', '600', '--deadline-utc', stamp(11),
           '--window-end-utc', stamp(12), '--execute']
    with (tmp_path / 'native-cli.log').open('w') as log:
        run = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=720)
    execution = json.loads((out / 'execution-result.json').read_bytes())
    assert run.returncode in (0, 1) and execution['processExitCode'] == 0, execution
    project = out / 'UnityProject'
    raw_readback = (project / 'Analysis/Readback/editor-readback.json').read_bytes()
    readback = json.loads(raw_readback)
    native = readback['nativeFiles']
    assert len({row['path'] for row in native}) == len(native)
    native_by_path = {row['path']: row['sha256'] for row in native}
    for path in (resource, script):
        meta = path + '.meta'
        assert native_by_path[meta] == hashlib.sha256((project / meta).read_bytes()).hexdigest()
    frozen = tmp_path / 'frozen'
    result = freeze_native_resources(project, hashlib.sha256(raw_manifest).hexdigest(),
                                     hashlib.sha256(raw_readback).hexdigest(), frozen)
    _, frozen_manifest, files, _ = snapshot(frozen)
    verify(frozen, files)
    assert result['sourceAcceptance'] == frozen_manifest['resourceFreeze']['sourceAcceptance'] == 'not_granted'
    for path in (resource, script):
        assert (frozen / (path + '.meta')).read_bytes() == (project / (path + '.meta')).read_bytes()
    prefab, = readback['sourcePrefabs']
    from grea.recovery.targets.unity import guid
    expected = guid(manifest['namespace'], 'source-prefab/' + prefab['sourceId'])
    assert prefab['guid'] == expected
    assert ('guid: ' + expected) in (project / (prefab['path'] + '.meta')).read_text()
