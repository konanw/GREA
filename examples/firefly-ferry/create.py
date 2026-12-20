#!/usr/bin/env python3
"""Make a Unity project of Firefly Ferry that can be opened at once: the sources of this folder, the framework package and the computed sounds.

With --online the game can also replace its content without a new app (YooAsset) and talk to a server (com.grea.server-client). That needs the network:
once for the libraries, and again when Unity opens the project for the first time.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRAMEWORK = 'com.grea.framework'


def create(output, tests=False, online=False):
    output = Path(output).resolve()
    if output.exists():
        raise SystemExit(f'{output} exists already; choose a new folder')
    if output.is_relative_to(HERE):
        raise SystemExit('choose a folder outside the example')
    shutil.copytree(HERE / 'Project', output, ignore=shutil.ignore_patterns('Library', 'Temp', 'Logs', 'obj', 'UserSettings', '*.csproj', '*.sln', '.DS_Store'))
    shutil.copytree(ROOT / 'tools/unity/framework/packages' / FRAMEWORK, output / 'Packages' / FRAMEWORK)
    subprocess.run([sys.executable, str(HERE / 'sound.py'), '--output', str(output / 'Assets/Game/Content/Audio')], check=True, stdout=subprocess.DEVNULL)
    if online:
        sys.path.insert(0, str(ROOT / 'src'))
        from grea.kernel import yooasset_pin
        manifest = output / 'Packages/manifest.json'
        document = json.loads(manifest.read_text(encoding='utf-8'))
        document['dependencies'].update({yooasset_pin.PACKAGE: yooasset_pin.SOURCE, 'com.unity.modules.unitywebrequest': '1.0.0', 'com.unity.modules.androidjni': '1.0.0'})
        manifest.write_text(json.dumps(document, indent=2) + '\n', encoding='utf-8')
        from grea.development.server_config import unity_client
        unity_client(output)
        release = output / 'Release/release.json'
        release.write_text(json.dumps(dict(json.loads(release.read_text(encoding='utf-8')), contentBuild='Ferry.EditorTools.FerryContentBuild.App'), indent=1) + '\n', encoding='utf-8')
        # The lock file belongs to the project without these packages; Unity writes a new one.
        (output / 'Packages/packages-lock.json').unlink()
    if tests:
        # The step runner of GREA, compiled only where FERRY_QA is defined (see Assets/Game/Tests/Player).
        sys.path.insert(0, str(ROOT / 'src'))
        from grea.development.qa_steps import RUNTIMES, TARGETS
        for name in RUNTIMES:
            shutil.copyfile(TARGETS / name, output / 'Assets/Game/Tests/Player' / name)
    return output


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, help='A new folder for the project')
    parser.add_argument('--tests', action='store_true', help='Also add what the automatic Player tests need')
    parser.add_argument('--online', action='store_true', help='Also add content updates and the server client')
    args = parser.parse_args()
    print(create(args.output, args.tests, args.online))
