"""What `source convert` reports: a recovered Unity project is the product, open work is listed apart."""

import contextlib
import io
import json

from grea.commands.interface import route
from grea.recovery.editor import orchestration

from recovery.fixtures import fixture


def convert(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route(["source", "convert", *map(str, args)])
    receipt = json.loads(output.getvalue())
    assert receipt["exit_code"] == code
    return code, receipt["status"], receipt["result"]


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


def test_a_recovered_project_is_complete_and_the_import_is_follow_up_work(tmp_path):
    source = fixture(tmp_path / "source").parent
    code, status, result = convert("--source", source, "--target", "unity6", "--output", tmp_path / "out")
    assert (code, status) == (0, "ok")
    assert result["completed"] is True and result["status"] == "needs_action"  # Old fields keep their values.
    assert result["product"] == dict(complete=True, path=str((tmp_path / "out/UnityProject").resolve()))
    assert "reason" not in result
    assert result["followUps"][0]["code"] == "NATIVE_OBJECT_AND_IMPORT_PENDING"


def test_kept_files_without_scenes_or_prefabs_are_not_complete(tmp_path):
    config = fixture(tmp_path / "source")
    data = json.loads(config.read_bytes())
    del data["engineVersion"]  # Without a version the structured recovery is skipped.
    write(config, data)
    code, status, result = convert("--source", config.parent, "--target", "unity6", "--output", tmp_path / "out")
    assert (code, status) == (1, "partial") and result["completed"] is True
    assert not result["product"]["complete"] and result["reason"]["code"] == "SOURCE_PROFILE_REQUIRED"


def test_a_package_without_any_recovered_resource_is_not_complete(tmp_path):
    source = tmp_path / "package"
    write(source / "config.json", dict(name="main", engineVersion="2.4.15", uuids=["00000000-0000-4000-8000-000000000001"],
                                       paths={"0": ["a", 0]}, types=["cc.Texture2D"], packs={}))
    code, status, result = convert("--source", source, "--target", "unity6", "--output", tmp_path / "out")
    assert (code, status) == (1, "partial") and result["reason"]["code"] == "NOTHING_RECOVERED"


def native(tmp_path, monkeypatch, stage):
    source = fixture(tmp_path / "source").parent
    editor = tmp_path / "Unity"
    editor.write_text("not executed")
    monkeypatch.setattr(orchestration, "native_import", lambda *args: stage)
    return convert("--source", source, "--target", "unity6", "--output", tmp_path / "out",
                   "--native", "--unity-editor", editor)


def test_a_requested_import_belongs_to_the_product(tmp_path, monkeypatch):
    done = dict(processExited=True, nativeProgress=dict(status="completed_partial"), status="candidate",
                verification=dict(editor="partial", diagnostics=2), product=dict(complete=True, path="UnityProject"),
                followUps=[])
    code, status, result = native(tmp_path, monkeypatch, done)
    assert (code, status) == (0, "ok") and result["nativeExecution"]["status"] == "completed_native_stages"


def test_a_stopped_import_is_not_complete(tmp_path, monkeypatch):
    stopped = dict(processExited=True, nativeProgress=dict(status="completed"), status="partial",
                   verification=dict(editor="pass", diagnostics=0), product=dict(complete=False, path="UnityProject"))
    code, status, result = native(tmp_path, monkeypatch, stopped)
    assert (code, status) == (1, "partial") and result["nativeExecution"]["status"] == "stopped"
    assert result["reason"]["code"] == "NATIVE_IMPORT_INCOMPLETE"
