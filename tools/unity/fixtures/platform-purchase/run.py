#!/usr/bin/env python3
"""Build the purchase fixture on the template project and run its scenarios in background Players.

    uv run python tools/unity/fixtures/platform-purchase/run.py --out <new directory> [--unity <Unity executable>]

--unity names another installation of the same Unity version.

Steps (each can be skipped once its output exists, so a repaired step continues in the same directory):
  project  the template project (counter-composition on com.grea.framework) with this fixture, the step runner, the
           viewport runtime and the server client
  tests    the framework's EditMode tests in that project
  server   a scaffolded game server whose orders wait for the channel's callback
  player   the Player, made a background app with a 750x1334 viewport
  suite    against the server: cancel, buy again, cut the network after paying, restart, find the purchase granted
  alone    the same without a server, and the outcomes a channel can give, on the simulated orders
"""
import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import xml.etree.ElementTree as ElementTree
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from grea.kernel.unity_version import UNITY_EDITOR  # noqa: E402

UNITY = f'/Applications/Unity/Hub/Editor/{UNITY_EDITOR}/Unity.app/Contents/MacOS/Unity'
STEPS = ('project', 'tests', 'server', 'player', 'suite', 'alone')


def call(*command, **options):
    print('$', *command, flush=True)
    return subprocess.run(list(map(str, command)), check=True, **options)


def grea(*arguments):
    """Run the checkout's own grea command; its JSON reply is printed only when it fails."""
    command = [str(Path(sys.executable).with_name('grea')), *map(str, arguments)]
    print('$ grea', *command[1:], flush=True)
    done = subprocess.run(command, capture_output=True, text=True)
    if done.returncode:
        sys.exit(done.stdout[-3000:] + done.stderr[-3000:])


def unity(args, *arguments, log, **env):
    done = subprocess.run([args.unity, '-batchmode', '-projectPath', str(args.out / 'Project'), '-buildTarget', 'OSXUniversal',
                           *arguments, '-logFile', str(args.out / log)], env={**os.environ, **env})
    if done.returncode:
        sys.exit(f'Unity exited with {done.returncode}; see {args.out / log}')


def project(args):
    target = args.out / 'Project'
    call(sys.executable, ROOT / 'scripts/testing/prepare-unity-framework.py', '--output', target)
    manifest = json.loads((target / 'Packages/manifest.json').read_text(encoding='utf-8'))
    for module in ('screencapture', 'imageconversion'):
        manifest['dependencies'][f'com.unity.modules.{module}'] = '1.0.0'
    (target / 'Packages/manifest.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    shutil.copytree(HERE / 'Assets', target / 'Assets', dirs_exist_ok=True)
    grea('qa', 'steps-stage', '--project', target, '--out', args.out / 'steps-stage', '--directory', 'Assets/QA')
    grea('qa', 'viewport-stage', '--project', target, '--out', args.out / 'viewport-stage')
    for stage in ('steps-stage', 'viewport-stage'):
        shutil.copytree(args.out / stage / 'Assets', target / 'Assets', dirs_exist_ok=True)
    grea('server', 'unity-client', '--project', target)


def tests(args):
    results = args.out / 'editmode.xml'
    unity(args, '-runTests', '-testPlatform', 'EditMode', '-testResults', str(results), log='editmode.log')
    root = ElementTree.parse(results).getroot()
    cases = [case for case in root.iter('test-case') if '.Platform' in case.get('classname', '')]
    print('EditMode', root.get('result'), 'total', root.get('total'), 'passed', root.get('passed'), 'platform cases', len(cases))
    for case in cases:
        print(' ', case.get('result'), case.get('name'))


def server(args):
    grea('server', 'server-go-project', '--output', args.out / 'Server', '--game', 'purchase', '--module', 'example.com/purchase')
    grea('server', 'build-local', '--project', args.out / 'Server', '--package', './cmd/server', '--out', args.out / 'server-build')
    config = json.loads((args.out / 'Server/configs/local/server.json').read_text(encoding='utf-8'))
    config['billing'] = dict(provider=dict(type='sandbox', keyFile='set-by-companion'), reconcileEvery='1s', expireAfter='1h')
    (args.out / 'bundle').mkdir()
    (args.out / 'bundle/server.json').write_text(json.dumps(config, indent=1) + '\n', encoding='utf-8')


def player(args):
    app = args.out / 'Build/Purchase.app'
    unity(args, '-executeMethod', 'PurchaseBuild.Run', log='build.log', FIXTURE_OUT=str(app))
    call('plutil', '-replace', 'LSBackgroundOnly', '-bool', 'YES', app / 'Contents/Info.plist')
    call('codesign', '--force', '--deep', '--sign', '-', app)
    grea('qa', 'viewport-player', '--app', app, '--out', args.out / 'Player', '--viewport', '750x1334')


def suite(args):
    binary = json.loads((args.out / 'server-build/build.json').read_text(encoding='utf-8'))['binary']
    binary = args.out / 'server-build' / Path(binary['path'] if isinstance(binary, dict) else binary).name
    manifest = dict(
        schemaVersion=1, contract='grea-qa-progression-suite/1',
        runner=dict(
            app=str(args.out / 'Player/Purchase.app'),
            server=dict(command=[str(binary), 'companion', '-bundle', '{profile}', '-data', '{data}'],
                        readyEnv='GREA_SERVER_READY_JSON', readyPrefix='GREA_SERVER_READY '),
            player=dict(scenarioEnv='GREA_STEPS_SCENARIO', diagnosticPatterns=['blocked step=', 'assertion step=']),
            env=dict(GREA_STEPS_CAPTURE_DIR='{run}/captures', PURCHASE_SAVE='{data}/client', GREA_VIEWPORT='750x1334'),
            beforePlayer=dict(command=[sys.executable, str(HERE / 'channel.py'), '{data}']),
            gateway='gateway.jsonl',
            snapshot=dict(sqlite='server-data/db/game.sqlite3', query='SELECT state FROM grea_aggregates', jsonColumnKey='total')),
        profiles=dict(local=str(args.out / 'bundle')),
        cases=[dict(id='cancel-rebuy-cut-restart', profile='local', scenario=str(HERE / 'scenarios/buy-cut.json'), seed='fresh',
                    cold=dict(scenario=str(HERE / 'scenarios/restart-granted.json')))])
    (args.out / 'suite.json').write_text(json.dumps(manifest, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    grea('qa', 'steps-check', '--scenarios', HERE / 'scenarios', '--out', args.out / 'steps-check')
    grea('qa', 'progression-suite', '--manifest', args.out / 'suite.json', '--out', args.out / 'suite')
    for log in sorted((args.out / 'suite').rglob('player.log')):
        show(log)
    for path in sorted((args.out / 'suite').rglob('billing.sqlite3')):
        database = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        print(path.relative_to(args.out), 'orders', database.execute('SELECT status, late FROM grea_orders ORDER BY created_ms').fetchall(),
              'refunds', database.execute('SELECT transaction_id, status FROM grea_payment_refunds').fetchall())


def alone(args):
    executable = next((args.out / 'Player/Purchase.app/Contents/MacOS').iterdir())
    for name, scenes in (('outcomes', ['outcomes']), ('restart', ['buy-cut', 'restart-granted'])):
        home = args.out / 'alone' / name
        for scene in scenes:
            run = home / scene
            (run / 'home').mkdir(parents=True)
            env = {**os.environ, 'GREA_STEPS_SCENARIO': str(HERE / f'scenarios/{scene}.json'), 'GREA_STEPS_RESULT': str(run / 'result.json'),
                   'GREA_STEPS_CAPTURE_DIR': str(run / 'captures'), 'GREA_VIEWPORT': '750x1334', 'PURCHASE_SAVE': str(home / 'save'),
                   'CFFIXED_USER_HOME': str(run / 'home')}
            done = subprocess.run([str(executable), '-batchmode', '-force-metal', '-logFile', str(run / 'player.log')], env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=240)
            show(run / 'player.log')
            print(name, scene, 'exit', done.returncode, flush=True)
            if done.returncode:
                sys.exit(1)


def show(log):
    for line in log.read_text(encoding='utf-8', errors='replace').splitlines():
        if line.startswith('GREA-STEPS') and (' step=' in line or 'platform' in line or 'case ' in line or 'completed' in line or 'detail' in line):
            print(' ', line.split(' ', 2)[2])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--unity', default=UNITY)
    parser.add_argument('--only', nargs='+', choices=STEPS, default=STEPS)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    for step in STEPS:
        if step in args.only:
            print('==', step, flush=True)
            globals()[step](args)


if __name__ == '__main__':
    main()
