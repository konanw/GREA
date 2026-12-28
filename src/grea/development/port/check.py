"""Check the plan and the new code before anything runs: ownership, forbidden code, Prefab nodes, specifications, scenarios."""

import json
import re

from grea.contracts.port import CHECK, SECTIONS
from grea.development.qa_steps import check as check_steps
from grea.development.qa_steps import extension
from grea.development.rewrite.lifted_residue import DEFAULT_PATTERNS
from grea.kernel.errors import fail
from grea.kernel.io import read, write_json
from grea.kernel.unity_prefab_refs import node_paths
from .plan import Plan, matches

# The original may be read, never carried over: translated code, the layers that run it, and calls into a script engine.
FORBIDDEN = (*DEFAULT_PATTERNS, r"\bSourceServices\b", r"\bLegacy(?:Ports|Value|Runtime)\b", r"\bSourcePackage\b",
             r"\b(?:JSContext|JSValue|JavaScriptCore|QuickJS|ScriptEngine)\b", r"\bPlain_[A-Za-z]{1,3}_\d+\b", r"\bModule_\d+\b")
# Interface built in code cannot be changed in the Prefab, so what an artist edits does not reach the game.
BUILT_UI = r"\bAddComponent\s*(?:<\s*|\(\s*typeof\s*\(\s*)(?:[\w.]+\.)?(?:Image|RawImage|Text|TextMeshProUGUI|TMP_Text|Button)\b"
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*$", re.M)
UNFILLED = "待填"


def is_request(step):
    return "request" in step


def specification(path, sections):
    """Problems of one specification: missing headings, headings without text, template marks left over."""
    if not path.is_file():
        return ["missing: " + path.name]
    text = read(path).decode("utf-8")
    found = list(HEADING.finditer(text))
    problems, bodies = [], {}
    for at, heading in enumerate(found):
        end = found[at + 1].start() if at + 1 < len(found) else len(text)
        bodies[heading[1]] = bodies.get(heading[1], "") + text[heading.end():end].strip()
    for name in sections:
        if name not in bodies:
            problems.append(f"no section {name}")
        elif not bodies[name]:
            problems.append(f"section {name} is empty")
    if UNFILLED in text:
        problems.append(f"{text.count(UNFILLED)} places still say {UNFILLED}")
    return problems


def scenario(path, steps_extension):
    """(problems, whether it plays the player's way) of one scenario."""
    if not path.is_file():
        return ["missing: " + path.name], False
    declared = extension(steps_extension)
    text = read(path).decode("utf-8")
    try:
        document = json.loads(text)
    except ValueError as error:
        return [f"invalid JSON: {error}"], False
    steps = [step for step in document.get("steps", []) if isinstance(step, dict)] if isinstance(document, dict) else []
    problems = []
    if any(is_request(step) for step in steps) and "request" not in declared["stepKeys"]:
        problems.append('uses "request" steps: declare the key in stepsExtension and answer it in the project')
    else:
        report = check_steps([path], steps_extension)
        problems += [f"{row['path']}: {row['message']}" for failure in report["failures"] for row in failure["errors"]]
    if not steps:
        problems.append("needs steps; cases and autoplay cannot be compared step by step")
    return problems, bool(steps) and any(step.get("click") for step in steps) and not any(is_request(step) for step in steps)


def _code(plan, name, patterns, allowed):
    problems = []
    for relative, path in plan.code(name).items():
        text = read(path).decode("utf-8-sig", errors="replace")
        for pattern, kind in patterns:
            if any(row["pattern"] == pattern.pattern and matches(relative, [row["path"]]) for row in allowed):
                continue
            for match in pattern.finditer(text):
                problems.append(dict(kind=kind, file=relative, line=text.count("\n", 0, match.start()) + 1, found=match[0][:120]))
    return problems


def system_problems(plan, name, *, code=True):
    """Everything that keeps one system from being compared. With code=False only what must be there before writing."""
    system, problems = plan.system(name), []
    add = lambda kind, text, **more: problems.append(dict(kind=kind, found=text, **more))
    if not system.get("spec"):
        add("specification", "no spec in the plan")
    else:
        for text in specification(plan.beside(system["spec"]), plan.rules.get("sections", SECTIONS)):
            add("specification", text, file=system["spec"])
    steps_extension = plan.beside(plan.data["stepsExtension"]) if plan.data.get("stepsExtension") else None
    played = False
    for entry in system.get("scenarios", []):
        found, clicks = scenario(plan.beside(entry), steps_extension)
        played |= clicks and not found
        for text in found:
            add("scenario", text, file=entry)
    if not played:
        add("scenario", "no scenario that clicks through the system without direct requests")
    if not code:
        return problems
    if not plan.code(name):
        add("code", "no C# file in " + (", ".join(system.get("code", [])) or "the plan"))
    try:
        patterns = [(re.compile(text), "forbidden") for text in (*FORBIDDEN, *plan.rules.get("forbidden", []))]
    except re.error as error:
        fail("PORT_PLAN", "rules.forbidden", str(error))
    problems += _code(plan, name, [*patterns, (re.compile(BUILT_UI), "interface-in-code")], plan.rules.get("allowed", []))
    if not system.get("prefabs"):
        add("prefab", "no Prefab in the plan; the interface has to come from Prefabs")
    for entry, wanted in system.get("prefabs", {}).items():
        path = plan.in_project(entry)
        if not path.is_file():
            add("prefab", "missing", file=entry)
            continue
        nodes, nested = node_paths(path)
        for node in wanted:
            if node not in nodes:
                add("prefab", f"no node {node}" + ("; it may be inside a nested Prefab, name that Prefab instead" if nested else ""), file=entry)
    if plan.data.get("switchFile"):
        path, word = plan.in_project(plan.data["switchFile"]), system.get("switch")
        if not word:
            add("switch", "no switch in the plan")
        else:
            # A folder has one file for every system, so that several can be written at the same time.
            files = sorted(path.rglob("*.cs")) if path.is_dir() else [path] if path.is_file() else []
            if not any(re.search(r"\b" + re.escape(word) + r"\b", read(file).decode("utf-8-sig", errors="replace")) for file in files):
                add("switch", f"{word} is not chosen in the switch file", file=plan.data["switchFile"])
    return problems


def ownership(plan):
    """Files and messages that more than one system claims."""
    problems, files = [], {}
    for name in plan.systems:
        for relative in plan.code(name):
            if relative in files:
                problems.append(dict(kind="ownership", system=name, found=f"file also belongs to {files[relative]}", file=relative))
            files[relative] = name
    messages = {}
    for name, system in plan.systems.items():
        for message in system.get("messages", []):
            if message in messages:
                problems.append(dict(kind="ownership", system=name, found=f"message {message} also belongs to {messages[message]}"))
            messages[message] = name
    return problems


def check(plan_path, only=(), report_path=None):
    plan = Plan(plan_path)
    names = list(dict.fromkeys(only)) or [name for name, system in plan.systems.items() if system.get("code")]
    problems = ownership(plan)
    for name in names:
        problems += [dict(row, system=name) for row in system_problems(plan, name)]
    # Without a system to look at nothing was proved.
    status = "failed" if problems else "passed" if names else "not_checked"
    result = dict(contract=CHECK, status=status, plan=str(plan.path), systems=names, problems=len(problems), findings=problems[:200])
    if report_path:
        path = plan.path.parent / report_path
        write_json(path, dict(result, findings=problems))
        result["report"] = str(path)
    return result
