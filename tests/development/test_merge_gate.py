"""A small repository, a second one with work to take, and checks that are one-line Python programs."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import pytest

from grea.development.merge_gate import gate, run_check
from grea.kernel.errors import DevelopmentError

OKAY = [sys.executable, "-c", "print('16 of 16 build')"]


def git(folder, *words):
    done = subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", str(folder), *words], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return done.stdout.strip()


def commit(folder, name, text):
    (folder / name).write_text(text, encoding="utf-8")
    git(folder, "add", "-A")
    git(folder, "commit", "-qm", f"write {name}")
    return git(folder, "rev-parse", "HEAD")


@pytest.fixture
def places(tmp_path):
    """The tree 合并 with branch next one commit behind nothing, and a colleague's copy."""
    tree, other = tmp_path / "合并 用", tmp_path / "other"
    tree.mkdir()
    git(tree, "init", "-q", "-b", "work")
    git(tree, "config", "user.name", "t")
    git(tree, "config", "user.email", "t@example.invalid")
    commit(tree, "rules.txt", "one\n")
    git(tree, "branch", "next")
    git(tmp_path, "clone", "-q", str(tree), str(other))
    return tree, other, tmp_path


def settings(folder, *checks, **more):
    path = folder / "gate.json"
    path.write_text(json.dumps(dict(contract="grea-merge-gate/1", branch="next", checks=list(checks), **more), ensure_ascii=False), encoding="utf-8")
    return path


def test_takes_a_commit_and_moves_the_branch(places):
    tree, other, root = places
    new = commit(other, "新功能.txt", "x\n")
    result = gate(tree, settings(root, dict(id="build", command=OKAY, mustSay=["16 of 16"])), root / "out", commit=new, source=str(other), message="take it", advance=True)
    assert result["status"] == "ok" and result["advanced"] and result["commits"] == 2
    assert git(tree, "rev-parse", "next") == result["head"] == git(tree, "rev-parse", "HEAD")
    assert git(tree, "log", "-1", "--format=%s") == "take it"
    assert git(tree, "for-each-ref", "--format=%(refname)").split() == ["refs/heads/next", "refs/heads/work"]


def test_branch_stays_without_advance(places):
    tree, _, root = places
    before = git(tree, "rev-parse", "next")
    commit(tree, "a.txt", "a")
    result = gate(tree, settings(root, dict(id="build", command=OKAY)), root / "out")
    assert result["status"] == "ok" and not result["advanced"] and git(tree, "rev-parse", "next") == before


@pytest.mark.parametrize("check, reason", [
    (dict(command=[sys.executable, "-c", "print('line 7 is too long'); raise SystemExit(4)"]), "exit code 4"),
    # Many project tools print what they found and still end with 0.
    (dict(command=[sys.executable, "-c", "print('fine'); print('  failed: line 7')"], mustNotSay=["failed"]), "said: failed: line 7"),
    (dict(command=OKAY, mustSay=["^17 of 17"]), "did not say: ^17 of 17"),
    (dict(command=["no-such-program-here"]), "could not start"),
])
def test_a_failed_check_is_named_with_its_words(places, check, reason):
    tree, _, root = places
    before = git(tree, "rev-parse", "next")
    commit(tree, "a.txt", "a")
    result = gate(tree, settings(root, dict(id="good", command=OKAY), dict(id="bad", **check)), root / "out", advance=True)
    assert result["status"] == "failed" and result["passed"] == ["good"] and git(tree, "rev-parse", "next") == before
    (row,) = result["failed"]
    assert row["id"] == "bad" and row["reasons"][0].startswith(reason)
    saved = json.loads((root / "out/merge-gate.json").read_text(encoding="utf-8"))
    assert saved["failed"] == result["failed"] and not saved["advanced"]


def test_checks_run_at_once_and_a_hanging_one_is_ended(places):
    tree, _, root = places
    commit(tree, "a.txt", "a")
    wait = [sys.executable, "-c", "import time; time.sleep(1)"]
    child = [sys.executable, "-c", "import subprocess, sys; subprocess.run([sys.executable, '-c', 'import time; time.sleep(60)'])"]
    began = time.monotonic()
    result = gate(tree, settings(root, dict(id="a", command=wait), dict(id="b", command=wait), dict(id="c", command=child, timeoutSeconds=2)), root / "out")
    assert time.monotonic() - began < 30
    assert result["passed"] == ["a", "b"] and result["failed"][0]["reasons"] == ["not finished after 2 seconds"]


def test_conflict_stays_open_for_a_person(places):
    tree, other, root = places
    commit(tree, "rules.txt", "two\n")
    theirs = commit(other, "rules.txt", "three\n")
    config = settings(root, dict(id="build", command=OKAY))
    result = gate(tree, config, root / "out", commit=theirs, source=str(other), message="take it", advance=True)
    assert result["status"] == "blocked" and result["conflicts"] == ["rules.txt"]
    (tree / "rules.txt").write_text("both\n", encoding="utf-8")
    git(tree, "commit", "-qam", "take it")
    assert gate(tree, config, root / "again", advance=True)["advanced"]


def test_a_check_may_not_change_the_tree(places):
    tree, _, root = places
    commit(tree, "a.txt", "a")
    write = [sys.executable, "-c", "open('a.txt', 'w').write('b')"]
    result = gate(tree, settings(root, dict(id="sly", command=write)), root / "out", advance=True)
    assert result["failed"][0]["id"] == "working-tree" and not result["advanced"]


def test_refuses_before_anything_happens(places):
    tree, other, root = places
    config = settings(root, dict(id="build", command=OKAY))
    (tree / "left.txt").write_text("x", encoding="utf-8")
    for code, words in (("MERGE_GATE_DIRTY", {}),):
        with pytest.raises(DevelopmentError) as error:
            gate(tree, config, root / "out", **words)
        assert error.value.code == code
    (tree / "left.txt").unlink()
    with pytest.raises(DevelopmentError) as error:
        gate(tree, config, root / "out1", commit="0" * 40, message="x")
    assert error.value.code == "MERGE_GATE_COMMIT"
    git(tree, "checkout", "-q", "next")
    with pytest.raises(DevelopmentError) as error:
        gate(tree, config, root / "out2")
    assert error.value.code == "MERGE_GATE_BRANCH"


def test_branch_with_other_work_is_not_overwritten(places):
    tree, _, root = places
    git(tree, "checkout", "-q", "next")
    commit(tree, "theirs.txt", "x")
    git(tree, "checkout", "-q", "work")
    commit(tree, "ours.txt", "x")
    with pytest.raises(DevelopmentError) as error:
        gate(tree, settings(root, dict(id="build", command=OKAY)), root / "out", advance=True)
    assert error.value.code == "MERGE_GATE_BEHIND"


def test_command_line_reports_the_failed_check(places):
    tree, _, root = places
    commit(tree, "a.txt", "a")
    config = settings(root, dict(id="bad", command=[sys.executable, "-c", "raise SystemExit(1)"]))
    done = subprocess.run([sys.executable, "-m", "grea.cli", "project", "merge-gate", "--project", str(tree), "--config", str(config), "--out", str(root / "out")],
                          capture_output=True, text=True, encoding="utf-8")
    assert done.returncode == 2, done.stderr
    assert json.loads(done.stdout)["result"]["data"]["failed"][0]["id"] == "bad"
    assert Path(root / "out/logs/bad.log").is_file()


def test_files_in_the_way_are_named_in_full(places):
    tree, _, root = places
    (tree / "rules.txt").write_text("changed\n", encoding="utf-8")
    (tree / "新.txt").write_text("x", encoding="utf-8")
    with pytest.raises(DevelopmentError, match="Commit or remove these first: rules.txt, 新.txt$"):
        gate(tree, settings(root, dict(id="build", command=OKAY)), root / "out")


@pytest.mark.skipif(os.name == "nt", reason="needs a POSIX shell")
def test_a_check_gets_the_locale_of_the_caller(tmp_path, monkeypatch):
    def seen():
        run_check(dict(id="say", command=["sh", "-c", "echo [$LC_CTYPE]"]), tmp_path, tmp_path)
        return (tmp_path / "say.log").read_text().strip()

    monkeypatch.delenv("LC_ALL", raising=False)
    monkeypatch.delenv("LANG", raising=False)
    monkeypatch.setenv("LC_CTYPE", "C.UTF-8")  # as Python leaves it for its children when there was none
    assert seen() == "[]"
    monkeypatch.setenv("LANG", "zh_CN.UTF-8")
    assert seen() == "[C.UTF-8]"
