"""Opt-in real Unity import and background Player check for source Prefab names."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

import pytest

from grea.recovery.io import write_json
from grea.recovery.pipeline.package import convert_package
from recovery.test_cocos38 import fixture38
from recovery.test_creator_dynamic_canvas_player import _foreground_pid

HERE = Path(__file__).resolve().parent
EDITOR = os.environ.get('GREA_UNITY_EDITOR', '/Applications/Unity/Hub/Editor/6000.7.1f1/Unity.app/Contents/MacOS/Unity')


@pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_PLAYER_TESTS') != '1' or sys.platform != 'darwin',
                    reason='set GREA_RUN_UNITY_PLAYER_TESTS=1 on macOS with Unity installed')
def test_creator_prefab_instantiation_uses_serialized_root_name(tmp_path):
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
    plan = json.loads((candidate / 'Assets/Game/Editor/Conversion/import-plan.json').read_bytes())
    prefab, = plan['sourcePrefabs']
    source_root, = (row for row in plan['nodes'] if row['sourceId'] == prefab['root'])
    source_name = source_root['name']
    assert source_name != Path(prefab['path']).stem
    now = datetime.now(timezone.utc)
    stamp = lambda minutes: (now + timedelta(minutes=minutes)).strftime('%Y-%m-%dT%H:%M:%SZ')
    native = tmp_path / 'native'
    cmd = [str(Path(sys.executable).parent / 'grea'), 'project', 'native-import', '--candidate', str(candidate),
           '--expected-manifest', hashlib.sha256(raw_manifest).hexdigest(), '--output', str(native),
           '--editor-path', EDITOR, '--budget-seconds', '600', '--deadline-utc', stamp(11),
           '--window-end-utc', stamp(12), '--execute']
    with (tmp_path / 'native-cli.log').open('w') as log:
        run = subprocess.run(cmd, stdout=log, stderr=subprocess.STDOUT, timeout=720)
    execution = json.loads((native / 'execution-result.json').read_bytes())
    assert run.returncode in (0, 1) and execution['processExitCode'] == 0, execution
    project = native / 'UnityProject'
    host = (project / 'Assets/Game/Scripts/SourcePackage/Unity/Creator38Startup.cs').read_text()
    value = next(line[len('using V = '):-1] for line in host.splitlines() if line.startswith('using V = '))
    body = (HERE / 'native/CreatorPrefabRootNamePlayer.cs').read_text()
    for key, replacement in [('VALUE', value), ('UUID', json.dumps(prefab['sourceId'].split(':', 1)[1])),
                             ('EXPECTED', json.dumps(source_name))]:
        body = body.replace('@@' + key + '@@', replacement)
    (project / 'Assets/CreatorPrefabRootNamePlayer.cs').write_text(body)
    editor = project / 'Assets/Editor'
    editor.mkdir(parents=True, exist_ok=True)
    (editor / 'CreatorPrefabRootNameBuild.cs').write_text('''using System;using UnityEditor;using UnityEditor.Build.Reporting;
public static class CreatorPrefabRootNameBuild {public static void Build(){var result=BuildPipeline.BuildPlayer(
new[]{"Assets/Game/Scenes/Creator38Entry.unity"},Environment.GetEnvironmentVariable("GREA_PREFAB_NAME_OUTPUT"),
BuildTarget.StandaloneOSX,BuildOptions.None);if(result.summary.result!=BuildResult.Succeeded)throw new Exception("build failed");}}''')
    app, build_log = tmp_path / 'Probe.app', tmp_path / 'build.log'
    build = subprocess.run([EDITOR, '-batchmode', '-nographics', '-quit', '-projectPath', str(project),
                            '-executeMethod', 'CreatorPrefabRootNameBuild.Build', '-logFile', str(build_log)],
                           env={**os.environ, 'GREA_PREFAB_NAME_OUTPUT': str(app)}, capture_output=True, text=True, timeout=600)
    assert build.returncode == 0 and app.exists(), build.stdout + build.stderr + build_log.read_text(errors='replace')[-6000:]
    info_path = app / 'Contents/Info.plist'
    info = plistlib.loads(info_path.read_bytes())
    info['LSBackgroundOnly'] = True
    info_path.write_bytes(plistlib.dumps(info))
    subprocess.run(['codesign', '--force', '--sign', '-', str(app)], check=True, capture_output=True)
    executable, foreground, runs = app / 'Contents/MacOS' / info['CFBundleExecutable'], _foreground_pid(), []
    for index in range(2):
        log = tmp_path / f'player-{index}.log'
        with subprocess.Popen([str(executable), '-batchmode', '-force-metal', '-screen-fullscreen', '0',
                               '-screen-width', '750', '-screen-height', '1334', '-logFile', str(log)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as player:
            deadline, samples, became_foreground = time.monotonic() + 90, 0, False
            while player.poll() is None and time.monotonic() < deadline:
                samples += 1
                became_foreground |= foreground() == player.pid
                time.sleep(.04)
            if player.poll() is None:
                player.terminate()
                player.wait(timeout=15)
                pytest.fail('Player timed out')
        text = log.read_text(errors='replace')
        assert player.returncode == 0 and samples and not became_foreground, text[-6000:]
        marker = next(line for line in text.splitlines() if line.startswith('CREATOR_PREFAB_ROOT_NAME_PASS '))
        runs.append(dict(exitCode=player.returncode, foregroundSamples=samples, becameForeground=became_foreground,
                         display=marker, logSha256=hashlib.sha256(log.read_bytes()).hexdigest()))
    write_json(tmp_path / 'verification.json', dict(sourceRootName=source_name, nativePrefabName=Path(prefab['path']).stem,
               requestedScreen=[750, 1334], runs=runs, passed=True))
