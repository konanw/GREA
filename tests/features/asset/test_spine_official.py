"""Batch, isolation and resume behaviour of ``asset spine-upgrade-official`` with a fake editor."""
import contextlib
import io
import json
import stat
import sys
from pathlib import Path

import pytest

from path_support import python_fixture_call
from grea.features.asset import spine_official

from grea.commands.interface import route
from grea.features.asset.spine_official import discover

FAKE_EDITOR = '''#!{python}
import json, os, sys
args = sys.argv[1:]
version = args[args.index("-u") + 1]
source = args[args.index("-i") + 1]
target = args[args.index("-o") + 1]
with open(os.environ["FAKE_SPINE_LOG"], "a") as log:
    log.write(json.dumps(dict(cwd=os.getcwd(), args=args, entries=sorted(os.listdir(os.getcwd())))) + "\\n")
if "FAIL_ON" in os.environ and os.environ["FAIL_ON"] in source:
    sys.exit(3)
if "-r" in args:
    assert source.endswith(".skel"), source
    open(target, "w").write(json.dumps(dict(importedWith=version, data=open(source, "rb").read().hex())))
else:
    kind = args[args.index("-e") + 1]
    assert not os.path.exists(kind), "export kind must not name a directory in the working directory"
    name = os.path.basename(source)[:-len(".spine")]
    project = json.load(open(source))
    suffix = ".json" if kind == "json" else ".skel"
    open(os.path.join(target, name + suffix), "w").write(json.dumps(dict(project, exportedWith=version, kind=kind)))
print("Complete.")
'''


def run(arguments):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(arguments)
    return code, json.loads(output.getvalue())


@pytest.fixture
def setup(tmp_path, monkeypatch):
    editor = tmp_path / "Spine"
    editor.write_text(FAKE_EDITOR.format(python=sys.executable))
    editor.chmod(editor.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setattr(spine_official.subprocess, 'Popen',
                        python_fixture_call(spine_official.subprocess.Popen, editor))
    source = tmp_path / "source"
    (source / "a" / "b").mkdir(parents=True)
    (source / "a" / "hero.skel.bytes").write_bytes(b"hero")
    (source / "a" / "b" / "fx.skel").write_bytes(b"fx")
    (source / "a" / "notes.txt").write_text("not a skeleton")
    monkeypatch.setenv("FAKE_SPINE_LOG", str(tmp_path / "calls.jsonl"))
    return editor, source, tmp_path / "out", tmp_path / "calls.jsonl"


def command(editor, source, out, *extra):
    return ["asset", "spine-upgrade-official", "--editor", str(editor), "--input", str(source), "--output", str(out),
            "--from", "3.8.99", "--to", "4.2.43", "--jobs", "2", *extra]


def test_batch_exports_every_skeleton_in_isolated_work_directories(setup):
    editor, source, out, calls = setup
    code, receipt = run(command(editor, source, out))
    assert code == 0 and receipt["status"] == "ok"
    data = receipt["result"]["data"]
    assert (data["sources"], data["attempted"], data["failed"], data["completeTotal"]) == (2, 2, 0, 2)
    hero = json.loads((out / "json" / "a" / "hero.json").read_text())
    assert (hero["importedWith"], hero["exportedWith"], hero["kind"]) == ("3.8.99", "4.2.43", "json")
    assert bytes.fromhex(hero["data"]) == b"hero"
    assert json.loads((out / "binary" / "a" / "b" / "fx.skel").read_text())["kind"] == "binary"
    rows = [json.loads(line) for line in calls.read_text().splitlines()]
    assert len(rows) == 6
    cwd = {r["cwd"] for r in rows}
    assert len(cwd) == 2 and all(Path(c).is_relative_to(out / "work") for c in cwd)
    assert not (out / "work" / "a" / "hero").exists()  # finished work directories are removed
    results = [json.loads(line) for line in (out / "results.jsonl").read_text().splitlines()]
    assert sorted(r["path"] for r in results) == ["a/b/fx.skel", "a/hero.skel.bytes"]
    assert json.loads((out / "spine-upgrade-official.json").read_text())["completeTotal"] == 2


def test_rerun_skips_finished_files_and_retries_failures(setup, monkeypatch):
    editor, source, out, calls = setup
    monkeypatch.setenv("FAIL_ON", "fx")
    code, receipt = run(command(editor, source, out, "--format", "json"))
    data = receipt["result"]["data"]
    assert receipt["status"] == "partial" and (data["failed"], data["completeTotal"]) == (1, 1)
    failure = json.loads((out / "spine-upgrade-official.json").read_text())["failures"][0]
    assert failure["path"] == "a/b/fx.skel" and failure["reason"] == "import failed"
    assert Path(failure["log"]).is_file()
    monkeypatch.delenv("FAIL_ON")
    calls.write_text("")
    code, receipt = run(command(editor, source, out, "--format", "json"))
    data = receipt["result"]["data"]
    assert (code, data["skipped"], data["attempted"], data["completeTotal"]) == (0, 1, 1, 2)
    assert all("fx" in json.loads(line)["args"][3] for line in calls.read_text().splitlines())
    (out / "json" / "a" / "hero.json").unlink()
    code, receipt = run(command(editor, source, out, "--format", "json"))
    assert receipt["result"]["data"]["attempted"] == 1


def test_list_limits_sources_and_output_must_be_outside_input(setup, tmp_path):
    editor, source, out, _ = setup
    listing = tmp_path / "list.txt"
    listing.write_text("a/hero.skel.bytes\n")
    assert [(str(d), s) for d, s, _ in discover(source, listing)] == [("a", "hero")]
    code, receipt = run(command(editor, source, source / "out"))
    assert code == 2 and "outside the input" in json.dumps(receipt)
    listing.write_text("../elsewhere.skel\n")
    with pytest.raises(ValueError):
        discover(source, listing)
