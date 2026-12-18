"""Player regression for Creator 3 default Canvas projection and legacy clipping."""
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
def test_creator3_canvas_uses_window_and_legacy_viewport_stays_clipped(tmp_path):
    source = tmp_path / 'source'
    config = fixture38(source)
    data = json.loads(config.read_bytes())
    data['engineVersion'] = '3.4.1'
    data['hasPreloadScript'] = False
    write_json(config, data)
    write_json(source / 'settings.test.json', {'CocosEngine': '3.4.1'})
    engine = source / 'cocos-js/engine.js'
    engine.parent.mkdir()
    engine.write_text('System.register("engine",[],function(e){return {execute:function(){}};});')
    (source / 'entry.js').write_text('System.register("entry",[],function(e){return {execute:function(){}};});System.import("entry");')
    inputs = tmp_path / 'inputs.json'
    write_json(inputs, dict(schemaVersion=1, sourceProfile='cocos-3.4.1-bundle', inputs=[dict(id='source', path=str(source))]))
    report = convert_package(None, 'unity6', tmp_path / 'candidate', input_set_path=inputs, offline=True)
    assert report['sourceStartup']['status'] == 'installed'
    project = tmp_path / 'candidate/UnityProject'
    host = (project / 'Assets/Game/Scripts/SourcePackage/Unity/Creator38Startup.cs').read_text()
    value = next(line[len('using V = '):-1] for line in host.splitlines() if line.startswith('using V = '))
    (project / 'Assets/Creator38CanvasProjectionPlayer.cs').write_text(
        (HERE / 'native/Creator38CanvasProjectionPlayer.cs').read_text().replace('@@VALUE@@', value))
    editor = project / 'Assets/Editor'
    editor.mkdir(parents=True, exist_ok=True)
    (editor / 'Creator38CanvasProjectionBuild.cs').write_text('''using System;using UnityEditor;using UnityEditor.Build.Reporting;
public static class Creator38CanvasProjectionBuild {public static void Build(){var result=BuildPipeline.BuildPlayer(
new[]{"Assets/Game/Scenes/Creator38Entry.unity"},Environment.GetEnvironmentVariable("GREA_CANVAS_PROJECTION_OUTPUT"),
BuildTarget.StandaloneOSX,BuildOptions.None);if(result.summary.result!=BuildResult.Succeeded)throw new Exception("build failed");}}''')
    app = tmp_path / 'Probe.app'
    build_log = tmp_path / 'build.log'
    build = subprocess.run([EDITOR, '-batchmode', '-nographics', '-quit', '-projectPath', str(project),
                            '-executeMethod', 'Creator38CanvasProjectionBuild.Build', '-logFile', str(build_log)],
                           env={**os.environ, 'GREA_CANVAS_PROJECTION_OUTPUT': str(app)},
                           capture_output=True, text=True, timeout=600)
    assert build.returncode == 0 and app.exists(), build.stdout + build.stderr + build_log.read_text(errors='replace')[-6000:]
    info_path = app / 'Contents/Info.plist'
    info = plistlib.loads(info_path.read_bytes())
    info['LSBackgroundOnly'] = True
    info_path.write_bytes(plistlib.dumps(info))
    subprocess.run(['codesign', '--force', '--sign', '-', str(app)], check=True, capture_output=True)
    executable = app / 'Contents/MacOS' / info['CFBundleExecutable']
    foreground = _foreground_pid()
    runs = []
    for run in range(2):
        log = tmp_path / f'player-{run}.log'
        with subprocess.Popen([str(executable), '-batchmode', '-force-metal', '-screen-fullscreen', '0',
                               '-screen-width', '750', '-screen-height', '1334', '-logFile', str(log)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as player:
            deadline = time.monotonic() + 90
            samples = 0
            became_foreground = False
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
        marker = next(line for line in text.splitlines() if line.startswith('CREATOR38_CANVAS_PROJECTION_PASS '))
        runs.append(dict(exitCode=player.returncode, foregroundSamples=samples, becameForeground=became_foreground,
                         display=marker, logSha256=hashlib.sha256(log.read_bytes()).hexdigest()))
    write_json(tmp_path / 'verification.json', dict(requestedScreen=[750,1334], requestedRenderTarget=[240,520],
               expectedDesignSize=[240,400], runs=runs, passed=True))
