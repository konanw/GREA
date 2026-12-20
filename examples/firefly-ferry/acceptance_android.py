"""The "android" section of acceptance.py: an APK and an AAB of the game with the online packages, and a short visit on one device or emulator.

The release app has no test code inside. It is played with taps, and judged by the files it writes: the save, the content version and the notes about the
server. The device needs a screen of 750 x 1334 or of the same shape.
"""
import functools
import http.server
import json
from pathlib import Path
import re
import signal
import subprocess
import sys
import threading
import time

from create import HERE, ROOT, create

sys.path.insert(0, str(ROOT / 'src'))
from grea.development.release import content  # noqa: E402
from grea.development.release.android_smoke import connect  # noqa: E402
from grea.development.release.android_tools import find_adb  # noqa: E402
from grea.features.workflow.editors import find_editor  # noqa: E402

APP, PORT, BUILD = 'org.grea.samples.fireflyferry', 8124, 7     # The port of Editor/Updates/updates.json.
FILES = f'/sdcard/Android/data/{APP}/files'
# Where the buttons are on a screen of 750 x 1334, from the top left corner.
AGREE, SAIL, GO, SPEED, CARD, HOME, CLOUD, ENABLE = (375, 849), (375, 1082), (375, 1133), (698, 54), (135, 637), (223, 1035), (688, 807), (375, 907)


class Quiet(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *arguments):
        pass


class Visit:
    """One installed game and what can be learned about it from outside."""

    def __init__(self, device, pictures):
        self.device, self.pictures, self.ports = device, pictures, [PORT]
        width, height = map(int, re.findall(r'(\d+)x(\d+)', device.shell('wm', 'size'))[-1])
        self.scale = width / 750
        if abs(height / width - 1334 / 750) > .02:
            raise SystemExit(f'the screen of the device is {width} x {height}; one of 750 x 1334 is needed')

    def start(self):
        self.device.shell('am', 'force-stop', APP)
        self.device.run('logcat', '-c')
        self.connect()
        self.device.shell('am', 'start', '-W', '-n', f'{APP}/com.unity3d.player.UnityPlayerGameActivity')

    def connect(self):
        """The ports of this machine on the device. Another program that starts its own adb server takes them away, so this is called again and again."""
        for port in self.ports:
            self.device.run('reverse', f'tcp:{port}', f'tcp:{port}')

    def tap(self, place, wait=1.5):
        self.device.shell('input', 'tap', *(str(round(one * self.scale)) for one in place))
        time.sleep(wait)

    def picture(self, name):
        (self.pictures / f'{name}.png').write_bytes(self.device.screenshot())

    def file(self, name):
        """A file of the framework's FileSaveStore, without its first two lines."""
        done = self.device.call('exec-out', 'cat', f'{FILES}/save/{name}/save.v1')
        text = done.stdout.decode('utf-8', 'replace')
        return json.loads(text.split('\n', 2)[2]) if text.startswith('grea-save:1\n') else {}

    def wait(self, what, ready, seconds=60):
        for _ in range(seconds * 2):
            if (found := ready()) is not None and found is not False:
                return found
            self.connect()
            time.sleep(.5)
        self.picture('stuck')
        log = self.device.run('logcat', '-d', '-s', 'Unity:V', binary=True).decode('utf-8', 'replace')
        raise SystemExit(f'the game did not get there: {what}\n' + log[-3000:])


def builds(out, grea, rehearsal):
    project = out / 'Project'
    if not project.exists():    # A repeated run goes on with what is there.
        create(project, online=True)
        rehearsal(project)
        release = project / 'Release/release.json'
        release.write_text(release.read_text(encoding='utf-8').replace('FerryContentBuild.App', 'FerryContentBuild.Rehearsal'), encoding='utf-8')
    for package in ('apk', 'aab'):
        target = out / package
        if not (target / 'release-manifest.json').exists():
            grea('build', 'release-build', '--project', project, '--platform', 'android', '--package', package, '--app-version', '1.0.0', '--build-number', BUILD, '--output', target)
        size = grea('build', 'release-size', '--build', target, accept=(0, 1))
        built = json.loads((target / 'release-manifest.json').read_text(encoding='utf-8'))['sizes']['total']['bytes']
        print(f'{package}: {built / 1e6:.1f} MB, limits of the store: {size.get("verdict")}')
        if size.get('verdict') == 'exceeded':
            return None
    return out / 'apk'


def play(out, serial, grea, rehearsal, versions):
    out.mkdir(parents=True, exist_ok=True)
    apk = builds(out, grea, rehearsal)
    if not apk:
        return False
    smoke = grea('build', 'release-smoke', '--build', apk, '--device', serial, accept=(0, 1))
    print('start on the device:', smoke.get('status') or smoke.get('verdict'))

    store = next(path for number in range(1, 100) if not (path := out / f'Store-{number}').exists())    # Versions and channels start anew.
    for version in versions:
        grea('build', 'content-publish', '--store', store, '--build', apk, '--version', version, '--source', apk / f'workspace/Bundles/Android/Ferry/{version}')
    grea('build', 'content-rollout', '--store', store, '--platform', 'android', '--channel', 'stable', '--version', versions[0], '--percent', 100)
    pictures = out / 'pictures'
    pictures.mkdir(exist_ok=True)
    server = http.server.ThreadingHTTPServer(('127.0.0.1', PORT), functools.partial(Quiet, directory=str(store)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    device = connect(find_adb(find_editor()), serial)
    if APP in device.shell('pm', 'list', 'packages', APP):
        raise SystemExit(f'{APP} is on this device already; remove it first')
    checks = []

    def check(what, right):
        checks.append(bool(right))
        print('  ', 'ok  ' if right else 'FAIL', what, flush=True)

    try:
        device.run('install', str(apk / 'player/game.apk'), timeout=600)
        visit = Visit(device, pictures)
        first_battle(visit, check)
        updates(visit, check, store, grea, versions)
        online(visit, check, out, device)
    finally:
        device.quiet('pm', 'uninstall', APP)
        device.call('reverse', '--remove-all')
        server.shutdown()
        server.server_close()
    print('pictures:', pictures)
    return all(checks) and smoke.get('status') in ('ok', 'passed')


def first_battle(visit, check):
    """Agree, sail, let the first battle run while taking boons, and find the result in the save after a restart."""
    visit.start()
    visit.wait('the save of a new player', lambda: visit.file('player').get('coins') == 200 or None)
    time.sleep(2)
    visit.picture('privacy')
    visit.tap(AGREE)
    visit.wait('consent', lambda: visit.file('player')['settings']['privacy'] or None)
    visit.picture('home')
    visit.tap(SAIL)
    visit.tap(GO)
    visit.wait('the battle', lambda: visit.file('player')['battles'] == 1 or None)
    visit.tap(SPEED)
    for second in range(120):   # Taps where the first boon card comes up; on the river they only steer.
        visit.tap(CARD, .7)
        if second == 12:
            visit.picture('battle')
        if any(one['id'] == 'defeat' for one in visit.file('player')['counters']):
            break
    time.sleep(2)
    visit.picture('settle')
    visit.tap(HOME)
    before = visit.file('player')
    check('a battle was fought and paid', before['battles'] == 1 and before['coins'] > 200)
    visit.start()
    time.sleep(8)
    visit.picture('restart')
    after = visit.file('player')
    check('after a restart the account is the same', (after['battles'], after['coins'], after['stars']) == (before['battles'], before['coins'], before['stars']))


def updates(visit, check, store, grea, versions):
    """The content of the store reaches the installed app: a share, everybody, taken back, and a version that breaks the start."""
    own, better, broken = versions
    channel = store / 'channels/android/stable.json'
    active = lambda: visit.file('content').get('grea.content.active', own)
    confirmed = lambda: visit.file('content').get('grea.content.confirmed')

    def change(*words):
        grea('build', *words[:1], '--store', store, '--platform', 'android', '--channel', 'stable', *words[1:])

    def next_start(version, name):
        visit.start()
        visit.wait(f'content {version}', lambda: active() == version and confirmed() == version or None)
        time.sleep(2)
        visit.picture(name)

    change('content-rollout', '--version', better, '--percent', 30)
    visit.start()
    install = visit.wait('the number of this install', lambda: visit.file('content').get('grea.content.install'))
    expected = content.pick(json.loads(channel.read_text(encoding='utf-8')), BUILD, install)
    next_start(expected, 'content-share')
    check(f'with 30 percent this install gets {expected}, as the tool says', active() == expected)
    change('content-rollout', '--version', better, '--percent', 100)
    next_start(better, 'content-new')
    check('with 100 percent the new content is loaded and works', active() == better)
    change('content-rollback', '--reason', 'rehearsal')
    next_start(own, 'content-back')
    check('after the rollback the old content is back', active() == own)
    change('content-rollout', '--version', broken, '--percent', 100)
    for _ in range(3):
        visit.start()
        time.sleep(8)
    visit.picture('content-broken')
    check('broken content does not become playable', active() == broken and confirmed() != broken)
    next_start(own, 'content-given-up')
    check('the fourth start gives it up', visit.file('content').get('grea.content.rejected') == broken)
    change('content-rollback', '--reason', 'it breaks the start')


def online(visit, check, out, device):
    """Login, upload and a second start against the real server, with the code that IL2CPP made."""
    done = subprocess.Popen([sys.executable, str(HERE / 'serve.py'), '--data', str(out / 'server')], stdout=subprocess.PIPE, text=True, encoding='utf-8')
    try:
        ready = json.loads(next(line for line in done.stdout if line.startswith('GREA_SERVER_READY ')).split(' ', 1)[1])
        for address in (ready['url'], ready['channel']):
            visit.ports.append(int(address.rsplit(':', 1)[1]))
        note = out / 'LocalServer.json'
        note.write_text(json.dumps(ready), encoding='utf-8')
        device.run('push', str(note), f'{FILES}/LocalServer.json')
        visit.start()
        time.sleep(8)
        visit.tap(CLOUD)
        visit.tap(ENABLE)
        notes = visit.wait('the first upload', lambda: (found := visit.file('cloud')).get('cloud.number') and found)
        time.sleep(1)
        visit.picture('cloud')
        check('login and upload work', int(notes['cloud.number']) >= 1 and len(notes['cloud.player']) == 32)
        visit.start()
        visit.wait('a sync after the restart', lambda: visit.file('cloud').get('cloud.time') != notes['cloud.time'] or None)
        check('after a restart the game syncs by itself', visit.file('cloud')['cloud.player'] == notes['cloud.player'])
    finally:
        done.send_signal(signal.SIGTERM)
        done.wait(timeout=20)
