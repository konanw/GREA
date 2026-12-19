"""Build a converted project's background Player the way a game does, and run it without taking the screen.

Shared by the opt-in Player tests, so that a new mandatory build step is added in one place.
"""
import ctypes
import hashlib
import os
from pathlib import Path
import plistlib
import subprocess
import sys
import time

import pytest

from grea.kernel.unity_version import UNITY_EDITOR

EDITOR = os.environ.get('GREA_UNITY_EDITOR', f'/Applications/Unity/Hub/Editor/{UNITY_EDITOR}/Unity.app/Contents/MacOS/Unity')
requires_player = pytest.mark.skipif(os.environ.get('GREA_RUN_UNITY_PLAYER_TESTS') != '1' or sys.platform != 'darwin',
                                     reason='set GREA_RUN_UNITY_PLAYER_TESTS=1 on macOS with Unity installed')

# The content package comes first: the preprocess step of a converted project refuses a Player without it.
BUILD = '''using System;using UnityEditor;using UnityEditor.Build.Reporting;
public static class CreatorPlayerTestBuild {public static void Build(){
Grea.CreatorAssetBuild.BuildContent(BuildTarget.StandaloneOSX);
var result=BuildPipeline.BuildPlayer(new[]{"Assets/Game/Scenes/Creator38Entry.unity"},
Environment.GetEnvironmentVariable("GREA_PLAYER_TEST_OUTPUT"),BuildTarget.StandaloneOSX,BuildOptions.None);
if(result.summary.result!=BuildResult.Succeeded)throw new Exception("build failed");}}'''


def startup_value_type(project):
    """The value type the generated startup host names V; the probes are compiled against it."""
    host = (project / 'Assets/Game/Scripts/SourcePackage/Unity/Creator38Startup.cs').read_text()
    return next(line[len('using V = '):-1] for line in host.splitlines() if line.startswith('using V = '))


def build_player(project, tmp_path):
    editor = project / 'Assets/Editor'
    editor.mkdir(parents=True, exist_ok=True)
    (editor / 'CreatorPlayerTestBuild.cs').write_text(BUILD)
    app, log = tmp_path / 'Probe.app', tmp_path / 'build.log'
    build = subprocess.run([EDITOR, '-batchmode', '-nographics', '-quit', '-projectPath', str(project),
                            '-executeMethod', 'CreatorPlayerTestBuild.Build', '-logFile', str(log)],
                           env={**os.environ, 'GREA_PLAYER_TEST_OUTPUT': str(app)}, capture_output=True, text=True, timeout=600)
    assert build.returncode == 0 and app.exists(), build.stdout + build.stderr + log.read_text(errors='replace')[-6000:]
    info_path = app / 'Contents/Info.plist'
    info = plistlib.loads(info_path.read_bytes())
    info['LSBackgroundOnly'] = True
    info_path.write_bytes(plistlib.dumps(info))
    subprocess.run(['codesign', '--force', '--sign', '-', str(app)], check=True, capture_output=True)
    return app


def run_player(app, tmp_path, marker, runs=2):
    """Run the Player to its own exit; every run must log the marker and never come to the foreground."""
    info = plistlib.loads((app / 'Contents/Info.plist').read_bytes())
    foreground, results = _foreground_pid(), []
    for index in range(runs):
        log = tmp_path / f'player-{index}.log'
        with subprocess.Popen([str(app / 'Contents/MacOS' / info['CFBundleExecutable']), '-batchmode', '-force-metal',
                               '-screen-fullscreen', '0', '-screen-width', '750', '-screen-height', '1334', '-logFile', str(log)],
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) as player:
            deadline, samples, became_foreground = time.monotonic() + 90, 0, False
            while player.poll() is None and time.monotonic() < deadline:
                samples += 1
                became_foreground |= foreground() == player.pid
                time.sleep(.04)
            if player.poll() is None:
                player.terminate()
                player.wait(timeout=15)
                pytest.fail('Player timed out: ' + (log.read_text(errors='replace')[-6000:] if log.exists() else 'no log'))
        text = log.read_text(errors='replace')
        assert player.returncode == 0 and samples and not became_foreground, text[-6000:]
        display = next((line for line in text.splitlines() if line.startswith(marker)), None)
        assert display is not None, text[-6000:]
        results.append(dict(exitCode=player.returncode, foregroundSamples=samples, becameForeground=became_foreground,
                            display=display, logSha256=hashlib.sha256(log.read_bytes()).hexdigest(), text=text))
    return results


def record(results):
    return [{key: value for key, value in row.items() if key != 'text'} for row in results]


def _foreground_pid():
    appkit = ctypes.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
    objc = ctypes.CDLL('/usr/lib/libobjc.A.dylib')
    pointer = ctypes.c_void_p
    objc.objc_getClass.argtypes = [ctypes.c_char_p]
    objc.objc_getClass.restype = pointer
    objc.sel_registerName.argtypes = [ctypes.c_char_p]
    objc.sel_registerName.restype = pointer
    send = ctypes.CFUNCTYPE(pointer, pointer, pointer)(("objc_msgSend", objc))
    integer = ctypes.CFUNCTYPE(ctypes.c_int, pointer, pointer)(("objc_msgSend", objc))
    workspace = send(objc.objc_getClass(b"NSWorkspace"), objc.sel_registerName(b"sharedWorkspace"))
    front, pid = map(objc.sel_registerName, (b"frontmostApplication", b"processIdentifier"))
    assert appkit
    return lambda: integer(send(workspace, front), pid)
