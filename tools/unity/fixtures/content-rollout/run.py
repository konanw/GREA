#!/usr/bin/env python3
"""Rehearse content updates with a real Android app: share, larger share, rollback, content that breaks the start, no network.

Steps (--only runs some of them):
  app      build the small game of this folder for Android, with content v1 inside
  content  build and publish content v1 (from the app), v2 (good) and v3 (breaks the start) into a store
  drill    serve the store locally and start the game on --device as several players; writes drill.json
"""

import argparse
import functools
import http.server
import json
import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
sys.path.insert(0, str(ROOT / 'src'))
from grea.development.release import content  # noqa: E402
from grea.development.release.android_smoke import Device, connect  # noqa: E402
from grea.development.release.android_tools import find_adb  # noqa: E402
from grea.features.workflow.editors import find_editor  # noqa: E402
from grea.kernel import yooasset_pin as yooasset  # noqa: E402
from grea.kernel.unity_version import UNITY_EDITOR  # noqa: E402

STEPS = ('app', 'content', 'drill')
APP, PORT, BUILD = 'org.grea.fixture.content', 8123, 7
SERVER = f'http://127.0.0.1:{PORT}'
MESSAGES = dict(v1='#225588 first', v2='#228855 second', v3='#aa3333 broken')


def grea(*args):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, args)], stdout=subprocess.PIPE, text=True, encoding='utf-8', cwd=ROOT)
    receipt = json.loads(done.stdout)
    if done.returncode:
        sys.exit(json.dumps(receipt['error'] or receipt['diagnostics'], ensure_ascii=False, indent=1))
    return receipt['result']


def write(project, version):
    (project / 'Assets/ContentFixture/Content/message.txt').write_text(MESSAGES[version] + '\n')
    (project / 'Assets/ContentFixture/version.txt').write_text(version + '\n')


def app(args):
    project = args.out / 'Project'
    for name in ('Packages', 'ProjectSettings'):
        (project / name).mkdir(parents=True)
    shutil.copytree(HERE / 'Assets', project / 'Assets')
    shutil.copytree(ROOT / 'tools/unity/framework/packages/com.grea.framework', project / 'Packages/com.grea.framework')
    (project / 'ProjectSettings/ProjectVersion.txt').write_text(f'm_EditorVersion: {UNITY_EDITOR}\n')
    modules = ('androidjni', 'imgui', 'jsonserialize', 'unitywebrequest')
    (project / 'Packages/manifest.json').write_text(json.dumps(dict(dependencies={
        yooasset.PACKAGE: yooasset.SOURCE, **{f'com.unity.modules.{name}': '1.0.0' for name in modules}}), indent=2))
    (project / 'Assets/ContentFixture/Resources').mkdir()
    (project / 'Assets/ContentFixture/Resources/fixture.json').write_text(json.dumps(dict(server=SERVER, builtin='v1', build=BUILD)))
    (project / 'Assets/ContentFixture/Content').mkdir(exist_ok=True)
    (project / 'Assets/ContentFixture/Content/shared.txt').write_text('the same in every version\n' * 2000)
    write(project, 'v1')
    (project / 'Release').mkdir()
    (project / 'Release/release.json').write_text(json.dumps(dict(contract='grea-release-config/1', applicationId=APP, scenes=['Assets/ContentFixture/Boot.unity'],
                                                                  contentBuild='ContentFixtureBuild.App')))
    grea('build', 'release-build', '--project', project, '--platform', 'android', '--build-number', BUILD, '--output', args.out / 'App')


def built(args):
    """The app's own build: its project copy has every generated file, so later content is built there from the same code."""
    return args.out / 'App/workspace'


def make(args):
    store, work = args.out / 'Store', built(args)
    bundles = work / 'Bundles/Android/Main'
    shutil.rmtree(store, ignore_errors=True)  # A repeated run starts over; the content build refuses an old folder as well.
    publish = ('build', 'content-publish', '--store', store, '--build', args.out / 'App')
    grea(*publish, '--version', 'v1', '--source', bundles / 'v1')
    for version in ('v2', 'v3'):
        write(work, version)
        shutil.rmtree(bundles / version, ignore_errors=True)
        log = args.out / f'content-{version}.log'
        done = subprocess.run([args.unity, '-batchmode', '-nographics', '-projectPath', str(work), '-buildTarget', 'Android', '-executeMethod',
                               'ContentFixtureBuild.Content', '-logFile', str(log)])
        if done.returncode:
            sys.exit(f'Unity exit {done.returncode}, see {log}')
        result = grea(*publish, '--version', version, '--source', bundles / version)
        print(version, 'new files', result['newFiles'], 'bytes', result['newBytes'], 'of', result['bytes'], flush=True)
    grea('build', 'content-rollout', '--store', store, '--platform', 'android', '--channel', 'stable', '--version', 'v1', '--percent', 100)
    print('v1 to v2:', grea('build', 'content-diff', '--store', store, '--platform', 'android', '--from', 'v1', '--to', 'v2')['download'])


class Handler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *arguments):
        pass


class Server:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(Handler, directory=str(self.store)))
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()


def start(device: Device, profile):
    """One start of the game as one player; returns what the game reported."""
    device.shell('am', 'force-stop', APP)
    device.run('logcat', '-c')
    device.run('reverse', f'tcp:{PORT}', f'tcp:{PORT}')
    device.shell('am', 'start', '-W', '-n', f'{APP}/com.unity3d.player.UnityPlayerGameActivity', '--es', 'profile', profile)
    for _ in range(60):
        time.sleep(0.5)
        log = device.run('logcat', '-d', '-s', 'Unity:V', binary=True).decode('utf-8', 'replace')
        found = re.search(r'CONTENT-FIXTURE (profile=.*)', log)
        if found and ('CONTENT-FIXTURE playable' in log or 'breaks the start' in log):
            row = dict(part.split('=', 1) for part in found[1].split())
            return dict(row, playable='CONTENT-FIXTURE playable' in log)
    sys.exit('The game did not report:\n' + log[-3000:])


def drill(args):
    store, channel = args.out / 'Store', args.out / 'Store/channels/android/stable.json'
    device = connect(args.adb or find_adb(args.unity), args.device)
    if APP in device.shell('pm', 'list', 'packages', APP):
        sys.exit(f'{APP} is already on this device.')
    players, rounds = [f'p{number:02}' for number in range(args.players)], []

    def turn(title, change=(), who=players, online=True):
        if change:
            grea('build', change[0], '--store', store, '--platform', 'android', '--channel', 'stable', *change[1:])
        state, began = json.loads(channel.read_text(encoding='utf-8')), time.monotonic()
        rows = [start(device, player) for player in who]
        rounds.append(dict(title=title, revision=state['revision'], seconds=round(time.monotonic() - began), players=rows))
        versions = {version: sum(row['version'] == version for row in rows) for version in sorted({row['version'] for row in rows})}
        print(f"{title}: {versions}, downloaded {sum(int(row['downloaded']) for row in rows)} bytes, {rounds[-1]['seconds']} s", flush=True)
        return state, rows

    def expect(condition, text):
        rounds[-1].setdefault('checks', []).append(dict(ok=bool(condition), text=text))
        print('  ', 'ok  ' if condition else 'FAIL', text, flush=True)

    device.run('install', str(args.out / 'App/player/game.apk'), timeout=600)
    try:
        with Server(store):
            _, rows = turn('v1 for everybody')
            expect(all(row['version'] == 'v1' and row['downloaded'] == '0' for row in rows), 'everybody uses the content inside the app, nothing is downloaded')
            install = {row['profile']: row['install'] for row in rows}
            before = set()
            for percent in (30, 70):
                state, rows = turn(f'v2 for {percent}%', ('content-rollout', '--version', 'v2', '--percent', percent))
                got = {row['profile'] for row in rows if row['version'] == 'v2'}
                expect(got == {player for player in players if content.pick(state, BUILD, install[player]) == 'v2'}, 'exactly the installs the tool predicts have v2')
                expect(before <= got, 'nobody who had v2 lost it')
                expect(all((int(row['downloaded']) > 0) == (row['profile'] in got - before) for row in rows), 'only new members download, and only once')
                before = got
            _, rows = turn('rollback', ('content-rollback', '--reason', 'rehearsal'))
            expect(all(row['version'] == 'v1' and row['playable'] and row['downloaded'] == '0' for row in rows), 'everybody is back on v1 at the next start without a download')
            one = players[:1]
            turn('v3 breaks the start', ('content-rollout', '--version', 'v3', '--percent', 100), who=one)
            expect(not rounds[-1]['players'][0]['playable'], 'v3 is loaded and does not become playable')
            tries = [turn(f'the same player, start {number}', who=one)[1][0] for number in (2, 3, 4)]
            expect(tries[-1]['version'] == 'v1' and tries[-1]['playable'] and tries[-1]['source'] == 'gave-up-v3', 'the game gives v3 up by itself and is playable again')
            _, rows = turn('rollback of v3', ('content-rollback', '--reason', 'v3 breaks the start'), who=players[:3])
            expect(all(row['version'] == 'v1' and row['playable'] for row in rows), 'v1 for everybody again')
        _, rows = turn('without the content server', who=players[:3], online=False)
        expect(all(row['playable'] and row['online'] == 'False' for row in rows), 'the game starts with what it has')
        time.sleep(6)  # The engine's splash screen covers the first seconds.
        (args.out / 'screen.png').write_bytes(device.screenshot())
    finally:
        device.quiet('pm', 'uninstall', APP)
        device.call('reverse', '--remove', f'tcp:{PORT}')
    status = grea('build', 'content-status', '--store', store, '--verify')
    ok = all(check['ok'] for row in rounds for check in row.get('checks', ()))
    (args.out / 'drill.json').write_text(json.dumps(dict(ok=ok, history=status['channels'][0]['history'], rounds=rounds), indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    print('drill', 'passed' if ok else 'FAILED', args.out / 'drill.json')
    sys.exit(0 if ok else 1)


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--out', required=True, type=Path, help='New folder outside the repository')
    parser.add_argument('--device', help='Emulator or device for the drill, as adb devices lists it')
    parser.add_argument('--adb')
    parser.add_argument('--players', type=int, default=8)
    parser.add_argument('--unity', default=find_editor())
    parser.add_argument('--only', nargs='+', choices=STEPS, default=STEPS)
    args = parser.parse_args()
    args.out = args.out.resolve()
    args.out.mkdir(parents=True, exist_ok=True)
    for step in STEPS:
        if step in args.only:
            print('==', step, flush=True)
            dict(app=app, content=make, drill=drill)[step](args)


if __name__ == '__main__':
    main()
