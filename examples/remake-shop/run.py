#!/usr/bin/env python3
"""Walk the steps of the remake example that a program can do: recover, build the shop, accept it, build the web release.

What a person has to decide is in 二次开发/. Needs macOS and the supported Unity with its WebGL module; the web check needs Chrome, Edge or
Chromium. Everything is written below --output, which must be a new folder; nothing is published.
"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / 'src'))
STEPS = 'recover', 'build', 'accept', 'release'


def grea(*words, accept=(0,)):
    print('grea', *words, flush=True)
    done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, words)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
    receipt = json.loads(done.stdout)
    if done.returncode not in accept:
        raise SystemExit(json.dumps(receipt.get('error') or receipt, ensure_ascii=False, indent=1)[:3000])
    return receipt['result']


def recover(out):
    """Step 3. The one window that the function list names, as a project."""
    return grea('workflow', 'to-project', '--source', ROOT / 'examples/cocos-shop', '--output', out / 'recovered')['product']['facts']


def build(out):
    """Step 6. The converted project, the files of this example, and the window and scene that ShopSetup makes."""
    from grea.development.qa_steps import RUNTIMES, TARGETS
    from grea.features.workflow.editors import find_editor
    project = out / 'Project'
    converted = json.loads((out / 'recovered/report.json').read_text(encoding='utf-8'))['product']['path']
    shutil.copytree(converted, project, ignore=shutil.ignore_patterns('Temp', 'Logs', 'UserSettings'))
    shutil.copytree(HERE / 'Project', project, dirs_exist_ok=True)
    for name in RUNTIMES:
        shutil.copyfile(TARGETS / name, project / 'Assets/Shop/Tests' / name)
    manifest = project / 'Packages/manifest.json'
    packages = json.loads(manifest.read_text(encoding='utf-8'))
    packages['dependencies']['com.unity.modules.jsonserialize'] = '1.0.0'
    manifest.write_text(json.dumps(packages, indent=2) + '\n', encoding='utf-8', newline='\n')
    log = out / 'setup.log'
    done = subprocess.run([find_editor(), '-batchmode', '-quit', '-projectPath', project, '-executeMethod', 'Remake.EditorTools.ShopSetup.Run', '-logFile', log])
    if done.returncode or not (project / 'Assets/Shop/Shop.unity').is_file():
        raise SystemExit(f'Unity could not build the window, see {log}')
    return {'project': str(project)}


def accept(out):
    """Step 7. The same cases pass on the shop and fail on one that buys by itself."""
    suite = out / 'Project/Tools/QA/suite.json'
    player = grea('workflow', 'to-player', '--project', out / 'Project', '--output', out / 'player', '--define', 'SHOP_QA', '--suite', suite)
    broken = json.loads(suite.read_text(encoding='utf-8'))
    broken['runner'].update(app=player['product']['path'])
    broken['runner']['env'].update(SHOP_BROKEN='buys-by-itself', GREA_VIEWPORT='750x1334')
    path = suite.with_name('suite-broken.json')
    path.write_text(json.dumps(broken), encoding='utf-8')
    grea('qa', 'progression-suite', '--manifest', path, '--output', out / 'broken', '--only', 'untouched', accept=(2,))
    # Failing is not enough: something must be sold to a player who touched nothing, not a picture that could not be taken.
    row, = json.loads((out / 'broken/results.json').read_text(encoding='utf-8'))['cases']
    seen = json.loads((Path(row['attempts'][-1]['runDir']) / 'steps.json').read_text(encoding='utf-8'))
    if row['status'] != 'failed' or 'unexpected=Sold' not in seen['detail']:
        raise SystemExit(f"The broken shop was not caught for what it does: {row['status']}, {seen}")
    return {'status': player['status'], 'player': player['product']['path'], 'brokenShop': seen['detail']}


def release(out):
    """Step 8, as far as it goes on one machine: built, within the limits, starts. Not published."""
    web = out / 'web'
    grea('build', 'release-build', '--project', out / 'Project', '--platform', 'web', '--output', web)
    size = grea('build', 'release-size', '--build', web)
    smoke = grea('build', 'release-smoke', '--build', web)
    return {'size': size['verdict'], 'smoke': smoke['status']}


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--only', nargs='+', choices=STEPS, default=STEPS, help='Later steps use what earlier ones left in --output')
    options = parser.parse_args()
    folder = options.output.resolve()
    if options.only[0] == STEPS[0] and folder.exists():
        raise SystemExit(f'{folder} exists already; choose a new folder')
    folder.mkdir(parents=True, exist_ok=True)
    done = {name: globals()[name](folder) for name in STEPS if name in options.only}
    print(json.dumps(done, ensure_ascii=False, indent=1))
