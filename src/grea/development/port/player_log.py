"""Turn the log of a Unity Player that played a step scenario into a run that can be compared with the original."""

import re
import shutil
from pathlib import Path

from grea.contracts.port import RUN
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json
from .original import kind, steps_of
from .plan import Plan

LINE = re.compile(r"GREA-STEPS \S+ (.*)$")
START = re.compile(r"start view=(\d+)x(\d+) steps=(\d+)$")
DONE = re.compile(r"step=(\d+) root=")
SEEN = re.compile(r"observe root=(\S*) text=(.*)$")
CAPTURE = re.compile(r"capture step=(\d+) size=\d+x\d+ path=(.+\.png)$")
STOPPED = re.compile(r"(?:blocked|assertion) (?:step=(\d+) |scenario )?(.*)$")
MESSAGE = re.compile(r"message (send|receive) (\S+) (.*)$")
MEGABYTE = 1024 * 1024


def _json(text, where):
    try:
        return load(text.encode("utf-8"))
    except ValueError as error:
        fail("PORT_PLAYER_LOG", where, f"Not JSON: {error}")


def convert(log_path, scenario_path, output, *, start, build, plan_path=None, system=None, state_path=None):
    scenario, steps, digest = steps_of(scenario_path)
    plan = Plan(plan_path) if plan_path else None
    if (plan is None) != (system is None):
        fail("PORT_SYSTEM", str(system), "--plan and --system go together")
    log_path = safe(log_path)
    prefix = f"{scenario.get('id')} {scenario.get('phase') or ''} "
    lines = []
    for text in read(log_path, 512 * MEGABYTE).decode("utf-8", errors="replace").splitlines():
        match = LINE.search(text)
        if match and match[1].startswith(prefix):
            lines.append(match[1][len(prefix):])
    begins = [index for index, text in enumerate(lines) if START.match(text)]
    if not begins:
        fail("PORT_PLAYER_LOG", str(log_path), f"No run of scenario {scenario.get('id')} in this log")
    lines = lines[begins[-1]:]  # a log can hold an earlier try
    view = START.match(lines[0])
    if int(view[3]) != len(steps):
        fail("PORT_PLAYER_LOG", str(log_path), "The scenario file has another number of steps than the one that was played")
    rows = [dict(index=index, label=step.get("label", ""), kind=kind(step), texts=[]) for index, step in enumerate(steps)]
    at, done, finished, failure, state, messages, pictures = 0, 0, False, None, None, [], {}
    for text in lines[1:]:
        if match := MESSAGE.match(text):
            messages.append(dict(step=min(at, len(rows) - 1), direction=match[1], id=match[2], body=_json(match[3], f"message {match[2]}")))
        elif text.startswith("state "):
            state = _json(text[6:], "state")
        elif match := SEEN.match(text):
            rows[min(at, len(rows) - 1)]["texts"] = [word for word in match[2].split("|") if word.strip()]
        elif match := CAPTURE.match(text):
            pictures[int(match[1])] = Path(match[2])
        elif match := DONE.match(text):
            done, at = done + 1, int(match[1]) + 1
        elif text == "scenario steps completed":
            finished = True
        elif (match := STOPPED.match(text)) and failure is None:
            failure = match[2]
            rows[min(int(match[1]) if match[1] else at, len(rows) - 1)]["failure"] = failure
    if not finished and failure is None:
        # A Player that crashed or was closed must not look like one that passed.
        failure = "the log ends before the scenario does"
        rows[min(at, len(rows) - 1)]["failure"] = failure
    inputs = [path for path in (log_path, scenario_path, state_path, plan_path) if path]
    out = new_output(output, inputs)
    for index, path in pictures.items():
        if index < len(rows) and path.is_file():
            rows[index]["picture"] = f"step-{index:02d}.png"
            shutil.copyfile(path, out / rows[index]["picture"])
    if state_path:
        state = load(read(state_path, 256 * MEGABYTE))
    status = "failed" if failure else "passed"
    result = dict(contract=RUN, client="new", build=build, system=system, codeSha256=plan.digest(system) if plan else None,
                  scenario=str(scenario.get("id")), scenarioSha256=digest, start=start, viewport=[int(view[1]), int(view[2])],
                  status=status, steps=rows, messages=messages, state=state, problems=[])
    write_json(out / "run.json", result)
    return dict(contract=RUN, status=status, report=str(out / "run.json"), scenario=result["scenario"], steps=len(rows), done=done,
                messages=len(messages), pictures=sum("picture" in row for row in rows), **({"failure": failure} if failure else {}))
