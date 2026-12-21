#!/usr/bin/env python3
"""Build the game with Cocos Creator 3.8.8 from the command line, without its window.

uv run python examples/tide-toys/build.py --output outputs/tide-toys-web [--platform wechatgame] [--release]
Nothing is written into the example: the project is copied first. Builds for web by default.
"""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
VERSION = '3.8.8'
PLACES = {'darwin': f'/Applications/Cocos/Creator/{VERSION}/CocosCreator.app/Contents/MacOS/CocosCreator', 'win32': rf'C:\ProgramData\cocos\editors\Creator\{VERSION}\CocosCreator.exe'}
START = 'boot/Boot.scene'
# Creator 3 ends with this code after a successful build.
BUILT = 36


def creator():
    path = os.environ.get('COCOS_CREATOR') or PLACES.get(sys.platform)
    if not path or not Path(path).is_file():
        raise SystemExit(f'Cocos Creator {VERSION} was not found. Install it with Cocos Dashboard, or set COCOS_CREATOR to its program file.')
    return path


def build(output, platform='web-mobile', debug=True, project=None):
    """Return the folder with the finished build. The copy of the project stays next to it, so that the next build is quicker."""
    import json
    output = Path(output).resolve()
    copy = output / 'project'
    copy.mkdir(parents=True, exist_ok=True)
    for name in ('assets', 'settings'):
        shutil.rmtree(copy / name, ignore_errors=True)
        shutil.copytree((project or HERE / 'Project') / name, copy / name)
    for name in ('package.json', 'tsconfig.json'):
        shutil.copyfile((project or HERE / 'Project') / name, copy / name)
    scene = json.loads((copy / 'assets' / (START + '.meta')).read_text(encoding='utf-8'))['uuid']
    options = dict(platform=platform, debug=str(debug).lower(), startScene=scene, name='tide-toys', title='Tide Toys', buildPath='project://build', outputName=platform,
                   # File names with digests, so that a new version is not mixed with cached files of the old one.
                   md5Cache=str(not debug).lower())
    shutil.rmtree(copy / 'build' / platform, ignore_errors=True)
    log = output / f'{platform}.log'
    with log.open('w', encoding='utf-8') as stream:
        done = subprocess.run([creator(), '--project', copy, '--build', ';'.join(f'{key}={value}' for key, value in options.items())], stdout=stream, stderr=subprocess.STDOUT, timeout=1200)
    result = copy / 'build' / platform
    if done.returncode != BUILT or not list((result / 'src').glob('settings*.json')):
        lines = [line for line in log.read_text(encoding='utf-8', errors='replace').splitlines() if ' error' in line.lower()]
        raise SystemExit('\n'.join([f'The build failed with code {done.returncode}. Log: {log}', *lines[:20]]))
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--platform', default='web-mobile', choices=['web-mobile', 'web-desktop', 'wechatgame'])
    parser.add_argument('--release', action='store_true', help='Smaller code, and without the door for the acceptance run')
    args = parser.parse_args()
    print(build(args.output, args.platform, not args.release))
