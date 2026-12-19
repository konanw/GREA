"""Photograph every window a suite opens, index the pictures, and find them again for a comparison.

The project's scenarios stay as they are: `plan` writes copies with "captureViewport" added and points the manifest at
them. A picture is taken after the step's own assertions, on the step that opened the window. A window that only appears
as the target of a click gets a read-only step in front of that click.

A picture must never decide a case. Every planned one is marked in the step's note: the runner records a marked picture it
cannot take and goes on, and the step behind an inserted one keeps the time it would have had. A Player built with an older
runner ignores the mark, so the inserted step also carries the wait of the step behind it."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from grea.kernel.io import write_json

CONTRACT = "grea-qa-captures/1"
DEFAULTS = dict(perWindow=2, window=r"[^/@]+", skip=(), settleSeconds=2)
CAPTURE_ENV = "GREA_STEPS_CAPTURE_DIR"
PICTURES_ENV = "GREA_STEPS_PICTURES"  # GreaStepRunner.PicturesEnv
CONTENT = ("text", "visible", "active", "subtree", "textPath", "toggle", "item", "sprite")
CAPTURE = re.compile(r"capture (?:step=(-?\d+)|(\S+)) size=\d+x\d+ path=(.+\.png)")
SHOWN = re.compile(r" pictures window=(\S+) list=(.*)$")
SHOWN_PICTURE = re.compile(r"(.+)@(\d+)x(\d+)")
SKIPPED = re.compile(r"capture skipped step=(\d+) detail=(.*)")
STOPPED = re.compile(r"(?:blocked|assertion) step=(\d+) (.*)")
# First word of a step's note, read by GreaStepRunner: an inserted step, a picture added to a project step, and one added
# although the window may be about to change. A "note" is the one step key every runner accepts.
BEFORE, HERE, BRIEF = MARKS = "grea:capture-before", "grea:capture", "grea:capture-brief"
FIRST_STEP_SECONDS, STEP_WAIT_SECONDS = 80, 0.6  # GreaStepRunner.DefaultFirstTimeout and DefaultWait
LAST_RESORT = 5
PICTURE_SECONDS = 1  # what a picture adds to a scene besides its settle time


def settings(config):
    """Complete the manifest's captureWindows and compile its window pattern."""
    merged = {**DEFAULTS, **(config or {})}
    try:
        return {**merged, "window": re.compile(merged["window"]), "skip": frozenset(merged["skip"])}
    except re.error as error:
        raise ValueError(f"Invalid captureWindows.window pattern: {error}") from error


def step_lists(scenario):
    """The scenario itself, or the cases of a tour that run one after another; only those that have steps."""
    return [row for row in (scenario, *scenario.get("cases", [])) if row.get("steps")]


def mark(step):
    """How GREA planned this step's picture, or None for a step and a picture of the project's own."""
    word = str(step.get("note") or "").partition(" ")[0]
    return word if word in MARKS else None


def shown(step):
    """The window a step leaves on screen, or None when it may have closed it."""
    if step.get("waitClosed"):
        return step.get("observe") if step.get("observe") != step.get("root") else None
    return step.get("observe") or (None if step.get("click") else step.get("root"))


def candidates(steps, options):
    """{window: [(rank, step index, insert before)]}; the lowest rank is the best moment."""
    found, skip = defaultdict(list), options["skip"]
    for i, step in enumerate(steps):
        window, after = shown(step), steps[i + 1] if i + 1 < len(steps) else {}
        # A skipped window is one that fades by itself. A picture now would make the next assertion miss it.
        following = None if after.get("click") else after.get("observe") or after.get("root")
        rank = 0 if step.get("captureViewport") else 1 if any(step.get(key) for key in CONTENT) else 2
        # A window that comes up by itself may close by itself, so the settle time of a rank 2 picture could outlast it.
        # Without a better moment the picture is still tried, with no time added to the step.
        appearing = (rank == 2 and following not in (None, window, step.get("root"))
                     and options["window"].fullmatch(following))
        if window and following not in skip:
            found[window].append((LAST_RESORT if appearing else rank, i, False))
        before = steps[i - 1] if i else {}
        # A waitClick step first closes whatever covers its root, so its root is not in view yet. The first step also
        # waits for the start of the game; an extra step in front of it inherits that wait and is the last choice.
        if step.get("click") and step.get("root") and not step.get("waitClickRoot") and before.get("observe") not in skip:
            found[step["root"]].append((3 if i else 4, i, True))
    return {window: sorted(rows) for window, rows in found.items() if options["window"].fullmatch(window) and window not in skip}


def refusals(steps, options):
    """{window: reasons} for the moments `candidates` leaves out, to explain a window nobody could photograph."""
    found = defaultdict(set)
    for i, step in enumerate(steps):
        before, after = steps[i - 1] if i else {}, steps[i + 1] if i + 1 < len(steps) else {}
        following = None if after.get("click") else after.get("observe") or after.get("root")
        if window := shown(step):
            if following in options["skip"]:
                found[window].add(f"the next step waits for the skipped window {following}")
        elif step.get("observe") or step.get("waitClosed"):
            found[step.get("observe") or step["root"]].add("the step may have closed it")
        if step.get("click") and step.get("root"):
            if step.get("waitClickRoot"):
                found[step["root"]].add(f"{step['waitClickRoot']} may cover it until the step dismisses it")
            elif before.get("observe") in options["skip"]:
                found[step["root"]].add(f"the skipped window {before['observe']} may still be shown")
    return found


def plan(cases, folder, captures, options, selected=None):
    """Return the cases with photographing scenario copies, spreading the pictures over the selected case IDs."""
    cases = json.loads(json.dumps(cases))
    offers, scenarios = defaultdict(list), {}
    for case in cases:
        case["env"] = {**case.get("env", {}), CAPTURE_ENV: str(captures / case["id"]), PICTURES_ENV: "1"}
        for phase, owner in (("main", case), ("cold", case.get("cold"))):
            if not owner:
                continue
            scenario = json.loads(Path(owner["scenario"]).read_bytes())
            if not step_lists(scenario):
                continue
            scenarios[case["id"], phase] = owner, scenario
            # A bootstrap case only has to create the account; its scenario may stop at once.
            if case.get("role") == "bootstrap" or selected and case["id"] not in selected:
                continue
            for part, row in enumerate(step_lists(scenario)):
                for window, rows in candidates(row["steps"], options).items():
                    offers[window].append((rows[0][0], phase == "cold", len(offers[window]), case["id"], phase, (part, *rows[0])))
    wanted = defaultdict(list)
    for window, rows in offers.items():
        rows = [row for row in rows if row[0] < LAST_RESORT] or rows
        chosen = {}
        for *_, case, phase, moment in sorted(rows):
            chosen.setdefault(case, (phase, moment))
        for case, (phase, (part, rank, index, insert)) in list(chosen.items())[:options["perWindow"]]:
            wanted[case, phase, part].append((index, insert, window, rank == LAST_RESORT))
    settle = options["settleSeconds"]
    for key, (owner, scenario) in scenarios.items():
        added = 0
        for part, row in enumerate(step_lists(scenario)):
            steps, picks = row["steps"], wanted[(*key, part)]
            for index, insert, _, brief in picks:
                step = steps[index]
                if insert or step.get("captureViewport"):
                    continue
                step["captureViewport"] = True
                step["note"] = f"{BRIEF if brief else HERE} {step.get('note') or ''}".strip()
                added += PICTURE_SECONDS
                # Nothing asserts the content here, so let the window finish fading in and loading.
                if not brief and not any(step.get(name) for name in CONTENT):
                    added += max(0, settle - step.get("wait", STEP_WAIT_SECONDS))
                    step["wait"] = max(settle, step.get("wait", 0))
            for index, window in sorted({(i, w) for i, insert, w, _ in picks if insert}, reverse=True):
                extra = {"root": window, "observe": window, "label": f"capture {window}", "wait": settle,
                         "captureViewport": True, "note": BEFORE}
                if index == 0 and not steps[0].get("timeout"):
                    # The step loses its first place and with it the long wait for the start of the game.
                    steps[0]["timeout"] = row.get("startupWait") or FIRST_STEP_SECONDS
                if steps[index].get("timeout"):
                    extra["timeout"] = steps[index]["timeout"]
                steps.insert(index, extra)
                added += settle + PICTURE_SECONDS
        owner["captureSeconds"] = added
        # Project hooks may read names from the path, so a copy keeps its file name and the two folders above it.
        target = folder.joinpath(*key, *Path(owner["scenario"]).absolute().parts[1:][-3:])
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json(target, scenario)
        owner["scenario"] = str(target)
    return cases


def _lines(log, scenario, pattern):
    """[(match, the steps of the scenario part that wrote the line)] of one player.log."""
    try:
        lists = {str(row.get("id")): row["steps"] for row in step_lists(json.loads(Path(scenario).read_bytes()))}
    except (OSError, ValueError):
        lists = {}
    if not Path(log).is_file():
        return
    with Path(log).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if line.startswith("GREA-STEPS") and (match := pattern.search(line)):
                yield match, lists.get(line.split(" ")[2], [])  # "GREA-STEPS <time> <scenario id> <phase> ..."


def pictures(log, scenario):
    """[(step index or capture name, window, label, file, brief)] of one player.log."""
    for match, steps in _lines(log, scenario, CAPTURE):
        if match[1] and 0 <= int(match[1]) < len(steps):
            step = steps[int(match[1])]
            yield (int(match[1]), step.get("observe") or step.get("root") or "", step.get("label", ""), Path(match[3]),
                   mark(step) == BRIEF)
        else:
            yield match[2] or f"step={match[1]}", match[2] or "", "", Path(match[3]), False


def untaken(log, scenario):
    """[(window, reason, whether it ended the scene)] of the planned pictures one Player could not take.

    Only a Player built with a runner that does not know the mark ends its scene there."""
    for pattern in (SKIPPED, STOPPED):
        for match, steps in _lines(log, scenario, pattern):
            step = steps[int(match[1])] if int(match[1]) < len(steps) else {}
            # An added picture leaves the project's own assertions in charge; an inserted step has none.
            if mark(step) and (pattern is SKIPPED or mark(step) == BEFORE or match[2].startswith("capture ")):
                yield step.get("observe") or step["root"], match[2].strip(), pattern is STOPPED


def pictures_shown(results, root):
    """({window: {(name, width, height)}}, scenes that wrote such lines, scenes) of a suite: the pictures each window showed.
    A window is a name, or for one that was not the step's own the path of objects above the picture, starting with "/"."""
    found, read, total = defaultdict(set), 0, 0
    for _, _, run, _ in scenes(results, root):
        total, before = total + 1, read
        if not (run / "player.log").is_file():
            continue
        with (run / "player.log").open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                if line.startswith("GREA-STEPS") and (match := SHOWN.search(line.rstrip("\r\n"))):
                    read = before + 1
                    for value in match[2].split("|"):
                        if part := SHOWN_PICTURE.fullmatch(value):
                            found[match[1]].add((part[1], int(part[2]), int(part[3])))
    return dict(found), read, total


def scenes(results, root):
    """(case row, phase, run directory, scenario) of every scene that ran."""
    for row in results:
        if not row.get("runDir"):
            continue
        run = root / row["runDir"]
        yield row, "main", run, row.get("scenario")
        if row.get("cold"):
            yield row, "cold", run / "cold", row["cold"].get("scenario")


def collect(results, root):
    """Every picture of a suite: {window, case, phase, step, label, file, status}; "brief" when nothing let it settle."""
    rows = []
    for row, phase, run, scenario in scenes(results, root):
        for step, window, label, path, brief in pictures(run / "player.log", scenario or ""):
            if path.is_file():
                rows.append(dict(window=window, case=row["id"], phase=phase, step=step, label=label, file=str(path),
                                 status=row["status"], **(dict(brief=True) if brief else {})))
    return sorted(rows, key=lambda r: (r["window"], r["case"], r["phase"], str(r["step"]), r["file"]))


def index(output, results, options):
    """Write captures/index.json and index.md for a finished suite; returns the counts."""
    rows, windows, planned = collect(results, output), defaultdict(set), defaultdict(set)
    refused, failed, interrupted = defaultdict(set), defaultdict(set), {}
    for row, phase, run, scenario in scenes(results, output):
        try:
            parts = step_lists(json.loads(Path(scenario or "").read_bytes()))
        except (OSError, ValueError):
            continue
        for part in parts:
            for step in part["steps"]:
                for window in (step.get("root"), step.get("observe")):
                    if window and options["window"].fullmatch(window):
                        windows[window].add(row["id"])
                if step.get("captureViewport"):
                    planned[step.get("observe") or step.get("root")].add(row["id"])
            for window, why in refusals([step for step in part["steps"] if mark(step) != BEFORE], options).items():
                refused[window] |= why
        for window, why, ended in untaken(run / "player.log", scenario):
            failed[window].add(why)
            if ended:
                interrupted[row["id"]] = dict(case=row["id"], phase=phase, window=window, detail=why)
    folder = output / "captures"
    folder.mkdir(exist_ok=True)
    for row in rows:
        if Path(row["file"]).is_relative_to(folder):
            row["file"] = Path(row["file"]).relative_to(folder).as_posix()
    taken = {row["window"] for row in rows}

    def explain(window):
        if window in options["skip"]:
            return "skipped", "captureWindows.skip names it"
        if failed[window]:
            return "capture-failed", "; ".join(sorted(failed[window]))
        if planned[window]:
            return "step-not-reached", "the scene ended before the step that takes the picture"
        return "no-stable-moment", "; ".join(sorted(refused[window])) or "only a bootstrap case or a wait shows it"
    missing = []
    for window, cases in sorted(windows.items()):
        if window not in taken:
            reason, detail = explain(window)
            missing.append(dict(window=window, reason=reason, detail=detail, cases=sorted(cases)))
    counts = dict(pictures=len(rows), windows=len(windows), windowsWithPicture=len(taken & windows.keys()),
                  missing=dict(Counter(row["reason"] for row in missing)))
    stopped = list(interrupted.values())
    write_json(folder / "index.json", dict(contract=CONTRACT, counts=counts, pictures=rows, missing=missing, interrupted=stopped))
    lines = ["# Captures", "", f"{len(rows)} pictures; {counts['windowsWithPicture']} of {len(windows)} windows.", "",
             "| Window | Case | Phase | Step | Label | File |", "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {r['window']}{' (brief)' if r.get('brief') else ''} | {r['case']} | {r['phase']} | {r['step']} | {r['label']} "
              f"| [{Path(r['file']).name}](<{r['file']}>) |" for r in rows]
    if missing:
        lines += ["", "## Windows without a picture", "", "| Window | Reason | Detail | Cases |", "| --- | --- | --- | --- |"]
        lines += [f"| {r['window']} | {r['reason']} | {r['detail'].replace('|', chr(92) + '|')[:200]} | {', '.join(r['cases'][:3])} |"
                  for r in missing]
    if stopped:
        lines += ["", "## Cases ended by a picture", "",
                  "This Player has an older step runner that fails a case when a picture cannot be taken. Stage the current runner "
                  "with `qa steps-stage --replace`, rebuild the Player and run these cases again before judging them.", "",
                  "| Case | Phase | Window | Detail |", "| --- | --- | --- | --- |"]
        lines += [f"| {r['case']} | {r['phase']} | {r['window']} | {r['detail'].replace('|', chr(92) + '|')[:200]} |" for r in stopped]
    (folder / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return dict(counts, interrupted=[row["case"] for row in stopped], index=str(folder / "index.json"))
