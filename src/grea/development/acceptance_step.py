"""One command of an acceptance chain, with its log, its single tests and what it made."""

from pathlib import Path
import time

from jsonschema import Draft202012Validator

from grea.contracts.acceptance import CONFIG, STEP_CONTRACT
from grea.host import processes
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

from . import acceptance_items as items
from .acceptance_tree import head, private, product as identity
from .merge_gate import git, run_check

SEGMENTS = "{segments}"
PROCESS = "grea-acceptance-process.json"
KINDS = ("mergeGate", "command", "suite")  # in the order of the schema


def configuration(path):
    document = load(read(safe(path)))
    if error := next(Draft202012Validator(CONFIG).iter_errors(document), None):
        where, told = list(error.absolute_path), error.message
        if where[:1] == ["steps"] and len(where) == 2 and isinstance(error.instance, dict):  # none of the three kinds: name what is wrong with it
            told = "Expected exactly one of mergeGate, command and suite"
            if len(kinds := [key for key in KINDS if key in error.instance]) == 1:
                kind = Draft202012Validator(CONFIG["properties"]["steps"]["items"]["oneOf"][KINDS.index(kinds[0])])
                inner = next(kind.iter_errors(error.instance))
                where, told = [*where, *inner.absolute_path], inner.message
        fail("ACCEPTANCE_CONFIG", ".".join(map(str, where)) or "$", told[:600])
    names = [row["id"].casefold() for row in document["steps"]]
    if len(names) != len(set(names)):
        fail("ACCEPTANCE_CONFIG", "steps", "Duplicate id")
    made = False
    for index, row in enumerate(document["steps"]):
        where = f"steps.{index}"
        for key in ("folder", "product", *(row.get("results") or {})):
            place = row["results"][key] if key in ("nunit", "junit") else row.get(key)
            if key in ("passed", "failed"):
                items.pattern(row["results"][key], f"{where}.results.{key}")
            elif place and (Path(place).is_absolute() or ".." in Path(place).parts):
                fail("ACCEPTANCE_CONFIG", f"{where}.{key}", "Expected a place below the working tree")
        words = [*row.get("command", ()), *row.get("env", {}).values(), *row.get("busyEnv", {}).values()]
        if any("{product}" in word for word in words) and not made:
            fail("ACCEPTANCE_CONFIG", where, "{product} needs an earlier step with a product")
        if "segments" in row and SEGMENTS not in row["command"]:
            fail("ACCEPTANCE_CONFIG", f"{where}.segments", "The command does not take them; give it the argument {segments}")
        made = made or "product" in row
    return document


def step_of(document, name):
    row = next((row for row in document["steps"] if row["id"] == name), None)
    if row is None or "command" not in row:
        fail("ACCEPTANCE_STEP", name, "Expected a step with a command: " + ", ".join(row["id"] for row in document["steps"] if "command" in row))
    return row


def run(project, config, name, output, *, segments=(), product=None, busy=False):
    """Run the step. ``segments`` limits it; every one of them has to appear in the result."""
    tree = Path(git(safe(project), "rev-parse", "--show-toplevel")).resolve()
    row = step_of(configuration(config), name)
    if busy:
        row = {**row, "env": {**row.get("env", {}), **row.get("busyEnv", {})}}
    if segments and SEGMENTS not in row["command"]:
        fail("ACCEPTANCE_SEGMENT", name, "This step always runs as a whole: its command has no {segments}")
    out = new_output(output, [tree])
    commit, wanted = head(tree), list(segments or row.get("segments", ()))
    values = {"{tree}": str(tree), "{output}": str(out), "{commit}": commit, "{product}": product or ""}
    if not product and any("{product}" in word for word in (*row["command"], *row.get("env", {}).values())):
        fail("ACCEPTANCE_STEP", name, "This step needs what an earlier one made; name it with --product")

    def filled(word):
        for mark, value in values.items():
            word = word.replace(mark, value)
        return word

    command = [part for word in row["command"] for part in (segments if word == SEGMENTS else [filled(word)])]
    env = {key: filled(value) for key, value in row.get("env", {}).items()}

    def started(pid):  # The next run in this tree ends the command when this one was killed over it.
        write_json(private(tree, PROCESS), dict(pid=pid, started=processes.started(pid)))

    since = time.time() - 2  # Some file systems keep whole seconds.
    done = run_check({"timeoutSeconds": 3600, **row, "command": command, "env": env}, tree, out, started)
    result = dict(contract=STEP_CONTRACT, id=name, commit=commit, command=command, segments=wanted, log=done["log"], seconds=done["seconds"],
                  exitCode=done.get("exitCode"), reasons=done.get("reasons", []), lastLines=done.get("lastLines", []))
    if "results" in row:
        said = Path(done["log"]).read_text(encoding="utf-8", errors="replace") if Path(done["log"]).is_file() else ""
        found, reason = items.read(row["results"], tree, said, since)
        known = {test["id"] for rows in found.values() for test in rows}
        found["notRun"] += [dict(id=ident, text="") for ident in wanted if ident not in known]
        result.update(items=found)
        if found["failed"]:
            result["reasons"].append(f"{len(found['failed'])} tests failed")
        if missing := [ident for ident in wanted if ident not in known]:
            result["reasons"].append(f"no result for: {', '.join(missing[:20])}")
        elif reason:
            result["reasons"].append(reason)
    if "product" in row:
        made = identity(tree / row["product"])
        if made is None:
            result["reasons"].append(f"did not make {row['product']}")
        else:
            result["product"] = dict(path=made["path"], sha256=made["sha256"], bytes=made["bytes"], fresh=made["writtenAt"] >= since)
    result["status"] = "failed" if result["reasons"] else "ok"
    if result["reasons"] and not result["lastLines"] and Path(result["log"]).is_file():
        said = Path(result["log"]).read_text(encoding="utf-8", errors="replace")
        result["lastLines"] = [line.rstrip() for line in said.splitlines() if line.strip()][-30:]
    write_json(out / "step.json", result)
    return dict(result, report=str(out / "step.json"))
