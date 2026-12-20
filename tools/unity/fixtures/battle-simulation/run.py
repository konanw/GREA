#!/usr/bin/env python3
"""Check that a battle played in a Unity Player is the battle a simulation computes, and that a lost one can be repeated.

Needs macOS and the supported Unity. --il2cpp compiles the scripts ahead of time as phones do; that takes longer.
"""

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from grea.features.workflow.editors import find_editor  # noqa: E402
from grea.kernel.unity_version import UNITY_EDITOR  # noqa: E402

SPEC = 'Tools/Battle/battle.json'
PLAN = (('刚开始', '3'), ('刚开始', '17'), ('刚开始', '18'), ('第 7 天', '24'), ('第 7 天', '25'), ('第 30 天', '30'))


def grea(*args, accept=(0,)):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, args)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8', cwd=ROOT)
    receipt = json.loads(done.stdout)
    if done.returncode not in accept:
        sys.exit(json.dumps(receipt['error'] or receipt, ensure_ascii=False, indent=1)[:3000])
    return receipt['result']


def prepare(out):
    project = out / 'Project'
    shutil.copytree(HERE / 'Assets', project / 'Assets')
    shutil.copytree(HERE / 'Tools', project / 'Tools')
    shutil.copytree(ROOT / 'tools/unity/framework/packages/com.grea.framework', project / 'Packages/com.grea.framework')
    (project / 'ProjectSettings').mkdir()
    (project / 'ProjectSettings/ProjectVersion.txt').write_text(f'm_EditorVersion: {UNITY_EDITOR}\n')
    (project / 'Packages/manifest.json').write_text(json.dumps(dict(dependencies={'com.unity.modules.imgui': '1.0.0', 'com.unity.test-framework': '1.9.0'},
                                                                    testables=['com.grea.framework']), indent=2))
    return project


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True, type=Path, help='New folder outside the repository')
    parser.add_argument('--il2cpp', action='store_true')
    parser.add_argument('--battles', type=int, default=40, help='Battles per entry of the plan')
    parser.add_argument('--unity', default=find_editor())
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True)
    project, app = prepare(out), out / 'Battle.app'

    # The records of the simulation hold the seeds; the Player then plays the same battles through its screen.
    accounts = json.loads((project / SPEC).read_text(encoding='utf-8'))['profiles']
    plan = []
    for number, (profile, level) in enumerate(PLAN):
        result = grea('qa', 'battle-simulate', '--project', project, '--spec', SPEC, '--output', out / f'simulation-{number}', '--profile', profile, '--level', level, '--battles', args.battles)
        seeds = [seed for found in result['cells'][0]['seeds'].values() for seed in found] or ['0000000000000001']
        plan += [dict(level=level, account=accounts[profile], seed=seed) for seed in seeds]
    (out / 'plan.json').write_text(json.dumps(plan, ensure_ascii=False), encoding='utf-8')

    log = out / 'build.log'
    began = time.monotonic()
    done = subprocess.run([args.unity, '-batchmode', '-nographics', '-projectPath', str(project), '-buildTarget', 'StandaloneOSX', '-executeMethod', 'BattleFixtureBuild.Run', '-logFile', str(log)],
                          env=dict(os.environ, FIXTURE_OUT=str(app), FIXTURE_IL2CPP='1' if args.il2cpp else '0'))
    if done.returncode:
        sys.exit(f'Unity exit {done.returncode}, see {log}')
    print('Player built in', round(time.monotonic() - began), 's', 'IL2CPP' if args.il2cpp else 'Mono', flush=True)
    subprocess.run(['plutil', '-replace', 'LSBackgroundOnly', '-bool', 'YES', str(app / 'Contents/Info.plist')], check=True)
    subprocess.run(['codesign', '--force', '--deep', '--sign', '-', str(app)], check=True, stderr=subprocess.DEVNULL)
    records = out / 'records'
    player = subprocess.run([str(next((app / 'Contents/MacOS').iterdir())), '-batchmode', '-logFile', str(out / 'player.log')], timeout=600, stdout=subprocess.DEVNULL,
                            env=dict(os.environ, GREA_BATTLE_PLAN=str(out / 'plan.json'), GREA_BATTLE_RECORDS=str(records), GREA_BATTLE_SPEED='20', CFFIXED_USER_HOME=str(out / 'home')))
    files = sorted(records.glob('*.json'))
    print('Player exit', player.returncode, 'battles', len(files), flush=True)
    failures = []
    for file, entry in zip(files, plan):
        record, result = json.loads(file.read_text(encoding='utf-8')), grea('qa', 'battle-replay', '--project', project, '--spec', SPEC, '--record', file, accept=(0, 1))
        good = result['same'] and not result['configChanged'] and record['seed'] == entry['seed']
        failures += [] if good else [file.name]
        print(' ', file.name, 'level', record['level'], 'seed', record['seed'], record['outcome'], 'events', record['events'], 'same as simulated' if good else json.dumps(result, ensure_ascii=False), flush=True)
    ok = len(files) == len(plan) and not failures and player.returncode == 3
    print('battle check', 'passed' if ok else 'FAILED')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
