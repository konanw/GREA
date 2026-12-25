"""An acceptance chain with real processes: the example from merge to report, and what it does when something goes wrong."""

import importlib.util
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

import pytest
from jsonschema import Draft202012Validator

from grea.common import package_root
from grea.contracts.flow import DOCUMENT
from grea.features.workflow import acceptance, background, flow_runner
from grea.host import load, processes

from development.test_merge_gate import commit, git
from .test_to_project import cli

EXAMPLE = package_root() / "examples/acceptance-chain/create.py"
posix = pytest.mark.skipif(os.name == "nt", reason="A progression suite needs a macOS Player and POSIX process groups")
# The steps of a test must not wait for, or be slowed down by, Players and load of the machine it happens to run on.
SLOTS = '''
import sys
if "progression-suite" in sys.orig_argv:
    from pathlib import Path
    from grea.development import qa_progression_slots as slots
    slots.SLOT_DIRECTORY = Path(__file__).parent
    slots.PlayerSlots._roomy = lambda self: True
'''


@pytest.fixture(autouse=True)
def alone(tmp_path, monkeypatch):
    folder = tmp_path / "slots"
    folder.mkdir()
    (folder / "sitecustomize.py").write_text(SLOTS, encoding="utf-8")
    original = flow_runner.environment
    monkeypatch.setattr(flow_runner, "environment", lambda: dict(original(), PYTHONPATH=os.pathsep.join([str(folder), original()["PYTHONPATH"]])))


@pytest.fixture
def stall(tmp_path):
    """The example in a folder with a space and Chinese in its name."""
    spec = importlib.util.spec_from_file_location("acceptance_example", EXAMPLE)
    example = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(example)
    root = tmp_path / "摊位 例子"
    return root, lambda breaks=False: example.create(root, breaks)


def accept(root, *more, name="out", tree="merge", config=None):
    code, receipt = cli("workflow", "acceptance", "--project", root / tree, "--config", config or root / tree / "acceptance.json",
                        "--output", root / name, *more)
    if isinstance(receipt.get("result"), dict) and receipt["result"].get("contract") == "grea-flow-report/1":
        Draft202012Validator(DOCUMENT).validate(receipt["result"])
    return code, receipt.get("result") or receipt


def take(root, new):
    return "--take", new, "--from", root / "colleague", "--message", "Take the fans"


def states(result):
    return {row["id"]: (row["status"], row["attempts"]) for row in result["steps"] if row["id"] != "identify"}


def failed(result):
    return [(row["step"], row["id"]) for row in result["product"]["facts"]["notPassed"]]


@posix
def test_the_example_goes_from_merge_to_report(stall):
    root, create = stall
    new = create()
    code, result = accept(root, *take(root, new))
    facts = result["product"]["facts"]
    assert code == 0 and result["status"] == "ok" and result["product"]["complete"] and result["next"] is None
    assert facts["counts"] == dict(passed=8, failed=0, notRun=0, busy=0) and facts["subject"] == "Take the fans"
    head = git(root / "merge", "rev-parse", "HEAD")
    assert facts["commit"] == head == git(root / "game", "rev-parse", "next") and new in git(root / "merge", "rev-list", "HEAD").split()
    report = (root / "out/report.md").read_text(encoding="utf-8")
    assert report.startswith("# 全部通过") and head[:10] in report and facts["packageSha256"][:12] in report
    assert (root / "out/steps/07-report/attempt-1/output/report.json").is_file()
    # The table that packing wrote is still there; the next run starts from the commit again and keeps what it held.
    assert git(root / "merge", "diff", "--name-only") == "Content/prices.txt"
    (root / "merge/Content/prices.txt").write_text("fan=1\n", encoding="utf-8")
    code, result = accept(root, "--segment", "kite", name="again")
    assert code == 0 and result["product"]["facts"]["outsideSelection"] == 3 and result["product"]["facts"]["counts"]["passed"] == 5
    kept, = (root / "again/set-aside").glob("*/files/Content/prices.txt")
    assert kept.read_text(encoding="utf-8") == "fan=1\n"


@posix
def test_only_the_broken_segment_is_named(stall):
    root, create = stall
    code, result = accept(root, *take(root, create(breaks=True)))
    assert code == 1 and result["status"] == "partial" and not result["product"]["complete"]
    assert failed(result) == [("accept", "drum")] and result["product"]["facts"]["counts"] == dict(passed=7, failed=1, notRun=0, busy=0)
    report = (root / "out/report.md").read_text(encoding="utf-8")
    assert "没过 accept / drum" in report and "costs 75" in report and "kite" not in report and "lantern" not in report


def until(condition, seconds=60):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if found := condition():
            return found
        time.sleep(0.05)
    raise AssertionError("waited too long")


def killed(folder, when):
    """Wait for a moment of a background run, then end every process of it at once, as a crash would."""
    until(when)
    session = background.observe(folder)[1]
    for pid in processes.group(session["pid"]):
        os.kill(pid, signal.SIGKILL)
    until(lambda: not background.observe(folder)[2] and not background.Flow.busy(folder))


@posix
def test_a_killed_run_goes_on_with_what_had_not_passed(stall, monkeypatch):
    root, create = stall
    new = create()
    monkeypatch.setenv("STALL_SECONDS", "1.2")
    code, view = accept(root, *take(root, new), "--detach")
    assert code == 0 and view["state"] == "running"
    first = root / "out/steps/06-accept/attempt-1/output/unfinished.json"
    killed(root / "out", first.is_file)
    passed = {row["id"] for row in json.loads(first.read_text(encoding="utf-8"))["cases"] if row["status"] == "passed"}
    assert 0 < len(passed) < 4
    monkeypatch.setenv("STALL_SECONDS", "0")
    code, receipt = cli("workflow", "run-resume", "--run", root / "out")
    result = receipt["result"]
    assert code == 0 and states(result) == dict(merge=("ok", 1), content=("ok", 1), package=("ok", 1), unit=("ok", 1), accept=("ok", 2), report=("ok", 1))
    rows = json.loads((root / "out/steps/06-accept/attempt-2/output/results.json").read_text(encoding="utf-8"))["cases"]
    assert {row["id"] for row in rows if row["source"]["kind"] == "baseline"} == passed and len(rows) == 4
    assert result["product"]["facts"]["counts"]["passed"] == 8


@posix
def test_a_suite_that_was_told_to_stop_is_no_failure(stall, monkeypatch):
    """Only the run itself is killed; its suite goes on, is stopped by run-stop and still writes a result."""
    root, create = stall
    new = create()
    monkeypatch.setenv("STALL_SECONDS", "10")  # Two of four run at a time: the rest is still at it when run-stop comes.
    accept(root, *take(root, new), "--detach")
    first = root / "out/steps/06-accept/attempt-1/output/unfinished.json"
    until(first.is_file)
    session = background.observe(root / "out")[1]
    os.kill(session["pid"], signal.SIGKILL)
    until(lambda: not background.observe(root / "out")[2])
    code, receipt = cli("workflow", "run-resume", "--run", root / "out")
    assert code == 2 and "run-stop" in receipt["diagnostics"]
    code, receipt = cli("workflow", "run-stop", "--run", root / "out")
    assert code == 0 and receipt["result"]["next"][2] == "run-resume"
    rows = json.loads(first.with_name("results.json").read_text(encoding="utf-8"))["cases"]
    assert {row["status"] for row in rows} == {"passed", "error"}
    monkeypatch.setenv("STALL_SECONDS", "0")
    code, receipt = cli("workflow", "run-resume", "--run", root / "out")
    result = receipt["result"]
    assert code == 0 and states(result)["accept"] == ("ok", 2) and result["product"]["facts"]["counts"]["passed"] == 8
    rows = json.loads((root / "out/steps/06-accept/attempt-2/output/results.json").read_text(encoding="utf-8"))["cases"]
    assert 0 < sum(row["source"]["kind"] == "baseline" for row in rows) < 4


# -- command steps, on every system ------------------------------------------------------------------------------


@pytest.fixture
def tree(tmp_path):
    folder = tmp_path / "work"
    folder.mkdir()
    git(folder, "init", "-q", "-b", "work")
    git(folder, "config", "user.name", "t")
    git(folder, "config", "user.email", "t@example.invalid")
    git(folder, "config", "core.autocrlf", "false")
    (folder / ".gitignore").write_text("/made/\n", encoding="utf-8")
    (folder / "table.txt").write_text("old\n", encoding="utf-8")
    commit(folder, "a.txt", "a\n")
    return folder


def python(ident, code, **more):
    return dict(id=ident, command=[sys.executable, "-c", code], **more)


def chain(tree, *steps, **more):
    path = tree.parent / "chain.json"
    path.write_text(json.dumps(dict(contract="grea-acceptance-chain/1", steps=list(steps), **more)), encoding="utf-8")
    return path


def go(tree, *more, name="out"):
    return accept(tree.parent, *more, name=name, tree="work", config=tree.parent / "chain.json")


def resume(tree, *more, name="out"):
    code, receipt = cli("workflow", "run-resume", "--run", tree.parent / name, *more)
    return code, receipt["result"]


def test_a_failed_step_stops_the_chain_and_what_did_not_run_is_said(tree):
    chain(tree, python("one", "print('fine')"), python("two", "print('error CS1002'); print('done')", mustNotSay=["error CS"]), python("three", "print(3)"))
    code, result = go(tree)
    assert code == 2 and states(result) == dict(one=("ok", 1), two=("error", 1), three=("planned", 0))
    assert failed(result) == [("two", "")] and result["product"]["facts"]["stepsNotRun"] == ["three"]
    assert "said: error CS1002" in result["reason"]["message"] and "error CS1002" in result["reason"]["details"]
    assert "没跑的步骤：three" in (tree.parent / "out/report.md").read_text(encoding="utf-8")


def test_after_a_fix_everything_runs_for_the_new_commit(tree):
    chain(tree, python("one", "print('fine')"), python("two", "raise SystemExit(open('a.txt').read() != 'fixed\\n')"))
    assert go(tree)[0] == 2
    commit(tree, "a.txt", "fixed\n")
    code, result = resume(tree)
    assert code == 0 and states(result) == dict(one=("ok", 2), two=("ok", 2))
    assert result["product"]["facts"]["commit"] == git(tree, "rev-parse", "HEAD")


def test_go_on_runs_the_rest_but_does_not_pass(tree):
    chain(tree, python("one", "raise SystemExit(1)", onFailure="go-on"), python("two", "print(2)"))
    code, result = go(tree)
    assert code == 1 and states(result) == dict(one=("partial", 1), two=("ok", 1)) and failed(result) == [("one", "")]


def test_the_working_tree_stays_the_commit(tree):
    write = "open('table.txt', 'w').write('new'); open('extra.txt', 'w').write('x')"
    chain(tree, python("one", write), generated=["table.txt"])
    code, result = go(tree)
    assert code == 2 and result["reason"]["code"] == "TREE_CHANGED" and result["reason"]["details"] == ["extra.txt"]
    chain(tree, python("one", write), generated=["table.txt"])
    code, result = go(tree, name="second")
    assert code == 3 and result["reason"]["code"] == "TREE_DIRTY" and "extra.txt" in result["reason"]["message"]
    assert result["next"][:3] == ["grea", "workflow", "run-resume"]
    (tree / "extra.txt").unlink()
    chain(tree, python("one", write), generated=["table.txt", "extra.txt"])
    assert go(tree, name="third")[0] == 0


def test_a_step_that_moves_the_commit_does_not_count(tree):
    chain(tree, python("one", "import subprocess; subprocess.run(['git', 'commit', '-q', '--allow-empty', '-m', 'x'], check=True)"))
    code, result = go(tree)
    assert code == 2 and result["reason"]["code"] == "COMMIT_CHANGED"


def test_generated_files_are_as_the_step_before_left_them(tree):
    """The interrupted second step had already spoilt the table of the first one."""
    spoil = "import os; seen = open('table.txt').read(); open('table.txt', 'w').write('spoilt'); raise SystemExit(seen != 'packed' or not os.path.exists('../go'))"
    chain(tree, python("pack", "open('table.txt', 'w').write('packed')"), python("use", spoil), generated=["*.txt"])
    assert go(tree)[0] == 2 and (tree / "table.txt").read_text() == "spoilt"
    (tree.parent / "go").touch()
    code, result = resume(tree)
    assert code == 0 and states(result) == dict(pack=("ok", 1), use=("ok", 2))


@posix
def test_a_command_that_outlived_its_run_is_ended_first(tree):
    chain(tree, python("long", "import os, pathlib, time\nif not pathlib.Path('../go').exists():\n    pathlib.Path('../pid.txt').write_text(str(os.getpid()))\n    time.sleep(600)"))
    code, view = go(tree, "--detach")
    assert code == 0
    pid = tree.parent / "pid.txt"
    killed(tree.parent / "out", lambda: pid.is_file() and pid.read_text())
    number = int(pid.read_text())
    assert processes.started(number)
    (tree.parent / "go").touch()
    code, result = resume(tree)
    assert code == 0 and states(result) == dict(long=("ok", 2)) and processes.started(number) is None


@posix
def test_a_second_run_waits_for_the_first(tree):
    chain(tree, python("long", "import pathlib, time\nwhile not pathlib.Path('../go').exists(): time.sleep(0.05)"))
    first = go(tree, "--detach")[1]
    second = go(tree, "--detach", name="second")[1]
    assert first["state"] == second["state"] == "running" and second["step"] is None
    time.sleep(1.5)
    assert background.status(tree.parent / "second")["steps"][1]["status"] == "planned"
    third = go(tree, "--detach", name="third")[1]
    assert third["state"] == "running" and background.halt(tree.parent / "third")["state"] == "interrupted"  # Stopped while it waits.
    (tree.parent / "go").touch()
    for name in ("out", "second"):
        until(lambda name=name: background.status(tree.parent / name)["state"] == "ok")
    ended = json.loads((tree.parent / "out/state.json").read_text())["steps"]["long"]
    begun = json.loads((tree.parent / "second/state.json").read_text())["steps"]["long"]
    assert begun["startedUtc"] >= ended["startedUtc"]


SHOWN = r"(?P<id>[\w-]+)(?: (?P<text>.*))?$"
LINES = dict(passed="^PASS " + SHOWN, failed="^FAIL " + SHOWN)


def test_segments_of_a_command(tree):
    script = ("import sys\nfor name in sys.argv[1:] or ['duel', 'shop', 'raid']:\n"
              "    print('FAIL', name, 'boss still alive') if name == 'raid' else print('PASS', name)")
    step = python("play", script, results=LINES, segments=["duel", "shop", "raid"])
    step["command"].append("{segments}")
    chain(tree, step)
    code, result = go(tree)
    assert code == 2 and failed(result) == [("play", "raid")] and result["product"]["facts"]["notPassed"][0]["text"] == "boss still alive"
    assert go(tree, "--segment", "duel", name="one")[0] == 0
    code, result = go(tree, "--segment", "play=lost", name="none")
    assert code == 2 and "ACCEPTANCE_SEGMENT" in json.dumps(result)
    # A segment without a result has not passed, even when the command ends well.
    chain(tree, {**step, "segments": ["duel", "shop", "parade"], "command": [sys.executable, "-c", "print('PASS duel'); print('PASS shop')", "{segments}"]})
    code, result = go(tree, name="missing")
    assert code == 2 and [row["id"] for row in result["product"]["facts"]["notRun"]] == ["parade"] and "parade" in result["reason"]["message"]


@posix
def test_a_killed_command_repeats_only_the_segments_that_had_not_passed(tree):
    script = ("import pathlib, sys, time\nfor name in sys.argv[1:] or ['duel', 'shop', 'raid']:\n"
              "    if name == 'shop' and not pathlib.Path('../go').exists(): pathlib.Path('../here').touch(); time.sleep(600)\n"
              "    print('PASS', name, flush=True)")
    step = python("play", script, results=LINES, segments=["duel", "shop", "raid"])
    step["command"].append("{segments}")
    chain(tree, step)
    assert go(tree, "--detach")[0] == 0
    killed(tree.parent / "out", (tree.parent / "here").is_file)
    (tree.parent / "go").touch()
    code, result = resume(tree)
    assert code == 0 and result["product"]["facts"]["counts"]["passed"] == 3
    done = json.loads((tree.parent / "out/steps/02-play/attempt-2/output/step.json").read_text(encoding="utf-8"))
    assert done["segments"] == ["shop", "raid"]
    # Asked for by name, the step is repeated as a whole.
    code, result = resume(tree, "--from", "play")
    done = json.loads((tree.parent / "out/steps/02-play/attempt-3/output/step.json").read_text(encoding="utf-8"))
    assert code == 0 and done["segments"] == ["duel", "shop", "raid"] and states(result) == dict(play=("ok", 3))


JUNIT = "import os; os.makedirs('made', exist_ok=True); open('made/t.xml', 'w').write({!r})"


@pytest.mark.parametrize("kind, body, passed, bad, silent, said", [
    ("junit", "<testsuite><testcase classname='A' name='x'/><testcase name='y'><failure message='3 is not 4'/></testcase></testsuite>", 1, ["y"], [], "1 tests failed"),
    ("junit", "<testsuite><testcase name='x'><skipped message='later'/></testcase></testsuite>", 0, [], ["x"], "not a single test ran"),
    ("junit", "<testsuite></testsuite>", 0, [], [], "not a single test ran"),
    ("junit", "<testsuite>", 0, [], [], "unreadable test result"),
    ("junit", "<!DOCTYPE a><testsuite/>", 0, [], [], "unreadable test result"),
    ("nunit", "<test-run><test-case fullname='A.x' result='Passed'/><test-case fullname='A.y' result='Failed'><failure><message>no\nluck</message></failure>"
              "</test-case><test-case fullname='A.z' result='Skipped'/></test-run>", 1, ["A.y"], ["A.z"], "1 tests failed"),
])
def test_results_of_single_tests(tree, kind, body, passed, bad, silent, said):
    chain(tree, python("unit", JUNIT.format(body), results={kind: "made/t.xml"}))
    code, result = go(tree)
    facts = result["product"]["facts"]
    assert code == 2 and facts["counts"]["passed"] == passed and [row["id"] for row in facts["notPassed"] if row["id"]] == bad
    assert [row["id"] for row in facts["notRun"]] == silent and said in result["reason"]["message"]


def test_an_old_result_or_a_missing_package_is_no_proof(tree):
    (tree / "made").mkdir()
    old = tree / "made/t.xml"
    old.write_text("<testsuite><testcase name='x'/></testsuite>")
    os.utime(old, (1, 1))
    chain(tree, python("unit", "pass", results=dict(junit="made/t.xml")))
    code, result = go(tree)
    assert code == 2 and "from an earlier run" in result["reason"]["message"]
    chain(tree, python("package", "pass", product="made/Game.app"))
    code, result = go(tree, name="second")
    assert code == 2 and "did not make made/Game.app" in result["reason"]["message"]
    # The command ended well without touching the package: allowed, but said.
    chain(tree, python("package", "pass", product="made/t.xml"), python("use", "import sys; assert sys.argv[1].endswith('t.xml')"))
    document = json.loads((tree.parent / "chain.json").read_text())
    document["steps"][1]["command"].append("{product}")
    (tree.parent / "chain.json").write_text(json.dumps(document))
    code, result = go(tree, name="third")
    assert code == 0 and [row["code"] for row in result["followUps"]] == ["PRODUCT_OLD"]
    document["steps"][1]["command"][2] = "import sys; open(sys.argv[1], 'a').write('.')"
    (tree.parent / "chain.json").write_text(json.dumps(document))
    code, result = go(tree, name="fourth")
    assert code == 0 and [row["code"] for row in result["followUps"]] == ["PRODUCT_OLD", "PRODUCT_TOUCHED"]
    old.write_text("changed")  # The package of a finished step was replaced: the step has to run again.
    code, result = resume(tree, name="third")
    assert states(result) == dict(package=("ok", 2), use=("ok", 2))


def test_a_conflict_waits_for_a_person(tree):
    git(tree, "branch", "next")
    git(tree, "checkout", "-q", "-b", "other")
    theirs = commit(tree, "a.txt", "theirs\n")
    git(tree, "checkout", "-q", "work")
    commit(tree, "a.txt", "ours\n")
    (tree.parent / "gate.json").write_text(json.dumps(dict(contract="grea-merge-gate/1", branch="next", checks=[dict(id="fine", command=[sys.executable, "-c", "pass"])])))
    chain(tree, dict(id="merge", mergeGate=str(tree.parent / "gate.json"), advance=True), python("one", "print(1)"))
    code, result = go(tree, "--take", theirs, "--message", "take it")
    assert code == 3 and result["reason"]["code"] == "MERGE_CONFLICT" and result["reason"]["details"] == ["a.txt"]
    (tree / "a.txt").write_text("both\n")
    assert resume(tree)[1]["reason"]["code"] == "TREE_DIRTY"
    git(tree, "commit", "-qam", "take it")
    code, result = resume(tree)
    assert code == 0 and states(result)["one"] == ("ok", 1) and git(tree, "rev-parse", "next") == git(tree, "rev-parse", "HEAD")


@pytest.mark.parametrize("change, said", [
    (dict(steps=[dict(id="a", command=["x"], suite="s.json")]), "exactly one of"),
    (dict(steps=[dict(id="a", command=[])]), "steps.0.command"),
    (dict(steps=[dict(id="report", command=["x"])]), "steps.0.id"),
    (dict(steps=[dict(id="a", command=["x"]), dict(id="A", command=["x"])]), "Duplicate id"),
    (dict(steps=[dict(id="a", command=["x"], product="../x")]), "below the working tree"),
    (dict(steps=[dict(id="a", command=["x", "{product}"])]), "earlier step with a product"),
    (dict(steps=[dict(id="a", command=["x"], segments=["b"])]), "{segments}"),
    (dict(steps=[dict(id="a", command=["x"], results=dict(passed="PASS", failed="(?P<id>x)"))]), "name the test with a group"),
    (dict(steps=[dict(id="a", command=["x"], results=dict(passed="(", failed="(?P<id>x)"))]), "results.passed"),
])
def test_settings_are_checked_before_anything_runs(tree, change, said):
    chain(tree)
    document = json.loads((tree.parent / "chain.json").read_text())
    (tree.parent / "chain.json").write_text(json.dumps({**document, **change}))
    code, receipt = cli("workflow", "acceptance", "--project", tree, "--config", tree.parent / "chain.json", "--output", tree.parent / "out")
    assert code == 2 and "ACCEPTANCE_CONFIG" in receipt["diagnostics"] and said in receipt["diagnostics"] and not (tree.parent / "out").exists()


def test_places_and_options_are_checked(tree):
    chain(tree, python("one", "print(1)"))
    for more, said in ((("--take", "abc", "--message", "x"), "mergeGate"), (("--from", "x"), "--take"), (("--segment", "x"), "ACCEPTANCE_SEGMENT")):
        code, receipt = cli("workflow", "acceptance", "--project", tree, "--config", tree.parent / "chain.json", "--output", tree.parent / "out", *more)
        assert code == 2 and said in receipt["diagnostics"]
    code, receipt = cli("workflow", "acceptance", "--project", tree, "--config", tree.parent / "chain.json", "--output", tree / "out")
    assert code == 2 and "FLOW_OUTPUT_OVERLAP" in receipt["diagnostics"]
    code, result = go(tree, "--dry-run")
    assert code == 0 and [row["id"] for row in result["steps"]] == ["one"] and not (tree.parent / "out").exists()


def test_one_step_by_itself(tree):
    config = chain(tree, python("one", "print('PASS a')", results=LINES))
    code, receipt = cli("workflow", "acceptance-step", "--project", tree, "--config", config, "--step", "one", "--output", tree.parent / "alone")
    assert code == 0 and receipt["result"]["data"]["items"]["passed"] == [dict(id="a", text="")]
    code, receipt = cli("workflow", "acceptance-step", "--project", tree, "--config", config, "--step", "two", "--output", tree.parent / "b")
    assert code != 0 and "ACCEPTANCE_STEP" in json.dumps(receipt)


# -- a busy machine ----------------------------------------------------------------------------------------------


@pytest.fixture
def machine(monkeypatch):
    """The load average as this test sets it: a number, or a function that is asked every time."""
    state = dict(load=1.0)
    monkeypatch.setattr(load, "now", lambda: state["load"]() if callable(state["load"]) else state["load"])
    monkeypatch.setattr(load, "SECONDS", 0.05)
    monkeypatch.setattr(acceptance, "POLL_SECONDS", 0.02)
    return state


def busy_while(state, path):
    """Busy until the first attempt has written ``path``, calm for the rerun."""
    state["load"] = lambda: 1.0 if path.exists() and time.time() - path.stat().st_mtime > 0.4 else 40.0


WAITS = dict(maxLoad=25, waitMinutes=0, rerunWaitMinutes=1)
RAID = ("import os, pathlib, sys\ntried = pathlib.Path('../tried')\nfirst = not tried.exists()\nif first: tried.touch()\n"
        "print('ran', sys.argv[1:], os.environ.get('ONE'))\n"
        "for name in sys.argv[1:] or ['duel', 'shop', 'raid']:\n"
        "    print('FAIL' if name == 'shop' or name == 'raid' and first else 'PASS', name)")


def raid(**more):
    step = python("play", RAID, results=LINES, segments=["duel", "shop", "raid"], busyEnv=dict(ONE="1"), **more)
    step["command"].append("{segments}")
    return step


def test_what_failed_on_a_busy_machine_is_repeated_once_and_both_are_told(tree, machine):
    busy_while(machine, tree.parent / "tried")
    chain(tree, raid(), machine=WAITS)
    code, result = go(tree)
    facts = result["product"]["facts"]
    assert code == 2 and states(result) == dict(play=("error", 2)) and facts["counts"] == dict(passed=2, failed=1, notRun=0, busy=0)
    assert {(row["id"], row["again"]) for row in facts["busy"]} == {("shop", "failed"), ("raid", "passed")}
    assert all(row["places"] == ["steps/02-play/attempt-1", "steps/02-play/attempt-2"] and row["load"]["peak"] == 40 for row in facts["busy"])
    logs = [(tree.parent / f"out/steps/02-play/attempt-{number}/output/play.log").read_text().splitlines()[0] for number in (1, 2)]
    assert logs == ["ran [] 1", "ran ['raid', 'shop'] 1"] or logs == ["ran [] 1", "ran ['shop', 'raid'] 1"]
    report = (tree.parent / "out/report.md").read_text(encoding="utf-8")
    assert "没过 play / shop" in report and "忙时没过，重跑过了 play / raid" in report and "| 重跑还是没过 |" in report
    assert facts["machine"]["load"]["peak"] == 40 and facts["machine"]["limit"] == 25 and "最高 40" in report


def test_a_machine_that_stays_busy_leaves_the_question_open(tree, machine):
    machine["load"] = 40.0
    chain(tree, raid(onFailure="go-on"), python("next", "print(1)"), machine=dict(WAITS, rerunWaitMinutes=0))
    code, result = go(tree)
    facts = result["product"]["facts"]
    assert code == 1 and states(result) == dict(play=("partial", 1), next=("ok", 1)) and facts["counts"]["failed"] == 0 and facts["counts"]["busy"] == 2
    assert {row["again"] for row in facts["busy"]} == {None} and result["next"][2] == "run-resume"
    assert "忙时没过，还没有重跑 play / raid" in (tree.parent / "out/report.md").read_text(encoding="utf-8")
    machine["load"] = 1.0
    code, result = resume(tree)  # Repeats only those two.
    facts = result["product"]["facts"]
    assert code == 1 and states(result)["play"] == ("partial", 2) and failed(result) == [("play", "shop")] and facts["counts"]["busy"] == 0
    assert {(row["id"], row["again"]) for row in facts["busy"]} == {("shop", "failed"), ("raid", "passed")}


def test_a_step_as_a_whole_is_repeated_too(tree, machine):
    busy_while(machine, tree.parent / "tried")
    chain(tree, python("one", "import pathlib; p = pathlib.Path('../tried'); done = p.exists(); done or p.touch(); raise SystemExit(not done)"), machine=WAITS)
    code, result = go(tree)
    row, = result["product"]["facts"]["busy"]
    assert code == 0 and states(result) == dict(one=("ok", 2)) and (row["id"], row["again"]) == ("", "passed") and "exit code 1" in row["text"]


def test_a_failure_on_a_calm_machine_is_a_failure(tree, machine):
    chain(tree, raid(), machine=WAITS)
    code, result = go(tree)
    facts = result["product"]["facts"]
    assert code == 2 and states(result) == dict(play=("error", 1)) and facts["counts"]["failed"] == 2 and facts["busy"] == []
    log = (tree.parent / "out/steps/02-play/attempt-1/output/play.log").read_text()
    assert log.startswith("ran [] None")
    # Without a limit in the settings nobody can say what busy means; the load is only written down.
    machine["load"] = 40.0
    (tree.parent / "tried").unlink()
    chain(tree, raid())
    code, result = go(tree, name="second")
    facts = result["product"]["facts"]
    assert facts["counts"]["failed"] == 2 and facts["busy"] == [] and facts["machine"]["load"]["mean"] == 40 and facts["machine"]["limit"] is None


def test_it_waits_for_a_calm_machine_or_stops_for_a_person(tree, machine):
    begun = time.monotonic()
    machine["load"] = lambda: 40.0 if time.monotonic() < begun + 1 else 3.0
    chain(tree, python("one", "print(1)"), machine=dict(maxLoad=25, waitMinutes=1))
    code, result = go(tree)
    assert code == 0 and time.monotonic() > begun + 1 and result["product"]["facts"]["machine"]["load"]["peak"] == 3
    machine["load"] = 40.0
    chain(tree, python("one", "print(1)"), machine=dict(maxLoad=25, waitMinutes=0, whenBusy="stop"))
    code, result = go(tree, name="second")
    assert code == 3 and result["reason"]["code"] == "MACHINE_BUSY" and states(result) == dict(one=("blocked", 0))
    machine["load"] = 1.0
    assert resume(tree, name="second")[0] == 0


def test_stopping_while_it_waits_for_the_rerun_keeps_the_question_open(tree, machine, monkeypatch):
    machine["load"] = 40.0
    chain(tree, raid(onFailure="go-on"), python("next", "print(1)"), machine=WAITS)
    monkeypatch.setattr(acceptance.Acceptance, "stopping", lambda flow: flow.record("play").get("outputs", {}).get("busy", 0) > 0)
    code, result = go(tree)
    assert code == 2 and states(result) == dict(play=("interrupted", 1), next=("planned", 0)) and result["reason"]["code"] == "STOPPED"
    monkeypatch.undo()
    monkeypatch.setattr(load, "now", lambda: 1.0)
    code, result = resume(tree)
    assert states(result) == dict(play=("partial", 2), next=("ok", 1)) and failed(result) == [("play", "shop")]


def test_a_system_without_a_load_average_does_not_wait(tree, machine):
    machine["load"] = None
    chain(tree, python("one", "print(1)"), machine=dict(maxLoad=25))
    code, result = go(tree)
    assert code == 0 and result["product"]["facts"]["machine"]["load"] is None
    assert "读不到机器负载" in (tree.parent / "out/report.md").read_text(encoding="utf-8")


@posix
def test_segments_of_a_suite_that_failed_on_a_busy_machine(stall, machine):
    root, create = stall
    new = create(breaks=True)
    config = json.loads((root / "merge/acceptance.json").read_text(encoding="utf-8"))
    (root / "chain.json").write_text(json.dumps(dict(config, machine=WAITS)), encoding="utf-8")
    busy_while(machine, root / "out/steps/06-accept/attempt-1/output/results.json")
    code, result = accept(root, *take(root, new), config=root / "chain.json")
    facts = result["product"]["facts"]
    assert code == 1 and states(result)["accept"] == ("partial", 2) and failed(result) == [("accept", "drum")]
    assert [(row["id"], row["again"]) for row in facts["busy"]] == [("drum", "failed")] and facts["counts"]["passed"] == 7
    command = next(row["command"] for row in result["steps"] if row["id"] == "accept")
    assert command[command.index("--workers") + 1] == "1" and command[-2:] == ["--only", "drum"]


# -- since the last time -----------------------------------------------------------------------------------------


def test_it_says_what_is_newly_broken(tree):
    chain(tree, python("play", "print(open('a.txt').read())", results=LINES))

    def round_(name, text, *more):
        commit(tree, "a.txt", text)
        return go(tree, *more, name=name)[1]["product"]["facts"]["comparison"]

    assert round_("r1", "PASS duel\nPASS shop\nFAIL raid x\nPASS lost\n") is None
    found = round_("r2", "PASS duel\nFAIL shop no coins\nPASS raid\nPASS fresh\n")
    ids = {kind: [row["id"] for row in found[kind]] for kind in ("broken", "still", "fixed", "added", "gone")}
    assert ids == dict(broken=["shop"], still=[], fixed=["raid"], added=["fresh"], gone=["lost"])
    report = (tree.parent / "r2/report.md").read_text(encoding="utf-8")
    assert "没过 play / shop（新坏，r1 里是过的）：no coins" in report and "修好 play / raid" in report and "上一轮有、这次没有 1 条：play / lost" in report
    # The third run did not get to shop. The fourth compares every test with the last time it ran.
    round_("r3", "PASS duel\n")
    found = round_("r4", "FAIL duel\nFAIL shop still\n")
    assert [row["id"] for row in found["broken"]] == ["duel"] and [row["id"] for row in found["still"]] == ["shop"]
    assert Path(found["still"][0]["run"]).name == "r2"
    found = round_("r5", "FAIL duel\n", "--previous", tree.parent / "r1")
    assert [row["id"] for row in found["broken"]] == ["duel"] and len(found["runs"]) == 1
    assert round_("r6", "FAIL duel \n", "--previous", "none") is None
    code, receipt = cli("workflow", "acceptance", "--project", tree, "--config", tree.parent / "chain.json", "--output", tree.parent / "r7", "--previous", tree)
    assert code == 2 and "ACCEPTANCE_PREVIOUS" in receipt["diagnostics"]


def test_a_failure_on_a_busy_machine_does_not_hide_what_is_newly_broken(tree, machine):
    chain(tree, python("play", "print(open('a.txt').read())", results=LINES), machine=dict(maxLoad=25, waitMinutes=0, rerunWaitMinutes=0))

    def round_(name, text, load):
        machine["load"] = load
        commit(tree, "a.txt", text)
        return go(tree, name=name)[1]["product"]["facts"]

    round_("r1", "PASS duel\nPASS shop\n", 1.0)
    assert [row["id"] for row in round_("r2", "PASS duel\nFAIL shop slow\n", 40.0)["busy"]] == ["shop"]
    found = round_("r3", "PASS duel\nFAIL shop no coins\n", 1.0)["comparison"]
    assert [(row["id"], Path(row["run"]).name) for row in found["broken"]] == [("shop", "r1")]


def test_a_step_without_tests_can_be_newly_broken(tree):
    chain(tree, python("build", "raise SystemExit(open('a.txt').read() != 'good')"))
    commit(tree, "a.txt", "good")
    assert go(tree, name="r1")[0] == 0
    commit(tree, "a.txt", "bad")
    result = go(tree, name="r2")[1]
    assert [(row["step"], row["id"]) for row in result["product"]["facts"]["comparison"]["broken"]] == [("build", "")]
    assert "没过 build（新坏，r1 里是过的）" in (tree.parent / "r2/report.md").read_text(encoding="utf-8")


@posix
def test_the_joined_report_compares_with_the_run_before(stall):
    root, create = stall
    new = create()
    assert accept(root, *take(root, new), name="r1")[0] == 0
    assert accept(root, name="r2")[0] == 0
    report = json.loads((root / "r2/steps/07-report/attempt-1/output/report.json").read_text(encoding="utf-8"))
    assert report["comparison"]["broken"] == [] and report["comparison"]["added"] == []


@posix
def test_the_example_can_be_broken_in_the_same_tree(stall):
    root, create = stall
    assert accept(root, *take(root, create()), name="r1")[0] == 0
    (root / "merge/notes.txt").write_text("x", encoding="utf-8")
    code, result = accept(root, name="r2")
    assert code == 3 and result["product"]["facts"]["comparison"] is None  # Nothing ran, so there is nothing to compare,
    (root / "merge/notes.txt").unlink()
    code, result = accept(root, *take(root, create(breaks=True)), name="r3")
    compared = result["product"]["facts"]["comparison"]
    assert code == 1 and [(row["step"], row["id"]) for row in compared["broken"]] == [("accept", "drum")]
    assert [Path(row["run"]).name for row in compared["runs"]] == ["r1"]  # and later runs look past it.
    # Mended and committed in the working tree, the same run starts again for the new commit.
    prices = root / "merge/Rules/prices.json"
    prices.write_text(prices.read_text(encoding="utf-8").replace('"drum": 75', '"drum": 45'), encoding="utf-8", newline="\n")
    git(root / "merge", "commit", "-qm", "Price the drum as before", "Rules/prices.json")
    code, receipt = cli("workflow", "run-resume", "--run", root / "r3")
    assert code == 0 and git(root / "game", "log", "-1", "--format=%s", "next") == "Price the drum as before"
