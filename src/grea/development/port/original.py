"""Play a step scenario on the original in an own browser in the background, and write down what it did.

Only addresses on this computer are reached: the browser resolves no other name. The original keeps its own engine, so
its nodes, texts and touches are the real ones; steps use the same names as in the new client, whose Prefabs come from them.
"""

import base64
import json
import tempfile
import time
from collections import Counter
from contextlib import suppress
from pathlib import Path
from urllib.parse import urlsplit

from grea.contracts.port import RUN
from grea.host.browser import Browser, Unresponsive, find_browser
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, sha, write_json

PAGE = Path(__file__).with_name("page.js")
LOCAL = ("--no-proxy-server", "--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1 , EXCLUDE localhost")
# Step keys of GreaStepRunner this side understands. Others are refused, so that no promise is skipped silently.
KEYS = {"root", "label", "note", "observe", "click", "clickText", "within", "itemText", "occurrence", "scroll", "waitClosed", "wait",
        "timeout", "assertSeconds", "captureViewport", "stripRichText", "text", "absentText", "visible", "hidden", "active",
        "sampleClickArea", "request"}
FIRST, NEXT, WAIT, ASSERT = 80, 12, 0.6, 5  # the times of GreaStepRunner


def steps_of(path):
    raw = read(path)
    scenario = load(raw)
    steps = scenario.get("steps") if isinstance(scenario, dict) else None
    if not steps or not all(isinstance(step, dict) for step in steps):
        fail("PORT_SCENARIO", str(path), "The original plays scenarios with steps, not cases or autoplay")
    for index, step in enumerate(steps):
        unknown = sorted(set(step) - KEYS)
        if unknown:
            fail("PORT_SCENARIO", f"{path} step {index}", "The original cannot do: " + ", ".join(unknown))
        if "request" not in step and not step.get("root"):
            fail("PORT_SCENARIO", f"{path} step {index}", "root is missing")
    return scenario, steps, sha(raw)


def kind(step):
    return "request" if "request" in step else "click" if step.get("click") else "look"


class Page:
    def __init__(self, browser):
        self.browser = browser

    def ask(self, code, wait=False):
        """Value of an expression of the page, or a raised reason."""
        answer = self.browser.call("Runtime.evaluate", expression=code, returnByValue=True, awaitPromise=wait)
        if "exceptionDetails" in answer:
            detail = answer["exceptionDetails"]
            raise RuntimeError((detail.get("exception", {}).get("description") or detail["text"]).split("\n")[0])
        return answer["result"].get("value")

    def until(self, question, seconds, missing):
        """Ask until the answer is good; (answer, None) or (last answer, reason)."""
        deadline = time.monotonic() + seconds
        while True:
            try:
                value = question()
                reason = missing(value)
            except (RuntimeError, Unresponsive) as error:
                value, reason = None, str(error)
            if reason is None or time.monotonic() > deadline:
                return value, reason
            self.wait(0.05)

    def touch(self, kind, point=None):
        self.browser.call("Input.dispatchTouchEvent", type=kind, touchPoints=[point] if point else [])

    def tap(self, x, y):
        self.touch("touchStart", dict(x=x, y=y))
        self.wait(0.05)
        self.touch("touchEnd")

    def drag(self, x, y, dy, steps=8):
        self.touch("touchStart", dict(x=x, y=y))
        for step in range(1, steps + 1):
            self.wait(0.02)
            self.touch("touchMove", dict(x=x, y=y + dy * step / steps))
        self.wait(0.15)  # let go at rest, or the list flies on
        self.touch("touchEnd")

    def wait(self, seconds):
        self.browser.wait(seconds)

    def picture(self, path):
        path.write_bytes(base64.b64decode(self.browser.call("Page.captureScreenshot", format="png")["data"]))


def _aim(page, step, seconds, height):
    """Touch the target once it is there and stands still; returns a reason when that never happens."""
    question = "greaOriginal.target(" + json.dumps({key: value for key, value in step.items() if key != "request"}, ensure_ascii=False) + ")"
    deadline, last, drags = time.monotonic() + seconds, None, 0
    while True:
        at, reason = page.until(lambda: page.ask(question), min(1, seconds) if step.get("scroll") else max(0, deadline - time.monotonic()),
                                lambda value: None if value and value.get("found") else (value or {}).get("missing", "no answer"))
        if reason and at and at.get("scroll") and drags < 24:
            deadline = time.monotonic() + seconds
            drags += 1
            way = 0.6 * at["scroll"]["height"]
            page.drag(at["scroll"]["x"], at["scroll"]["y"] + way / 2, -way)
            page.wait(0.3)
            continue
        if reason:
            return reason
        if not step.get("click"):
            return None
        area = at.get("scroll") if step.get("scroll") else None
        top, bottom = (max(0, area["y"] - area["height"] / 2), min(height, area["y"] + area["height"] / 2)) if area else (0, height)
        if not top <= at["y"] <= bottom:
            if not area or drags >= 24 or time.monotonic() > deadline:
                return f"target {step['click']} is outside the screen or its list"
            drags += 1
            way = max(-0.6 * (bottom - top), min(0.6 * (bottom - top), (top + bottom) / 2 - at["y"]))
            page.drag(area["x"], (top + bottom) / 2 - way / 2, way)
            page.wait(0.3)
            last = None
            continue
        if last and abs(last[0] - at["x"]) < 1 and abs(last[1] - at["y"]) < 1:
            page.tap(at["x"], at["y"])
            return None
        if time.monotonic() > deadline:
            return f"target {step['click']} never stood still"
        last = at["x"], at["y"]
        page.wait(0.06)


def perform(page, scenario, steps, out, height, *, first_seconds):
    """Play the steps on a page that is loading. (rows, status, messages, state)"""
    rows, status = [], "passed"
    _, reason = page.until(lambda: page.ask("greaOriginal.engine() && !!greaOriginal.ready()"), scenario.get("startupWait") or first_seconds,
                           lambda value: None if value else "the original did not start")
    for index, step in enumerate(steps):
        row = dict(index=index, label=step.get("label", ""), kind=kind(step), texts=[])
        rows.append(row)
        if not reason:
            with suppress(RuntimeError):
                page.ask(f"greaOriginal.step = {index}")
            if row["kind"] == "request":
                try:
                    page.ask("greaOriginal.request ? Promise.resolve(greaOriginal.request(" + json.dumps(step["request"], ensure_ascii=False) +
                             ")).then(() => true) : Promise.reject(new Error('the adapter answers no request steps'))", wait=True)
                except (RuntimeError, Unresponsive) as error:
                    reason = str(error)
            else:
                reason = _aim(page, step, step.get("timeout") or (first_seconds if index == 0 else NEXT), height)
        if not reason:
            page.wait(step.get("wait", WAIT))
            if step.get("root"):
                question = "greaOriginal.failure(" + json.dumps(step, ensure_ascii=False) + ")"
                seconds = step.get("assertSeconds", scenario.get("assertSeconds", ASSERT))
                _, reason = page.until(lambda: page.ask(question), seconds, lambda value: value)
                with suppress(RuntimeError):
                    row.update(page.ask(f"greaOriginal.texts({json.dumps(step.get('observe') or step['root'], ensure_ascii=False)})") or {})
        if reason or step.get("captureViewport"):
            row["picture"] = f"step-{index:02d}.png"
            page.picture(out / row["picture"])
        if reason:
            row["failure"], status = reason, "failed"
            break
    # What was sent before the first step belongs to the start of the game, not to the scenario.
    messages, state = page.ask("greaOriginal.messages.filter(one => one.step >= 0)") or [], None
    with suppress(RuntimeError):
        state = page.ask("greaOriginal.state ? Promise.resolve(greaOriginal.state()) : null", wait=True)
    return rows, status, messages, state


def record(out, client, scenario, scenario_path, digest, start, viewport, played, problems, *, build, system=None, code=None):
    """Write run.json and return its summary."""
    rows, status, messages, state = played
    result = dict(contract=RUN, client=client, build=build, system=system, codeSha256=code,
                  scenario=str(scenario.get("id") or Path(scenario_path).stem), scenarioSha256=digest, start=start,
                  viewport=list(viewport), status=status, steps=rows, messages=messages, state=state,
                  problems=[f"{count}x {text}" for text, count in problems.most_common(200)])
    write_json(out / "run.json", result)
    return dict(contract=RUN, status=status, report=str(out / "run.json"), scenario=result["scenario"], steps=len(steps_of(scenario_path)[1]),
                done=sum("failure" not in row for row in rows), messages=len(messages), problems=len(problems),
                **({"failure": rows[-1]["failure"], "step": rows[-1]["index"]} if status == "failed" else {}))


def play(url, scenario_path, output, *, start, adapters=(), viewport=(750, 1334), scale=2, build=None, first_seconds=FIRST):
    place = urlsplit(url)
    if place.scheme != "http" or place.hostname not in ("127.0.0.1", "localhost"):
        fail("PORT_ADDRESS", url, "The original has to be served on this computer: http://127.0.0.1:PORT/")
    executable = find_browser()
    if not executable:
        fail("PORT_BROWSER", "browser", "Chrome, Edge or Chromium is needed and was not found")
    scenario, steps, digest = steps_of(scenario_path)
    scripts = [PAGE.read_text(encoding="utf-8"), *(read(path).decode("utf-8") for path in adapters)]
    out = new_output(output, [scenario_path, *adapters])
    width, height = round(viewport[0] / scale), round(viewport[1] / scale)
    problems = Counter()  # the same line can come every frame

    def listen(method, params):
        if method == "Runtime.exceptionThrown":
            detail = params["exceptionDetails"]
            problems[(detail.get("exception", {}).get("description") or detail["text"])[:500]] += 1
        elif method == "Runtime.consoleAPICalled" and params["type"] == "error":
            problems[" ".join(str(one.get("value", one.get("description", ""))) for one in params["args"])[:500]] += 1

    with tempfile.TemporaryDirectory(prefix="grea-port-", ignore_cleanup_errors=True) as profile, \
            Browser(executable, profile, (width, height), listen, flags=LOCAL) as browser:
        browser.call("Runtime.enable")
        browser.call("Page.enable")
        browser.call("Emulation.setDeviceMetricsOverride", width=width, height=height, deviceScaleFactor=scale, mobile=False)
        browser.call("Emulation.setTouchEmulationEnabled", enabled=True)
        browser.call("Emulation.setFocusEmulationEnabled", enabled=True)
        for script in scripts:
            browser.call("Page.addScriptToEvaluateOnNewDocument", source=script)
        browser.call("Page.navigate", url=url)
        played = perform(Page(browser), scenario, steps, out, height, first_seconds=first_seconds)
    return record(out, "original", scenario, scenario_path, digest, start, viewport, played, problems, build=build or url)
