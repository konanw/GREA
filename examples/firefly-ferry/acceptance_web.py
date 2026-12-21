"""The "web" section of acceptance.py: the release web build of the single game in a headless browser, from the first start to the first battle, and the
save after the page is loaded again.

The build has no test code inside. It is played with clicks, and judged by its picture, the browser's console and the save in the browser's database.
"""
import json
from pathlib import Path
import sys
import tempfile
import time

from create import ROOT, create

sys.path.insert(0, str(ROOT / 'src'))
from grea.development.release import smoke  # noqa: E402
from grea.host.browser import Browser, find_browser  # noqa: E402

SIZE = (750, 1334)
# Where the buttons are, from the top left corner; the same places as on Android.
AGREE, SAIL, GO, SPEED, CARD, HOME = (375, 849), (375, 1082), (375, 1133), (698, 54), (135, 637), (223, 1035)
# Unity keeps persistentDataPath in this database: one row for each file, named by its path.
READ = """(async () => {
  const wait = request => new Promise((done, failed) => { request.onsuccess = () => done(request.result); request.onerror = () => failed(request.error); });
  if (!(await indexedDB.databases()).some(one => one.name === '/idbfs')) return '';
  const base = await wait(indexedDB.open('/idbfs'));
  try {
    const files = base.transaction('FILE_DATA').objectStore('FILE_DATA');
    const name = (await wait(files.getAllKeys())).find(one => one.endsWith('/save/player/save.v1'));
    return name ? new TextDecoder().decode((await wait(files.get(name))).contents) : '';
  } finally { base.close(); }
})()"""


class Visit:
    def __init__(self, browser, watch, address, pictures):
        self.browser, self.watch, self.address, self.pictures, self.blank = browser, watch, address, pictures, []

    def start(self):
        self.browser.call('Page.navigate', url=self.address)
        self.browser.wait(1)    # The page before this one no longer answers.
        self.until('the game is loaded', lambda: self.browser.evaluate("window.grea?grea.state:'loading'", timeout=60) != 'loading', 180)
        if message := self.browser.evaluate("grea.message||''"):
            raise SystemExit('the game did not load: ' + message)

    def click(self, place, wait=1.5):
        for kind, pressed in (('mouseMoved', 0), ('mousePressed', 1), ('mouseReleased', 0)):
            self.browser.call('Input.dispatchMouseEvent', type=kind, x=place[0], y=place[1], button='left' if kind != 'mouseMoved' else 'none', buttons=pressed, clickCount=int(kind != 'mouseMoved'))
            self.browser.wait(.08)  # Unity reads the pointer once a frame.
        self.browser.wait(wait)

    def picture(self, name):
        shot = smoke.capture(self.browser, self.pictures / f'{name}.png')
        if shot['dominantShare'] >= smoke.BLANK:
            self.blank.append(name)

    def save(self):
        """What the browser's database holds, not what the game has in memory. The framework's FileSaveStore writes two lines before the text."""
        text = self.browser.call('Runtime.evaluate', expression=READ, awaitPromise=True, returnByValue=True)['result'].get('value') or ''
        return json.loads(text.split('\n', 2)[2]) if text.startswith('grea-save:1\n') else {}

    def until(self, what, ready, seconds=60):
        end = time.monotonic() + seconds
        while not ready():
            if time.monotonic() > end:
                self.picture('stuck')
                raise SystemExit(f'the game did not get there: {what}\n' + '\n'.join(one['text'][:1000] for one in self.watch.issues()))
            self.browser.wait(.5)


def play(out, grea):
    out.mkdir(parents=True, exist_ok=True)
    build = out / 'build'
    if not (build / 'release-manifest.json').exists():      # A repeated run goes on with what is there.
        grea('build', 'release-build', '--project', create(out / 'Project'), '--platform', 'web', '--output', build)
    size = grea('build', 'release-size', '--build', build, accept=(0, 1))
    print('web build, limits of the platform:', size['verdict'])
    started = grea('build', 'release-smoke', '--build', build, accept=(0, 1))
    print('start in the browser:', started['status'], *started['reasons'], sep='\n  ')
    checks, pictures = [started['status'] == 'passed', size['verdict'] == 'within'], out / 'pictures'
    pictures.mkdir(exist_ok=True)

    def check(what, right):
        checks.append(bool(right))
        print('  ', 'ok  ' if right else 'FAIL', what, flush=True)

    player = build / 'player'
    with smoke.served(player, smoke.page(player)) as address, tempfile.TemporaryDirectory(prefix='ferry-web-', ignore_cleanup_errors=True) as profile, \
            (out / 'console.log').open('w', encoding='utf-8', newline='\n') as log:
        watch = smoke.Watch(log)
        with Browser(find_browser(), profile, SIZE, watch) as browser:
            watch.browser = browser
            for domain in ('Runtime', 'Page', 'Network'):
                browser.call(domain + '.enable')
            browser.call('Emulation.setDeviceMetricsOverride', width=SIZE[0], height=SIZE[1], deviceScaleFactor=1, mobile=False)
            visit = Visit(browser, watch, address + smoke.PAGE, pictures)
            first_battle(visit, check)
        for one in watch.issues():
            print('  ', one['kind'], one['count'], one['text'][:500])
        check('the browser reported no problem', not watch.issues())
        check('every picture shows something', not visit.blank)
    print('pictures:', pictures)
    return all(checks)


def first_battle(visit, check):
    """Agree, sail, win the first level while taking boons, and find the result again after the page is loaded a second time."""
    visit.start()
    visit.until('the save of a new player', lambda: visit.save().get('coins') == 200)
    visit.browser.wait(2)
    visit.picture('privacy')
    visit.click(AGREE)
    visit.until('consent', lambda: visit.save()['settings']['privacy'])
    visit.picture('home')
    visit.click(SAIL)
    visit.click(GO)
    visit.until('the battle', lambda: visit.save()['battles'] == 1)
    visit.click(SPEED)
    for number in range(170):   # Clicks where the first boon card comes up; on the river they only steer.
        visit.click(CARD, .7)
        if number == 12:
            visit.picture('battle')
        if any(one['id'] == 'defeat' for one in visit.save()['counters']):
            break
    visit.browser.wait(2)
    visit.picture('settle')
    visit.click(HOME)
    visit.picture('home-after')
    before = visit.save()
    check('the first level was won and paid', before['battles'] == 1 and before['coins'] > 200 and before['stars'][:1] > [0])
    visit.start()
    visit.browser.wait(5)
    visit.picture('again')
    after = visit.save()
    check('after the page is loaded again the account is the same', all(after[name] == before[name] for name in ('battles', 'coins', 'stars', 'crew')))
