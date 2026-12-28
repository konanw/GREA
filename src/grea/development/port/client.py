"""Play a step scenario on a new client that still runs the original's scripts for the systems not written again yet.

The client opens a test port on this computer. One request is one line of text: ``js <expression>`` answers with the value as text,
``touch start|move|end <x> <y>`` is a finger in the units of the page, ``shot`` answers with a picture. The same questions as in the
browser are asked, so both clients are measured alike; an adapter adds the nodes of the new windows.
"""

import io
import json
import time
import urllib.error
import urllib.request
from collections import Counter
from urllib.parse import urlsplit

from PIL import Image

from grea.host.browser import Unresponsive
from grea.kernel.errors import fail
from grea.kernel.io import new_output, read
from .original import FIRST, PAGE, Page, perform, record, steps_of
from .plan import Plan

ANSWER = "__greaAnswer"


class Remote(Page):
    def __init__(self, address):
        self.address, self.direct = address, urllib.request.build_opener(urllib.request.ProxyHandler({}))

    def send(self, line, seconds=30):
        try:
            with self.direct.open(urllib.request.Request(self.address, line.encode("utf-8"), method="POST"), timeout=seconds) as answer:
                return answer.read()
        except (urllib.error.URLError, OSError) as error:
            raise Unresponsive(f"The client does not answer at {self.address}: {error}") from error

    def ask(self, code, wait=False):
        # Mistakes come back as data, and a promise is asked for again until it has settled.
        held = f"globalThis.{ANSWER}"
        self.send(f"js {held} = null; try {{ const v = eval({json.dumps('(' + code + ')')}); "
                  f"Promise.resolve(v).then(v => {{ {held} = JSON.stringify({{ v: v === undefined ? null : v }}); }}, e => {{ {held} = JSON.stringify({{ e: String(e) }}); }}); "
                  f"if (!(v && v.then)) {held} = JSON.stringify({{ v: v === undefined ? null : v }}); }} catch (e) {{ {held} = JSON.stringify({{ e: String(e) }}); }} 0")
        deadline = time.monotonic() + 20
        while True:
            text = self.send(f"js {held} || ''").decode("utf-8")
            if text:
                break
            if time.monotonic() > deadline:
                raise Unresponsive("The question was not answered")
            self.wait(0.05)
        answer = json.loads(text)
        if "e" in answer:
            raise RuntimeError(answer["e"])
        return answer["v"]

    def touch(self, kind, point=None):
        self.last = point or self.last
        self.send(f"touch {kind.removeprefix('touch').lower()} {self.last['x']} {self.last['y']}")

    def wait(self, seconds):
        time.sleep(seconds)

    def picture(self, path):
        with Image.open(io.BytesIO(self.send("shot"))) as image:
            image.save(path)


def play(address, scenario_path, output, *, start, build, adapters=(), plan_path=None, system=None, first_seconds=FIRST, plays="new"):
    place = urlsplit(address)
    if place.scheme != "http" or place.hostname not in ("127.0.0.1", "localhost"):
        fail("PORT_ADDRESS", address, "The test port has to be on this computer: http://127.0.0.1:PORT/")
    if (plan_path is None) != (system is None):
        fail("PORT_SYSTEM", str(system), "--plan and --system go together")
    if plays == "original" and plan_path:
        fail("PORT_SYSTEM", str(system), "A run of the original is no evidence for new code; leave out --plan and --system")
    plan = Plan(plan_path) if plan_path else None
    scenario, steps, digest = steps_of(scenario_path)
    scripts = [PAGE.read_text(encoding="utf-8"), *(read(path).decode("utf-8") for path in adapters)]
    out = new_output(output, [scenario_path, *adapters, *([plan_path] if plan_path else [])])
    page, deadline = Remote(address), time.monotonic() + first_seconds
    while True:
        try:
            page.send("js 1", 5)
            break
        except Unresponsive as error:
            if time.monotonic() > deadline:
                fail("PORT_CLIENT", address, str(error))
            time.sleep(0.2)
    for script in scripts:
        page.send("js " + script)
    height = page.ask("innerHeight")
    played = perform(page, scenario, steps, out, height, first_seconds=first_seconds)
    with Image.open(io.BytesIO(page.send("shot"))) as image:
        viewport = image.size
    problems = Counter()
    for line in page.send("problems").decode("utf-8", "replace").splitlines():
        count, mark, text = line.partition("x ")
        if mark and count.isdigit():
            problems[text[:500]] += int(count)
    return record(out, plays, scenario, scenario_path, digest, start, viewport, played, problems, build=build, system=system,
                  code=plan.digest(system) if plan else None)
