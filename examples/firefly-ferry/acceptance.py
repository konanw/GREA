#!/usr/bin/env python3
"""Play the game from an empty account to the last level in a real Player, start it again and check the save. macOS and the supported Unity.

The Player runs in the background with a virtual pointer; nothing takes the mouse or the focus. Everything stays in the output folder.
"""
import argparse
import json
from pathlib import Path
import random
import subprocess
import sys

from create import HERE, ROOT, create

SAVE = 'Library/Application Support/org.grea.samples.fireflyferry/save/player/save.v1'


def grea(*words, accept=(0,)):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, words)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
    receipt = json.loads(done.stdout)
    if done.returncode not in accept:
        raise SystemExit(json.dumps(receipt.get('error') or receipt, ensure_ascii=False, indent=1)[:3000])
    return receipt['result']


def suite(project, speed):
    """Manifest for grea qa progression-suite: the game has no server, so its save file is what is checked."""
    scene = lambda name: str(project / f'Tools/QA/scenarios/{name}.json')
    fast = dict(FERRY_SPEED=str(speed))
    return dict(schemaVersion=1, contract='grea-qa-progression-suite/1', profiles=dict(local=str(project / 'Tools/QA')), runner=dict(
        app='/Player.app', save=dict(file=SAVE, format='grea-save'), player=dict(scenarioEnv='GREA_STEPS_SCENARIO', timeoutSeconds=300),
        env=dict(GREA_STEPS_CAPTURE_DIR='{run}/captures', GREA_STEPS_RESULT='{run}/steps.json'), textAudit=dict(mode='fail')), cases=[
            dict(id='first-steps', profile='local', scenario=scene('first-steps'), seed='fresh', ledger=[
                dict(path='lamp', equals=1), dict(path='signinDays', equals=1), dict(path='settings.privacy', equals=True)]),
            dict(id='campaign', profile='local', scenario=scene('campaign'), seed='fresh', env=fast, timeoutSeconds=1200, ledger=[
                dict(path='version', equals=1)], cold=dict(scenario=scene('after-campaign'), ledgerUnchanged=True)),
            dict(id='endless', profile='local', scenario=scene('endless'), seed='case:campaign', env=fast, ledger=[dict(path='battles', delta=1)]),
            dict(id='english', profile='local', scenario=scene('english'), seed='case:campaign', ledger=[
                dict(path='settings.language', equals='en'), dict(path='battles', delta=1), dict(path='crew[id=whisperer].star', equals=2)])])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--output', required=True, type=Path, help='A new folder outside the repository, or below its ignored outputs folder')
    parser.add_argument('--speed', type=float, default=10, help='How much faster than real time battles run')
    parser.add_argument('--replays', type=int, default=6, help='Recorded battles to compute again without Unity')
    args = parser.parse_args()
    out = args.output.resolve()
    project = create(out / 'Project', tests=True)
    (out / 'suite.json').write_text(json.dumps(suite(project, args.speed), ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    report = grea('workflow', 'to-player', '--project', project, '--output', out / 'Player', '--define', 'FERRY_QA', '--suite', out / 'suite.json', accept=(0, 1, 3))
    print('build and suite:', report['status'], json.dumps(report['product'].get('facts', {}), ensure_ascii=False))
    records = sorted((out / 'Player').rglob('battles/battle-*.json'))
    chosen = random.Random(1).sample(records, min(args.replays, len(records)))
    same = [grea('qa', 'battle-replay', '--project', project, '--spec', 'Tools/Battle/battle.json', '--record', path, accept=(0, 1))['same'] for path in chosen]
    print(f'battles recorded: {len(records)}; the same when computed again: {sum(same)} of {len(same)}')
    print('pictures:', *sorted({str(path.parent) for path in (out / 'Player').rglob('captures/*.png')}), sep='\n  ')
    ok = report['status'] == 'ok' and records and all(same)
    print('acceptance', 'passed' if ok else 'FAILED')
    sys.exit(0 if ok else 1)


if __name__ == '__main__':
    main()
