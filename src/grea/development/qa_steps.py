"""Check declarative UI step scenarios and stage the GreaStepRunner Player runtime into a Unity project.

The checker applies the same rules as GreaStepRunner.cs before a Player starts, so a scenario typo fails in
seconds instead of after a build and a launch. Staging writes an auditable overlay and never touches the project.
"""

import json
import math
from collections import Counter
from pathlib import Path, PurePosixPath

from jsonschema import Draft202012Validator

from grea.contracts.qa_steps import (
    CONDITION_CHECKS, CONTRACT, EXTENSION_CONTRACT, EXTENSION_FILENAME, FLOW_KEYS, SCENARIO_FILENAME, SCENARIO_KEYS,
    STEP_KEYS, documents)
from grea.kernel.errors import fail
from grea.kernel.io import inside, load, new_output, read, safe, sha, write_json

TARGETS = Path(__file__).with_name("targets")
RUNTIME = "GreaStepRunner.cs"
RUNTIMES = (RUNTIME, "GreaStepAutoplay.cs", "GreaStepOutline.cs", "GreaStepWalk.cs", "GreaStepScreens.cs", "GreaStepPlayers.cs",
            "GreaSceneMeter.cs", "GreaSceneParts.cs", "GreaSceneLayers.cs", "Resources/GreaSceneLayers.shader")
ASSEMBLY = "GreaSteps"
DIRECTORY = "Assets/GreaSteps"
MAX_FILES = 20000
LONG_WAIT = 3  # Seconds; a longer fixed pause usually stands for a condition nobody wrote down.


def extension(path):
    """Load an extension declaration: extra scenario keys, step keys and phases the project runs itself."""
    if path is None:
        return dict(contract=EXTENSION_CONTRACT, scenarioKeys=[], stepKeys=[], phases=[], flowKinds=[], checks=[])
    doc = load(read(path, 1024 * 1024))
    error = next(Draft202012Validator(documents()[EXTENSION_FILENAME]).iter_errors(doc), None)
    if error:
        fail("STEPS_EXTENSION", f"{path}{error.json_path}", error.message)
    clash = sorted(set(doc.get("scenarioKeys", [])) & set(SCENARIO_KEYS) |
                   set(doc.get("stepKeys", [])) & set(STEP_KEYS))
    if clash:
        fail("STEPS_EXTENSION", str(path), "Extension redeclares core keys: " + ", ".join(clash))
    if "until" in doc.get("flowKinds", []):
        fail("STEPS_EXTENSION", str(path), "Extension redeclares the built-in flow kind until")
    return dict(contract=EXTENSION_CONTRACT, scenarioKeys=doc.get("scenarioKeys", []),
                stepKeys=doc.get("stepKeys", []), phases=doc.get("phases", []),
                flowKinds=doc.get("flowKinds", []), checks=doc.get("checks", []))


def _strict(raw):
    def pairs(items):
        out = {}
        for key, value in items:
            if key in out:
                raise ValueError(f"duplicate key {key}")
            out[key] = value
        return out

    def constant(value):
        raise ValueError(f"non-finite number {value}")
    return json.loads(raw.decode("utf-8"), object_pairs_hook=pairs, parse_constant=constant)


def step_problem(step):
    """Cross-field rules shared with GreaStepRunner.Validate. Returns None or a message."""
    def has(key):
        return step.get(key) not in (None, "")
    if (has("waitClickRoot")) != (has("waitClick")):
        return "waitClickRoot and waitClick go together"
    if has("waitClick") and (step.get("waitClickRoot") == step.get("root") or has("input") or
                             has("inputTarget") or has("scrollTarget")):
        return "waitClick needs another root and no input or scrollTarget"
    if has("input") and ("inputText" not in step or has("click") or has("scrollTarget")):
        return "input needs inputText and no click or scrollTarget"
    if has("scrollTarget"):
        wheel = step.get("wheel", 0)
        if has("click") or not isinstance(wheel, (int, float)) or wheel == 0 or not math.isfinite(wheel):
            return "scrollTarget needs a finite non-zero wheel and no click"
    if step.get("waitClosed") and not has("click"):
        return "waitClosed needs click"
    return None


def _step_errors(step, step_known, where):
    errors = []
    extra = sorted(set(step) - step_known)
    if extra:
        errors.append((where, "unknown keys " + ", ".join(extra)))
    problem = step_problem(step)
    if problem:
        errors.append((where, problem))
    return errors


def _condition_errors(condition, ext, where):
    if not isinstance(condition, dict):
        return []
    errors = []
    if condition.get("check") is not None and condition["check"] not in ext["checks"]:
        errors.append((where, f"check {condition['check']} is not declared by the extension"))
    if "args" in condition and "check" not in condition:
        errors.append((where, "args needs check"))
    if any(key in condition for key in CONDITION_CHECKS) and "root" not in condition:
        errors.append((where, "text and visibility checks need a root"))
    return errors


def _autoplay_errors(policy, ext, where):
    if not isinstance(policy, dict):
        return []
    errors, ids = [], Counter()
    step_known = set(STEP_KEYS) | set(ext["stepKeys"])
    for index, rule in enumerate(policy.get("rules") or []):
        if not isinstance(rule, dict):
            continue
        ids[rule.get("id")] += 1
        errors.extend(_condition_errors(rule.get("when"), ext, f"{where}rules[{index}].when"))
        for key in ("captureAfter", "captureEach"):
            if key in rule and "capture" not in rule:
                errors.append((f"{where}rules[{index}]", f"{key} needs capture"))
        if isinstance(rule.get("do"), dict):
            errors.extend(_step_errors(rule["do"], step_known, f"{where}rules[{index}].do"))
    for index, flow in enumerate(policy.get("flows") or []):
        if not isinstance(flow, dict):
            continue
        ids[flow.get("id")] += 1
        kind = flow.get("kind", "until")
        if kind == "until":
            extra = sorted(set(flow) - set(FLOW_KEYS))
            if extra:
                errors.append((f"{where}flows[{index}]", "unknown keys " + ", ".join(extra)))
            if "until" not in flow:
                errors.append((f"{where}flows[{index}]", "an until flow needs until"))
            errors.extend(_condition_errors(flow.get("until"), ext, f"{where}flows[{index}].until"))
        elif kind not in ext["flowKinds"]:
            errors.append((f"{where}flows[{index}]", f"flow kind {kind} is not declared by the extension"))
    errors.extend((where, f"duplicate rule or flow id {ident}") for ident, count in ids.items() if count > 1)
    return errors


def _walk_errors(walk, ext, where):
    if not isinstance(walk, dict):
        return []
    errors = [error for key in ("begin", "until") for error in _condition_errors(walk.get(key), ext, f"{where}{key}")]
    way = walk.get("way")
    if way != "idle" and "stuckSeconds" not in walk:
        errors.append((where, "stuckSeconds is required: how long the player may be unable to go on"))
    if "sources" in walk and way != "sources":
        errors.append((where, "sources belongs to the way sources"))
    return errors


def _scenario_errors(doc, ext, where, top):
    errors = []
    known = set(SCENARIO_KEYS) | set(ext["scenarioKeys"])
    unknown = sorted(set(doc) - known)
    if unknown:
        errors.append((where, "unknown scenario keys " + ", ".join(unknown)))
    owned = doc.get("phase") in ext["phases"]
    steps, cases = doc.get("steps") or [], (doc.get("cases") or []) if top else []
    if not top and "cases" in doc:
        errors.append((where, "cases cannot nest"))
    if "autoplay" in doc:
        if not top or steps or cases:
            errors.append((where, "autoplay replaces steps and cases"))
        errors.extend(_autoplay_errors(doc["autoplay"], ext, where + "autoplay."))
    if "walk" in doc:
        if not top or steps or cases or "autoplay" in doc:
            errors.append((where, "walk replaces steps, cases and autoplay"))
        errors.extend(_walk_errors(doc["walk"], ext, where + "walk."))
    if not {"walk", "autoplay"} & set(doc) and not owned and not steps and not cases:
        errors.append((where, "needs steps, cases or autoplay or walk (or a phase the extension declares)"))
    step_known = set(STEP_KEYS) | set(ext["stepKeys"])
    for index, step in enumerate(steps):
        if isinstance(step, dict):
            errors.extend(_step_errors(step, step_known, f"{where}steps[{index}]"))
    for index, case in enumerate(cases):
        if isinstance(case, dict):
            errors.extend(_scenario_errors(case, ext, f"{where}cases[{index}].", False))
    return errors


def _files(paths):
    seen = []
    for item in paths:
        path = safe(item)
        if path.is_dir():
            seen.extend(sorted(p for p in path.rglob("*.json") if p.is_file()))
        elif path.is_file():
            seen.append(path)
        else:
            fail("STEPS_INPUT", str(path), "Expected a scenario file or directory")
        if len(seen) > MAX_FILES:
            fail("STEPS_INPUT", str(path), f"More than {MAX_FILES} scenario files")
    return list(dict.fromkeys(seen))


def _placed(doc, where="$"):
    """Every step of a scenario and of its cases, with its place in the file."""
    for index, step in enumerate(doc.get("steps") or () if isinstance(doc.get("steps"), list) else ()):
        if isinstance(step, dict):
            yield f"{where}.steps[{index}]", step
    for index, case in enumerate(doc.get("cases") or () if isinstance(doc.get("cases"), list) else ()):
        if isinstance(case, dict):
            yield from _placed(case, f"{where}.cases[{index}]")


def check(paths, extension_path=None, out=None):
    """Validate scenario files; returns a report and writes report.json when out is given.

    fixedWaits lists long pauses by the clock. They are allowed, but a step that waits for what it needs to see is
    faster on a quiet machine and does not fail on a busy one."""
    ext = extension(extension_path)
    validator = Draft202012Validator(documents()[SCENARIO_FILENAME])
    files = _files(paths)
    rows, usage = [], Counter()
    for path in files:
        problems = []
        try:
            doc = _strict(read(path, 4 * 1024 * 1024))
        except (UnicodeDecodeError, ValueError) as error:
            rows.append(dict(file=str(path), errors=[dict(path="$", message=f"invalid JSON: {error}")]))
            continue
        if not isinstance(doc, dict):
            rows.append(dict(file=str(path), errors=[dict(path="$", message="scenario must be an object")]))
            continue
        for error in validator.iter_errors(doc):
            problems.append((error.json_path, error.message))
        problems.extend(_scenario_errors(doc, ext, "$.", True))
        policy = doc.get("autoplay") if isinstance(doc.get("autoplay"), dict) else {}
        rules = [rule.get("do") for rule in policy.get("rules") or [] if isinstance(rule, dict)]
        for step in [*(doc.get("steps") or []), *rules]:
            if isinstance(step, dict):
                usage.update(step.keys())
        rows.append(dict(file=str(path), errors=[dict(path=p, message=m) for p, m in problems]))
        rows[-1].update(fixed=[dict(path=place, seconds=step["wait"]) for place, step in _placed(doc)
                               if type(step.get("wait")) in (int, float) and step["wait"] > LONG_WAIT])
    failed = [row for row in rows if row["errors"]]
    report = dict(contract=CONTRACT, status="failed" if failed else "passed" if rows else "not_checked", files=len(rows),
                  passed=len(rows) - len(failed), failed=len(failed),
                  extension=str(extension_path) if extension_path else None,
                  stepKeyUsage=dict(sorted(usage.items())),
                  failures=[dict(file=row["file"], errors=row["errors"]) for row in failed],
                  fixedWaits=[dict(file=row["file"], **item) for row in rows for item in row.get("fixed", ())])
    if out:
        output = new_output(out, [Path(p) for p in paths] + ([Path(extension_path)] if extension_path else []))
        write_json(output / "report.json", report)
        report = dict(report, report=str(output / "report.json"))
    return report


def source(name):
    """One runtime file. The shader lies in a Resources folder of the project, because only its name leads to it."""
    return read(TARGETS / PurePosixPath(name).name)


def place(folder):
    """Write the runtime files into a folder of a project."""
    for name in RUNTIMES:
        path = Path(folder) / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source(name))


def _asset_directory(relative):
    path = PurePosixPath(relative)
    if path.as_posix() != relative or path.parts[:1] != ("Assets",) or ".." in path.parts or "\\" in relative:
        fail("STEPS_ASSET_PATH", relative, "Expected a relative Assets/... directory")
    return path


def stage(project, out, directory=DIRECTORY, replace=False):
    """Write the runtime files under directory into a fresh overlay with an apply.json receipt.

    replace must match whether the runner is already installed; a runtime file added since that install is new."""
    root = safe(project)
    if not (root / "ProjectSettings/ProjectVersion.txt").is_file() or not (root / "Assets").is_dir():
        fail("STEPS_PROJECT", str(root), "Expected a Unity project")
    folder = _asset_directory(directory)
    planned = []
    for name in RUNTIMES:
        relative = (folder / name).as_posix()
        original = inside(root, relative)
        old = sha(read(original)) if original.is_file() else None
        if name == RUNTIME and replace != (old is not None):
            fail("STEPS_STAGING_COLLISION", relative,
                 "Expected an existing runtime to replace" if replace else "Runtime already exists; pass --replace")
        if name != RUNTIME and old is not None and not replace:
            fail("STEPS_STAGING_COLLISION", relative, "Runtime already exists; pass --replace")
        planned.append((relative, source(name), old))
    output = new_output(out, [root])
    files = []
    for relative, raw, old in planned:
        target = output / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
        files.append(dict(path=relative, sha256=sha(raw), replaces=relative if old else None, oldSha256=old))
    receipt = dict(status="ok", contract=CONTRACT, project=str(root), files=files,
                   activation=dict(scenario="GREA_STEPS_SCENARIO", capture="GREA_STEPS_CAPTURE_DIR",
                                   result="GREA_STEPS_RESULT"))
    write_json(output / "apply.json", receipt)
    return dict(receipt, report=str(output / "apply.json"))


def install(copy):
    """Put the runtime into a test copy of a project, in an assembly of its own; the project's own runtime stays.

    Returns what the copy now holds: added, own (the current files), old (another version of them) or no-ugui."""
    root = safe(copy)
    present = [path for part in ("Assets", "Packages") for path in sorted((root / part).rglob(RUNTIME))]
    if present:
        current = all((present[0].parent / name).is_file() and read(present[0].parent / name) == source(name) for name in RUNTIMES)
        return "own" if current else "old"
    packages = [root / "Packages" / name for name in ("manifest.json", "packages-lock.json")]
    named = any("com.unity.ugui" in load(read(path)).get("dependencies", {}) for path in packages if path.is_file())
    if not named and not (root / "Packages/com.unity.ugui").is_dir():
        return "no-ugui"
    folder = inside(root, DIRECTORY)
    place(folder)
    write_json(folder / f"{ASSEMBLY}.asmdef", dict(name=ASSEMBLY, references=["UnityEngine.UI"], autoReferenced=False))
    return "added"
