#!/usr/bin/env python3
"""Make a Unity project of Firefly Ferry that can be opened at once: the sources of this folder, the framework package and the computed sounds."""
import argparse
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FRAMEWORK = 'com.grea.framework'


def create(output, tests=False):
    output = Path(output).resolve()
    if output.exists():
        raise SystemExit(f'{output} exists already; choose a new folder')
    if output.is_relative_to(HERE):
        raise SystemExit('choose a folder outside the example')
    shutil.copytree(HERE / 'Project', output, ignore=shutil.ignore_patterns('Library', 'Temp', 'Logs', 'obj', 'UserSettings', '*.csproj', '*.sln', '.DS_Store'))
    shutil.copytree(ROOT / 'tools/unity/framework/packages' / FRAMEWORK, output / 'Packages' / FRAMEWORK)
    subprocess.run([sys.executable, str(HERE / 'sound.py'), '--output', str(output / 'Assets/Game/Content/Audio')], check=True, stdout=subprocess.DEVNULL)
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
    args = parser.parse_args()
    print(create(args.output, args.tests))
