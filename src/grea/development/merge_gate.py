"""Take a commit into an integration working tree, run the project's own checks at once, and move a branch only when all pass.

Git reports a clean merge for work that no longer compiles, breaks a rule or fails a test. Whoever merges for several
people needs one answer, and on a failure the name of the check and its own words, not only that nothing moved."""
from concurrent.futures import ThreadPoolExecutor
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import time

from jsonschema import Draft202012Validator

from grea.contracts.merge_gate import CONFIG, CONTRACT
from grea.host.processes import signal_group
from grea.kernel.errors import fail
from grea.kernel.io import load, new_output, read, safe, write_json

TOLD = 30  # last lines of a failed check in the report
FETCHED = "refs/grea/merge-gate/"


def git(folder, *arguments, okay=(0,)):
    done = subprocess.run(["git", "-C", str(folder), *arguments], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=900)
    if done.returncode not in okay:
        fail("MERGE_GATE_GIT", " ".join(arguments[:2]), (done.stderr or done.stdout).strip()[:600] or f"exit code {done.returncode}")
    return done.stdout.strip()


def _known(folder, *arguments):
    return subprocess.run(["git", "-C", str(folder), *arguments], stdin=subprocess.DEVNULL, capture_output=True, timeout=900).returncode == 0


def configuration(path):
    document = load(read(safe(path)))
    if error := next(Draft202012Validator(CONFIG).iter_errors(document), None):
        fail("MERGE_GATE_CONFIG", ".".join(map(str, error.absolute_path)) or "$", error.message)
    names = [row["id"].casefold() for row in document["checks"]]
    if len(names) != len(set(names)):
        fail("MERGE_GATE_CONFIG", "checks", "Duplicate id")
    for index, row in enumerate(document["checks"]):
        for key in ("mustSay", "mustNotSay"):
            for pattern in row.get(key, ()):
                try:
                    re.compile(pattern)
                except re.error as error:
                    fail("MERGE_GATE_CONFIG", f"checks.{index}.{key}", f"{pattern}: {error}")
        folder = Path(row.get("folder", "."))
        if folder.is_absolute() or ".." in folder.parts:
            fail("MERGE_GATE_CONFIG", f"checks.{index}.folder", "Expected a folder below the working tree")
    return document


def _branch(tree, name):
    """Current commit of the branch that waits for the result; it must not be checked out anywhere."""
    if not _known(tree, "check-ref-format", "--branch", name) or not _known(tree, "rev-parse", "--verify", "--quiet", f"refs/heads/{name}"):
        fail("MERGE_GATE_BRANCH", name, "There is no such local branch; create it first")
    if f"branch refs/heads/{name}" in git(tree, "worktree", "list", "--porcelain").splitlines():
        fail("MERGE_GATE_BRANCH", name, "The branch is checked out in a working tree, whose files would no longer match it. Merge in a tree of its own")
    return git(tree, "rev-parse", f"refs/heads/{name}")


def take(tree, commit, source, message):
    """Merge one commit. Returns the files in conflict; the merge then stays open for a person."""
    try:
        if source:
            # A repository may refuse to hand out single commits, so fetch its branches, under names of our own.
            git(tree, "fetch", "--quiet", "--no-tags", source, f"+refs/heads/*:{FETCHED}*")
        if not _known(tree, "rev-parse", "--verify", "--quiet", f"{commit}^{{commit}}"):
            fail("MERGE_GATE_COMMIT", commit, "Git does not know this commit; name the repository that has it with --from")
        commit = git(tree, "rev-parse", f"{commit}^{{commit}}")
        if _known(tree, "merge-base", "--is-ancestor", commit, "HEAD") or _known(tree, "merge", "--no-ff", "--quiet", "-m", message, commit):
            return commit, []
        conflicts = git(tree, "diff", "--name-only", "--diff-filter=U", "-z").split("\0")[:-1]
        if not conflicts:
            fail("MERGE_GATE_GIT", commit, "Git refused the merge without naming a conflict; run it by hand to see why")
        return commit, conflicts
    finally:
        for name in git(tree, "for-each-ref", "--format=%(refname)", FETCHED).splitlines():
            git(tree, "update-ref", "-d", name)


def _end(process):
    if os.name == "nt":
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(process.pid)], capture_output=True, timeout=30)
        return
    if signal_group(process.pid, signal.SIGTERM):
        try:
            process.wait(5)
        except subprocess.TimeoutExpired:
            pass
        signal_group(process.pid, signal.SIGKILL)


def _environment():
    """The caller's environment. Python itself adds LC_CTYPE for its children when there is no locale (PEP 538), and a
    shell script may read non-ASCII text differently because of it: the check would not run as it does by hand."""
    given = dict(os.environ)
    if given.get("LC_CTYPE") in ("C.UTF-8", "C.utf8", "UTF-8") and not given.get("LC_ALL") and given.get("LANG", "") in ("", "C", "POSIX"):
        del given["LC_CTYPE"]
    return given


def run_check(row, tree, logs, started=lambda pid: None):
    """One check: its exit code, and what it had to say or must not say. ``started`` is told the process, which leads its own group."""
    folder, log = tree / row.get("folder", "."), logs / f"{row['id']}.log"
    began, limit = time.monotonic(), row.get("timeoutSeconds", 900)
    result, reasons = dict(id=row["id"], log=str(log)), []
    try:
        local = folder / row["command"][0]
        program = str(local) if "/" in row["command"][0] and local.is_file() else shutil.which(row["command"][0]) or row["command"][0]
        with log.open("wb") as stream:
            process = subprocess.Popen([program, *row["command"][1:]], cwd=folder, stdin=subprocess.DEVNULL, stdout=stream,
                                       stderr=subprocess.STDOUT, start_new_session=os.name != "nt",
                                       env={**_environment(), **row.get("env", {})})
            try:
                started(process.pid)
                result["exitCode"] = process.wait(limit)
                if process.returncode:
                    reasons.append(f"exit code {process.returncode}")
            except subprocess.TimeoutExpired:
                reasons.append(f"not finished after {limit} seconds")
            finally:
                if process.poll() is None:
                    _end(process)
                    process.wait(30)
    except OSError as error:
        reasons.append(f"could not start: {error.strerror or error}")
    said = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    if "exitCode" in result:
        reasons += [f"did not say: {pattern}" for pattern in row.get("mustSay", ()) if not re.search(pattern, said, re.M)]
        for pattern in row.get("mustNotSay", ()):
            if hit := re.search(pattern, said, re.M):
                line = said[said.rfind("\n", 0, hit.start()) + 1:].split("\n", 1)[0]
                reasons.append(f"said: {line.strip()[:300]}")
    result.update(passed=not reasons, seconds=round(time.monotonic() - began, 1))
    if reasons:
        result.update(reasons=reasons, lastLines=[line.rstrip() for line in said.splitlines() if line.strip()][-TOLD:])
    return result


def changed_files(tree):
    """Files that differ from the commit, and new ones that Git does not ignore."""
    rows = git(tree, "diff", "--name-only", "--no-renames", "-z", "HEAD") + "\0" + git(tree, "ls-files", "--others", "--exclude-standard", "-z")
    return sorted({row for row in rows.split("\0") if row})


def gate(project, config, output, *, commit=None, source=None, message=None, advance=False):
    tree = Path(git(safe(project), "rev-parse", "--show-toplevel")).resolve()
    settings = configuration(config)
    before = _branch(tree, settings["branch"])
    if dirty := changed_files(tree):
        fail("MERGE_GATE_DIRTY", str(tree), f"Commit or remove these first: {', '.join(dirty[:8])}")
    if commit and not message:
        fail("CLI_USAGE", "--message", "Say in the merge commit what was taken")
    out = new_output(output, [tree])
    result = dict(contract=CONTRACT, tree=str(tree), branch=settings["branch"], branchWas=before, advanced=False)
    if commit:
        result["taken"], conflicts = take(tree, commit, source, message)
        if conflicts:
            result.update(status="blocked", conflicts=conflicts, next="Resolve them, commit the merge, then run the gate again without --take")
            write_json(out / "merge-gate.json", result)
            return dict(result, report=str(out / "merge-gate.json"))
    head = result["head"] = git(tree, "rev-parse", "HEAD")
    if not _known(tree, "merge-base", "--is-ancestor", before, head):
        fail("MERGE_GATE_BEHIND", settings["branch"], "The branch has commits that this working tree does not have; merge the branch into the tree first")
    logs = out / "logs"
    logs.mkdir()
    with ThreadPoolExecutor(settings.get("parallel", 4)) as pool:
        rows = list(pool.map(lambda row: run_check(row, tree, logs), settings["checks"]))
    if (changed := changed_files(tree)) or git(tree, "rev-parse", "HEAD") != head:
        rows.append(dict(id="working-tree", passed=False, seconds=0, reasons=["a check changed the working tree"], lastLines=changed[:20]))
    failed = [row for row in rows if not row["passed"]]
    result.update(status="failed" if failed else "ok", commits=int(git(tree, "rev-list", "--count", f"{before}..{head}")),
                  passed=[row["id"] for row in rows if row["passed"]], failed=failed, seconds={row["id"]: row["seconds"] for row in rows})
    if advance and not failed and head != before:
        # With the old value Git refuses when somebody moved the branch meanwhile.
        git(tree, "update-ref", "-m", "grea merge-gate", f"refs/heads/{settings['branch']}", head, before)
        result["advanced"] = True
    write_json(out / "merge-gate.json", result)
    return dict(result, report=str(out / "merge-gate.json"))
