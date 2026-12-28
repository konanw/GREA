#!/usr/bin/env python3
"""Play the sample game in real Players and check the results. macOS and the supported Unity.

Sections (--only runs some of them):
  single    from an empty account to the last level, again after a restart, one endless crossing, the game in English; a start after saving was cut off
  purchase  a save of the first release goes on; payments that are cancelled, cut off, unanswered or made twice; advertisements; a second chance
  content   content that is replaced without a new app: an update, a share of the players, a download that breaks off, no network, broken content
  online    the server of this sample: cloud save, two devices that disagree, orders, a payment made twice, the ranking, no network, a restart of both
  web       the web build in a headless browser: it starts, the first battle is won, and the save is still there after the page is loaded again
  android   an APK and an AAB, and a short visit on the device named with --device: a battle, content updates, the server. Not run without a device

single and purchase share one Player. content and online share another one, with the online packages (create.py --online); for it Unity needs the network
once, and online needs Go 1.26 or newer. web needs Unity's WebGL module and Chrome, Edge or Chromium.
The Player runs in the background with a virtual pointer; nothing takes the mouse or the focus. Everything stays in the output folder.
"""
import argparse
import contextlib
import hashlib
import http.server
import json
from pathlib import Path
import random
import shutil
import sqlite3
import subprocess
import sys
import threading

from create import HERE, ROOT, create

SECTIONS = ('single', 'purchase', 'content', 'online', 'web', 'android')
ONLINE = ('content', 'online')
SAVE = 'Library/Application Support/org.grea.samples.fireflyferry/save/player/save.v1'


def grea(*words, accept=(0,)):
    done = subprocess.run([sys.executable, '-m', 'grea.cli', *map(str, words)], cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, encoding='utf-8')
    receipt = json.loads(done.stdout)
    if done.returncode not in accept:
        raise SystemExit(json.dumps(receipt.get('error') or receipt, ensure_ascii=False, indent=1)[:3000])
    return receipt['result']


def old_save(project, folder, place=SAVE, cut=None):
    """A Player's home with a save of the first release, as com.grea.framework's FileSaveStore writes it.

    cut: the game ended while it was saving. 'again' leaves half of the next save beside this one, 'first' half of the very first save alone."""
    text = (project / 'Tools/QA/saves/phase-1.json').read_text(encoding='utf-8').strip()
    path = folder / place
    path.parent.mkdir(parents=True)
    saved = f'grea-save:1\n{hashlib.sha256(text.encode()).hexdigest()}\n{text}'
    if cut != 'first':
        path.write_text(saved, encoding='utf-8', newline='\n')
    if cut:
        path.with_name(path.name + '.pending').write_text(saved[:len(saved) // 2], encoding='utf-8', newline='\n')
    return str(folder)


# -- content updates ---------------------------------------------------------------------------------------------

UPDATE, BROKEN = '1.1.0', '1.2.0'   # Built from the same code as the app's own content, 1.0.0.


def rehearsal(project):
    """The files that differ in two later versions: one with another picture, text and number, and one that cannot be read."""
    from PIL import Image
    content, folder = project / 'Assets/Game/Content', project / 'Assets/Game/Editor/Updates/Rehearsal~'

    def put(version, name, text):
        path = folder / version / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding='utf-8', newline='\n')

    def changed(name, before, after):
        text = (content / name).read_text(encoding='utf-8')
        assert text.count(before) == 1, (name, before)
        return text.replace(before, after)

    put(UPDATE, 'Labels/zh.json', changed('Labels/zh.json', '"home.sail": "出航"', '"home.sail": "启航"'))
    put(UPDATE, 'Config/growth.json', changed('Config/growth.json', '"start": {"coins": 200', '"start": {"coins": 300'))
    (folder / UPDATE / 'Images/Backgrounds').mkdir(parents=True)
    red, green, blue = Image.open(content / 'Images/Backgrounds/home.jpg').split()
    Image.merge('RGB', (blue, green, red)).save(folder / UPDATE / 'Images/Backgrounds/home.jpg', quality=88)    # Dawn instead of night.
    put(BROKEN, 'Config/crew.json', '[{\n')


class Contents(http.server.BaseHTTPRequestHandler):
    """A content server; the first part of the path chooses what it offers: /update/..., /share/..., /cut/..., /broken/..."""
    files = None

    def do_GET(self):
        mode, kind, name = self.path.strip('/').split('/', 2)
        if kind == 'channels':
            entry = lambda version, **more: dict(version=version, minBuild=1, maxBuild=None, **more)
            offer = dict(update=entry(UPDATE), cut=entry(UPDATE), broken=entry(BROKEN)).get(mode, entry('1.0.0'))
            body = json.dumps(dict(contract='grea-content-channel/1', platform='osx', channel='stable', revision=1, updatedUtc='', current=offer,
                                   candidate=entry(UPDATE, share=1) if mode == 'share' else None, previous=[], withdrawn=[])).encode()
        else:
            path = self.files / Path(name).name
            body = path.read_bytes() if path.is_file() else None
            if body and mode == 'cut' and path.suffix == '.bundle':
                self.send_response(200)     # Half of every bundle, then the connection is gone.
                self.send_header('Content-Length', str(len(body)))
                self.end_headers()
                self.wfile.write(body[:len(body) // 2])
                self.close_connection = True
                return
        self.send_response(200 if body else 404)
        self.send_header('Content-Length', str(len(body or b'')))
        self.end_headers()
        self.wfile.write(body or b'')

    def log_message(self, *arguments):
        pass


@contextlib.contextmanager
def content_server(files):
    server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), type('Server', (Contents,), dict(files=files)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        yield f'http://127.0.0.1:{server.server_address[1]}'
    finally:
        server.shutdown()
        server.server_close()


def content_cases(scene, server):
    offer = lambda mode: dict(FERRY_CONTENT_SERVER=f'{server}/{mode}')
    nobody = dict(FERRY_CONTENT_SERVER='http://127.0.0.1:9')     # Nothing listens there.
    case = lambda name, step, env, seed='fresh', coins=None: dict(id=name, profile='local', scenario=scene(step), seed=seed, env=env, ledger=[dict(path='coins', equals=coins)] if coins else [])
    old, new = 200, 300     # The coins of a new player, by the version of the content the account began with.
    broken = [case(f'content-broken-{number}', 'content-fails', offer('broken'), f'case:content-broken-{number - 1}' if number > 1 else 'case:content-update', new) for number in (1, 2, 3)]
    return [
        case('content-first-start-offline', 'content-own', nobody, coins=old),
        case('content-update', 'content-new', offer('update'), coins=new),
        case('content-then-offline', 'content-new', nobody, 'case:content-update', new),
        case('content-share', 'content-own', offer('share'), coins=old),
        case('content-cut', 'content-later', offer('cut'), coins=old),
        case('content-after-cut', 'content-new', offer('update'), 'case:content-cut', old),
        *broken,
        case('content-gives-up', 'content-back', offer('broken'), 'case:content-broken-3', new)]


def suite(project, out, sections, speed, server=None):
    """Manifest for grea qa progression-suite: the game has no server, so its save file is what is checked."""
    scene = lambda name: str(project / f'Tools/QA/scenarios/{name}.json')
    fast = dict(FERRY_SPEED=str(speed))
    cases = dict(
        single=lambda: [
            dict(id='first-steps', profile='local', scenario=scene('first-steps'), seed='fresh', ledger=[
                dict(path='lamp', equals=1), dict(path='signinDays', equals=1), dict(path='settings.privacy', equals=True)]),
            dict(id='campaign', profile='local', scenario=scene('campaign'), seed='fresh', env=fast, timeoutSeconds=1200, ledger=[
                dict(path='version', equals=2)], cold=dict(scenario=scene('after-campaign'), ledgerUnchanged=True)),
            dict(id='endless', profile='local', scenario=scene('endless'), seed='case:campaign', env=fast, ledger=[dict(path='battles', delta=1)]),
            dict(id='english', profile='local', scenario=scene('english'), seed='case:campaign', ledger=[
                dict(path='settings.language', equals='en'), dict(path='battles', delta=1), dict(path='crew[id=whisperer].star', equals=2)]),
            # The game ended while it was saving: it starts, and can save again.
            dict(id='saving-cut', profile='local', scenario=scene('saving-cut'), seed=old_save(project, out / 'saving-cut', cut='again'), ledger=[
                dict(path='version', delta=1), dict(path='coins', equals=1974)], cold=dict(scenario=scene('saving-cut-restart'), ledgerUnchanged=True)),
            dict(id='first-saving-cut', profile='local', scenario=scene('first-saving-cut'), seed=old_save(project, out / 'first-saving-cut', cut='first'), ledger=[
                dict(path='coins', equals=200), dict(path='settings.privacy', equals=True)])],
        purchase=lambda: [
            dict(id='purchases', profile='local', scenario=scene('purchases'), seed=old, ledger=[
                dict(path='version', delta=1), dict(path='pearls', delta=200), dict(path='coins', delta=1200), dict(path='battles', delta=0)],
                cold=dict(scenario=scene('purchases-restart'))),
            dict(id='ads', profile='local', scenario=scene('ads'), seed=old, ledger=[dict(path='coins', delta=2208), dict(path='parts', delta=16)]),
            dict(id='revive', profile='local', scenario=scene('revive'), seed=old, env=dict(fast, FERRY_PILOT='astray'), ledger=[
                dict(path='battles', delta=1), dict(path='daily.ads[id=revive].count', equals=1), dict(path='daily.ads[id=settle].count', equals=1)])],
        content=lambda: content_cases(scene, server))
    old = old_save(project, out / 'old-save')
    return dict(schemaVersion=1, contract='grea-qa-progression-suite/1', profiles=dict(local=str(project / 'Tools/QA')), runner=dict(
        app='/Player.app', workers=dict(max=4), save=dict(file=SAVE, format='grea-save'), player=dict(scenarioEnv='GREA_STEPS_SCENARIO', timeoutSeconds=300),
        env=dict(GREA_STEPS_CAPTURE_DIR='{run}/captures', GREA_STEPS_RESULT='{run}/steps.json'), textAudit=dict(mode='fail')),
        cases=[case for section in sections for case in cases[section]()])


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--collect', type=Path, help=argparse.SUPPRESS)
    parser.add_argument('--output', type=Path, help='A new folder outside the repository, or below its ignored outputs folder')
    parser.add_argument('--device', help='Android device or emulator for the section android, as adb devices lists it')
    parser.add_argument('--only', nargs='+', choices=SECTIONS, help='Default: all; android only with --device')
    parser.add_argument('--speed', type=float, default=10, help='How much faster than real time battles run')
    parser.add_argument('--replays', type=int, default=6, help='Recorded battles to compute again without Unity')
    args = parser.parse_args()
    if args.collect:
        return collect(args.collect)
    if not args.output:
        parser.error('--output is needed')
    out = args.output.resolve()
    if args.only and 'android' in args.only and not args.device:
        parser.error('the section android needs --device')
    chosen = [name for name in SECTIONS if (name in args.only if args.only else name != 'android' or args.device)]
    results = []
    if alone := [name for name in chosen if name not in (*ONLINE, 'web', 'android')]:
        results.append(play_alone(out, alone, args))
    if online := [name for name in chosen if name in ONLINE]:
        results.append(play_online(out, online, args))
    if 'web' in chosen:
        import acceptance_web
        results.append(acceptance_web.play(out / 'web', grea))
    if 'android' in chosen:
        import acceptance_android
        results.append(acceptance_android.play(out / 'android', args.device, grea, rehearsal, ('1.0.0', UPDATE, BROKEN)))
    elif not args.only:
        print('android: not run, there is no --device')
    ok = all(results)
    print('acceptance', ', '.join(chosen), 'passed' if ok else 'FAILED')
    sys.exit(0 if ok else 1)


def run(project, out, cases, *options):
    """Build a Player and run the cases; the report of grea workflow to-player."""
    (out / 'suite.json').write_text(json.dumps(cases, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    report = grea('workflow', 'to-player', '--project', project, '--output', out / 'Player', '--define', 'FERRY_QA', *options, '--suite', out / 'suite.json', accept=(0, 1, 3))
    print('build and suite:', report['status'], json.dumps(report['product'].get('facts', {}), ensure_ascii=False))
    print('pictures:', *sorted({str(path.parent) for path in (out / 'Player').rglob('captures/*.png')}), sep='\n  ')
    return report['status'] == 'ok'


def play_alone(out, sections, args):
    project = create(out / 'Project', tests=True)
    ok = run(project, out, suite(project, out, sections, args.speed))
    records = sorted((out / 'Player').rglob('battles/battle-*.json'))
    chosen = random.Random(1).sample(records, min(args.replays, len(records)))
    same = [grea('qa', 'battle-replay', '--project', project, '--spec', 'Tools/Battle/battle.json', '--record', path, accept=(0, 1))['same'] for path in chosen]
    print(f'battles recorded: {len(records)}; the same when computed again: {sum(same)} of {len(same)}')
    return ok and bool(records) and all(same)


def play_online(out, sections, args):
    out = out / 'online'
    project = create(out / 'Project', tests=True, online=True)
    rehearsal(project)
    files = out / 'files'
    files.mkdir()
    if sections == ['online']:
        return play_server(out, project, build(project, out))
    with content_server(files) as server:
        cases = suite(project, out, [name for name in sections if name != 'online'], args.speed, server)
        # The bundles of the later versions come out of the same build as the app; the server has them once it is done.
        cases['runner']['beforePlayer'] = dict(command=[sys.executable, str(HERE / 'acceptance.py'), '--collect', str(out)])
        ok = run(project, out, cases, '--prepare-method', 'Ferry.EditorTools.FerryContentBuild.Rehearsal')
    return ok & play_server(out, project, next((out / 'Player/steps').glob('04-package/*/output/player/*.app'))) if 'online' in sections else ok


def build(project, out):
    report = grea('workflow', 'to-player', '--project', project, '--output', out / 'Player', '--define', 'FERRY_QA', accept=(0, 1, 3))
    print('build:', report['status'])
    return report['product']['path']


# -- the server --------------------------------------------------------------------------------------------------


def play_server(out, project, player):
    """One player on two devices against the real server, which runs beside the Player and keeps its data between the two starts."""
    import serve
    program = serve.build()
    old, scenes = old_save(project, out / 'server-seed', 'client/save/player/save.v1'), project / 'Tools/QA/scenarios'
    manifest = dict(schemaVersion=1, contract='grea-qa-progression-suite/1', profiles=dict(local=str(project / 'Tools/QA')), runner=dict(
        app=str(player), player=dict(scenarioEnv='GREA_STEPS_SCENARIO', timeoutSeconds=300), gateway='gateway.jsonl',
        server=dict(command=[sys.executable, str(HERE / 'serve.py'), '--data', '{data}', '--program', str(program)], readyEnv='GREA_SERVER_READY_JSON', readyPrefix=serve.READY),
        snapshot=dict(sqlite='server-data/db/game.sqlite3', query='SELECT state FROM grea_aggregates', jsonColumnKey='summary'),
        env=dict(GREA_STEPS_CAPTURE_DIR='{run}/captures', GREA_STEPS_RESULT='{run}/steps.json', GREA_VIEWPORT='750x1334', FERRY_HOME='{data}/client'), textAudit=dict(mode='fail')),
        cases=[dict(id='cloud', profile='local', scenario=str(scenes / 'cloud.json'), seed=old, cold=dict(scenario=str(scenes / 'cloud-restart.json')))])
    (out / 'server-suite.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    result = grea('qa', 'progression-suite', '--manifest', out / 'server-suite.json', '--output', out / 'server', accept=(0, 1, 2, 3))
    data = result.get('data', result)
    print('server suite:', data.get('status'), data.get('counts'))
    print('pictures:', *sorted({str(path.parent) for path in (out / 'server').rglob('captures/*.png')}), sep='\n  ')
    found = sorted((out / 'server').rglob('billing.sqlite3'), key=lambda path: path.stat().st_mtime)
    if not found:
        return False
    database = sqlite3.connect(f'file:{found[-1]}?mode=ro', uri=True)
    orders = database.execute('SELECT sku, status FROM grea_orders ORDER BY created_ms').fetchall()
    refunds = database.execute('SELECT reason, status FROM grea_payment_refunds').fetchall()
    print('orders on the server:', orders, 'to be refunded:', refunds)
    wanted = [('pack.starter', 'granted'), ('pearls.60', 'pending'), ('pearls.60', 'granted')]
    return data.get('status') == 'passed' and orders == wanted and [status for _, status in refunds] == ['due']


def collect(out):
    """Put the bundles that the build made where the content server finds them. Every Player start calls this; the names are hashes, so repeating is harmless."""
    for version in (UPDATE, BROKEN):
        for folder in (out / 'Player/steps').glob(f'*/*/output/UnityProject/Bundles/*/Ferry/{version}'):
            for path in folder.iterdir():
                if path.is_file() and not (out / 'files' / path.name).exists():
                    part = out / 'files' / f'{path.name}.{threading.get_native_id()}.part'
                    shutil.copyfile(path, part)
                    part.replace(out / 'files' / path.name)


if __name__ == '__main__':
    main()
