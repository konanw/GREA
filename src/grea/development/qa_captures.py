"""Photograph every window a suite opens, index the pictures, and find them again for a comparison.

The project's scenarios stay as they are: `plan` writes copies with "captureViewport" added and points the manifest at
them. A picture is taken after the step's own assertions, on the step that opened the window. A window that only appears
as the target of a click gets a read-only step in front of that click."""
from collections import Counter, defaultdict
import json
from pathlib import Path
import re

from grea.kernel.io import write_json

CONTRACT = "grea-qa-captures/1"
DEFAULTS = dict(perWindow=2, window=r"[^/@]+", skip=(), settleSeconds=2)
CAPTURE_ENV = "GREA_STEPS_CAPTURE_DIR"
CONTENT = ("text", "visible", "active", "subtree", "textPath", "toggle", "item", "sprite")
CAPTURE = re.compile(r"capture (?:step=(-?\d+)|(\S+)) size=\d+x\d+ path=(.+\.png)")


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


def shown(step):
    """The window a step leaves on screen, or None when it may have closed it."""
    if step.get("waitClosed"):
        return None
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
        appearing = (rank == 2 and following not in (None, window, step.get("root"))
                     and options["window"].fullmatch(following))
        if window and following not in skip and not appearing:
            found[window].append((rank, i, False))
        before = steps[i - 1] if i else {}
        # A waitClick step first closes whatever covers its root, so its root is not in view yet. The first step also
        # waits for the start of the game; an extra step in front of it inherits that wait and is the last choice.
        if step.get("click") and step.get("root") and not step.get("waitClickRoot") and before.get("observe") not in skip:
            found[step["root"]].append((3 if i else 4, i, True))
    return {window: sorted(rows) for window, rows in found.items() if options["window"].fullmatch(window) and window not in skip}


def plan(cases, folder, captures, options, selected=None):
    """Return the cases with photographing scenario copies, spreading the pictures over the selected case IDs."""
    cases = json.loads(json.dumps(cases))
    offers, scenarios = defaultdict(list), {}
    for case in cases:
        case["env"] = {**case.get("env", {}), CAPTURE_ENV: str(captures / case["id"])}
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
        chosen = {}
        for *_, case, phase, moment in sorted(rows):
            chosen.setdefault(case, (phase, moment))
        for case, (phase, (part, _, index, insert)) in list(chosen.items())[:options["perWindow"]]:
            wanted[case, phase, part].append((index, insert, window))
    settle = options["settleSeconds"]
    for key, (owner, scenario) in scenarios.items():
        for part, row in enumerate(step_lists(scenario)):
            steps, picks = row["steps"], wanted[(*key, part)]
            for index, insert, _ in picks:
                if not insert and not steps[index].get("captureViewport"):
                    steps[index]["captureViewport"] = True
                    # Nothing asserts the content here, so let the window finish fading in and loading.
                    if not any(steps[index].get(name) for name in CONTENT):
                        steps[index]["wait"] = max(settle, steps[index].get("wait", 0))
            for index, window in sorted({(i, w) for i, insert, w in picks if insert}, reverse=True):
                steps.insert(index, {"root": window, "observe": window, "label": f"capture {window}", "wait": settle,
                                     "captureViewport": True})
        # Project hooks may read names from the path, so a copy keeps its file name and the two folders above it.
        target = folder.joinpath(*key, *Path(owner["scenario"]).absolute().parts[1:][-3:])
        target.parent.mkdir(parents=True, exist_ok=True)
        write_json(target, scenario)
        owner["scenario"] = str(target)
    return cases


def pictures(log, scenario):
    """[(step index or capture name, window, label, file)] of one player.log."""
    try:
        lists = {str(row.get("id")): row["steps"] for row in step_lists(json.loads(Path(scenario).read_bytes()))}
    except (OSError, ValueError):
        lists = {}
    if not Path(log).is_file():
        return
    with Path(log).open(encoding="utf-8", errors="replace") as stream:
        for line in stream:
            if not line.startswith("GREA-STEPS") or not (match := CAPTURE.search(line)):
                continue
            steps = lists.get(line.split(" ")[2], [])  # "GREA-STEPS <time> <scenario id> <phase> ..."
            if match[1] and 0 <= int(match[1]) < len(steps):
                step = steps[int(match[1])]
                yield int(match[1]), step.get("observe") or step.get("root") or "", step.get("label", ""), Path(match[3])
            else:
                yield match[2] or f"step={match[1]}", match[2] or "", "", Path(match[3])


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
    """Every picture of a suite: {window, case, phase, step, label, file, status}."""
    rows = []
    for row, phase, run, scenario in scenes(results, root):
        for step, window, label, path in pictures(run / "player.log", scenario or ""):
            if path.is_file():
                rows.append(dict(window=window, case=row["id"], phase=phase, step=step, label=label, file=str(path),
                                 status=row["status"]))
    return sorted(rows, key=lambda r: (r["window"], r["case"], r["phase"], str(r["step"]), r["file"]))


def index(output, results, options):
    """Write captures/index.json and index.md for a finished suite; returns the counts."""
    rows, windows, planned = collect(results, output), defaultdict(set), defaultdict(set)
    for row, _, _, scenario in scenes(results, output):
        for part in step_lists(json.loads(Path(scenario).read_bytes())) if scenario and Path(scenario).is_file() else ():
            for step in part["steps"]:
                for window in (step.get("root"), step.get("observe")):
                    if window and options["window"].fullmatch(window):
                        windows[window].add(row["id"])
                if step.get("captureViewport"):
                    planned[step.get("observe") or step.get("root")].add(row["id"])
    folder = output / "captures"
    folder.mkdir(exist_ok=True)
    for row in rows:
        if Path(row["file"]).is_relative_to(folder):
            row["file"] = Path(row["file"]).relative_to(folder).as_posix()
    taken = {row["window"] for row in rows}

    def reason(window):
        if window in options["skip"]:
            return "skipped"
        return "step-not-reached" if planned[window] else "no-stable-moment"
    missing = [dict(window=window, reason=reason(window), cases=sorted(cases)) for window, cases in sorted(windows.items())
               if window not in taken]
    counts = dict(pictures=len(rows), windows=len(windows), windowsWithPicture=len(taken & windows.keys()),
                  missing=dict(Counter(row["reason"] for row in missing)))
    write_json(folder / "index.json", dict(contract=CONTRACT, counts=counts, pictures=rows, missing=missing))
    lines = ["# Captures", "", f"{len(rows)} pictures; {counts['windowsWithPicture']} of {len(windows)} windows.", "",
             "| Window | Case | Phase | Step | Label | File |", "| --- | --- | --- | --- | --- | --- |"]
    lines += [f"| {r['window']} | {r['case']} | {r['phase']} | {r['step']} | {r['label']} | [{Path(r['file']).name}](<{r['file']}>) |"
              for r in rows]
    if missing:
        lines += ["", "## Windows without a picture", "", "| Window | Reason | Cases |", "| --- | --- | --- |"]
        lines += [f"| {r['window']} | {r['reason']} | {', '.join(r['cases'][:3])} |" for r in missing]
    (folder / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return dict(counts, index=str(folder / "index.json"))
