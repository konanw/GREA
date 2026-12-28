from argparse import Namespace
import json
import socket
from pathlib import Path
import plistlib
import sys

import pytest

from grea.development.ui_smoke import configuration, runtime_config, stage
from grea.development.ui_smoke_report import compare, journal, report, summarize
from grea.development.ui_smoke_run import run
from grea.kernel.errors import DevelopmentError


def config():
    return {
        "contract": "grea-ui-smoke/1", "windowBase": "Tests.Panel",
        "manager": {"type": "Tests.UI", "path": ["Instance"]}, "windows": ["Panels"],
        "open": "Open", "close": "Close", "root": "Root", "openArgs": [False],
    }


@pytest.mark.parametrize("update", [
    {"unknown": True},
    {"windows": ["../Windows"]},
    {"openArgs": ["false"]},
    {"openSeconds": 0},
    {"exclude": ["Panel", "Panel"]},
    {"contexts": [{"window": "Panel"}]},
    {"contexts": [{"window": "Panel", "before": [{"method": "Prepare"}]}] * 2},
    {"contexts": [{"window": "Panel", "entry": {"method": "Open"},
                   "onCreated": [{"method": "Init"}]}]},
    {"contexts": [{"window": "Panel", "onCreated": [{"type": "Tests.UI", "method": "Init"}]}]},
    {"contexts": [{"window": "Panel", "before": [{"method": "Prepare", "args": [
        {"type": "System.Int32", "value": 7}]}]}]},
    {"exclude": ["Panel"], "contexts": [{"window": "Panel", "entry": {"method": "Open"}}]},
])
def test_reject_config(tmp_path, update):
    source = tmp_path / "config.json"
    source.write_text(json.dumps(dict(config(), **update)))
    with pytest.raises(DevelopmentError):
        configuration(source)


def test_stage_hashes_overlay_and_preserves_project(tmp_path):
    project = tmp_path / "project"
    version = project / "ProjectSettings/ProjectVersion.txt"
    version.parent.mkdir(parents=True)
    version.touch()
    old_driver = project / "Assets/Smoke.cs"
    old_driver.parent.mkdir()
    old_driver.write_text("old smoke")
    overlay = tmp_path / "overlay"
    addition = overlay / "Assets/ProjectMethods.cs"
    addition.parent.mkdir(parents=True)
    addition.write_text("project binding source")
    source = tmp_path / "config.json"
    source.write_text(json.dumps(dict(config(), contexts=[{"window": "Panel", "onCreated": [
        {"method": "Init", "args": [{"type": "System.String", "value": None}]}]}])))
    result = stage(project, source, tmp_path / "stage", "Assets/Smoke.cs", overlay)
    assert old_driver.read_text() == "old smoke"
    paths = {item["path"]: item for item in result["files"]}
    assert paths["Assets/Smoke.cs"]["replaces"] == "Assets/Smoke.cs"
    assert paths["Assets/Smoke.cs"]["oldSha256"]
    assert paths["Assets/ProjectMethods.cs"]["replaces"] is None
    assert b'"isNull": true' in runtime_config(configuration(source))
    with pytest.raises(DevelopmentError, match="UI_SMOKE_ASSET_PATH"):
        stage(project, source, tmp_path / "bad", "Assets/../Outside.cs")
    with pytest.raises(DevelopmentError, match="OUTPUT_OVERLAP"):
        stage(project, source, project / "output")
    with pytest.raises(DevelopmentError, match="OUTPUT_EXISTS"):
        stage(project, source, tmp_path / "stage", "Assets/Smoke.cs")


def row(window, status="created", **fields):
    return dict(window=window, status=status, hasRoot=True, screenshot="evidence.png", **fields)


def test_compare_only_resolves_reobserved_findings(tmp_path):
    old = {
        "Same": row("Same", missing=["opaque old name"], errors=["previous"]),
        "Clean": row("Clean", errors=["old"]),
        "NoCoverage": row("NoCoverage", emptyImagePaths=["Widget/A"]),
        "Unavailable": row("Unavailable", errors=["old"]),
        "Absent": row("Absent", errors=["old"]),
    }
    now = {
        "Same": row("Same", missing=["name may change"], cleanupErrors=["leak"]),
        "Clean": row("Clean"),
        "NoCoverage": row("NoCoverage", "self_closed", closePhase="creating"),
        "Unavailable": row("Unavailable", "crashed"),
        "First": row("First", errors=["new scope"]),
    }
    previous = summarize(old.keys(), old)
    current = summarize(now.keys(), now)
    diff = compare(current, previous)
    assert diff["persisting"] == [{"window": "Same", "finding": "missing"}]
    assert diff["new"] == [{"window": "NoCoverage", "finding": "self_closed"},
                           {"window": "Same", "finding": "cleanup"}]
    assert diff["resolved"] == [{"window": "Clean", "finding": "errors"}, {"window": "Same", "finding": "errors"}]
    assert {"window": "First", "finding": "errors"} in diff["newlyObserved"]
    assert [item["window"] for item in diff["notReobserved"]] == ["Absent", "NoCoverage", "Unavailable"]


def test_text_findings_need_a_driver_that_records_texts():
    shown = ["/Title|<color=#fff>1038900017</color>", "/Price|980", "/Draw|draw {0} times"]
    now = {"Shop": row("Shop", texts=shown), "Clean": row("Clean", texts=["/Title|Shop"]), "Old": row("Old")}
    result = summarize(now.keys(), now)
    assert result["findings"] == {"Shop": ["text"]}
    assert [(i["rule"], i["path"]) for i in result["textIssues"]["Shop"]] == [("raw-id", "/Title"), ("placeholder", "/Draw")]
    assert result["textsRead"] == 4 and result["textsNotRecorded"] == ["Old"]
    assert "text" in result["coverage"]["Clean"] and "text" not in result["coverage"]["Old"]


def test_report_cli_format_and_legacy(tmp_path):
    source = tmp_path / "windows.jsonl"
    source.write_text(json.dumps(dict(window="WindowA", opened=True, emptyImages=1,
                                      screenshot="WindowA.png", errors=[], missing=[])) + "\n")
    initial = report(source, None, tmp_path / "initial")
    root = tmp_path / "run"
    cases = root / "cases"
    cases.mkdir(parents=True)
    (root / "plan.json").write_text('{"windows":["WindowA","WindowB"]}')
    (cases / "00000.json").write_text(json.dumps(dict(row("WindowA"), screenshot="cases/00000.png")))
    (cases / "00000.png").touch()
    result = report(root, initial["report"], tmp_path / "next")
    assert result["comparison"]["resolved"] == 1
    assert (initial["status"], result["status"], result["unobserved"]) == ("ok", "partial", 1)
    (tmp_path / "unseen").mkdir()
    (tmp_path / "unseen/plan.json").write_text('{"windows":["WindowA"]}')
    assert report(tmp_path / "unseen", None, tmp_path / "none")["status"] == "not_checked"
    summary = json.loads((tmp_path / "next/report.json").read_text())
    assert summary["unobserved"] == ["WindowB"]
    (cases / "00000.json").write_text(json.dumps(row("WindowB")))
    with pytest.raises(DevelopmentError, match="identity"):
        journal(root)


def fake_options(tmp_path, monkeypatch):
    if sys.platform == "win32":
        pytest.skip("The macOS Player runner's synthetic executables require POSIX shebangs and descriptor inheritance")
    monkeypatch.delenv("GREA_SERVER_BIN", raising=False)
    app = tmp_path / "Test.app"
    binary = app / "Contents/MacOS/Test"
    binary.parent.mkdir(parents=True)
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps(dict(LSBackgroundOnly=True, CFBundleExecutable="Test")))
    source = tmp_path / "config.json"
    source.write_text(json.dumps(config()))
    options = Namespace(app=app, config=source, out=tmp_path / "out", duration=10, attempts=1,
                        idle_timeout=4, cases_per_process=0, server_bin=None, server_arg=None,
                        server_ready_prefix=None, server_ready_env=None, server_ready_timeout=1)
    return options, binary


def script(binary, source):
    binary.write_text(f"#!{sys.executable}\n" + source)
    binary.chmod(0o755)


def test_resume_after_synthetic_process_exit(tmp_path, monkeypatch):
    options, binary = fake_options(tmp_path, monkeypatch)
    script(binary, """
import json
import os
from pathlib import Path
import sys
root = Path(os.environ["GREA_UI_SMOKE_DIR"])
attempt = Path(os.environ["GREA_UI_SMOKE_ATTEMPT"])
cases = root / "cases"
cases.mkdir(exist_ok=True)
(root / "plan.json").write_text(json.dumps({"windows":["PanelA","PanelB"]}))
(attempt / "runtime.json").write_text(json.dumps({"contract":"grea-ui-smoke/1","pid":os.getpid(),
                                                "batchMode":True,"graphics":"Metal","frontmostPid":os.getppid()}))
if not (cases / "00000.json").exists():
    (attempt / "pending.json").write_text(json.dumps({"index":0,"window":"PanelA","startUtc":"2026-01-02T03:04:05Z"}))
    sys.exit(37)
(cases / "00001.json").write_text(json.dumps({"window":"PanelB","status":"self_closed","closePhase":"creating"}))
(attempt / "completion.json").write_text(json.dumps({"status":"completed"}))
""")
    assert run(options)["completed"] is False
    assert journal(options.out)[1]["PanelA"]["status"] == "crashed"
    assert run(options)["completed"] is True
    assert run(options)["attempts"] == 2
    options.config.write_text(json.dumps(dict(config(), openSeconds=9)))
    with pytest.raises(DevelopmentError, match="UI_SMOKE_RESUME_IDENTITY"):
        run(options)


def test_synthetic_server_readiness_timeout(tmp_path, monkeypatch):
    options, binary = fake_options(tmp_path, monkeypatch)
    server = tmp_path / "server"
    script(binary, "raise RuntimeError('should never launch')")
    script(server, "import sys\nsys.stdin.read()\n")
    options.server_bin = str(server)
    options.server_ready_prefix = "READY "
    options.server_ready_env = "TEST_READY"
    with pytest.raises(DevelopmentError, match="UI_SMOKE_SERVER_TIMEOUT"):
        run(options)
    assert not list(options.out.glob("attempt-*"))


def test_idle_timeout_recycles_pending_case(tmp_path, monkeypatch):
    options, binary = fake_options(tmp_path, monkeypatch)
    options.idle_timeout = 1
    options.attempts = 2
    script(binary, """
import json
import os
from pathlib import Path
import time
root = Path(os.environ["GREA_UI_SMOKE_DIR"])
attempt = Path(os.environ["GREA_UI_SMOKE_ATTEMPT"])
cases = root / "cases"
cases.mkdir(exist_ok=True)
(root / "plan.json").write_text(json.dumps({"windows":["PanelA","PanelB"]}))
(attempt / "runtime.json").write_text(json.dumps({"contract":"grea-ui-smoke/1","pid":os.getpid(),
                                                "batchMode":True,"graphics":"Metal","frontmostPid":os.getppid()}))
if not (cases / "00000.json").exists():
    (attempt / "pending.json").write_text(json.dumps({"index":0,"window":"PanelA"}))
    time.sleep(120)
(cases / "00001.json").write_text(json.dumps({"window":"PanelB","status":"timeout"}))
(attempt / "completion.json").write_text(json.dumps({"status":"completed"}))
""")
    assert run(options)["completed"] is True
    assert journal(options.out)[1]["PanelA"]["status"] == "process_timeout"
    receipt = json.loads((options.out / "attempt-00001/process.json").read_text())
    assert receipt["endReason"] == "idle_timeout"
    assert receipt["state"] == "stopped"


def test_synthetic_server_forwards_ready_payload_without_logging(tmp_path, monkeypatch):
    options, binary = fake_options(tmp_path, monkeypatch)
    server = tmp_path / "server"
    script(server, "import sys\nprint('READY local-session', flush=True)\nprint('available', flush=True)\nsys.stdin.read()\n")
    script(binary, """
import json
import os
from pathlib import Path
root = Path(os.environ["GREA_UI_SMOKE_DIR"])
attempt = Path(os.environ["GREA_UI_SMOKE_ATTEMPT"])
assert os.environ["TEST_READY"] == "local-session"
cases = root / "cases"
cases.mkdir()
(root / "plan.json").write_text(json.dumps({"windows":["PanelA"]}))
(attempt / "runtime.json").write_text(json.dumps({"contract":"grea-ui-smoke/1","pid":os.getpid(),
                                                "batchMode":True,"graphics":"Metal","frontmostPid":os.getppid()}))
(cases / "00000.json").write_text(json.dumps({"window":"PanelA","status":"timeout"}))
(attempt / "completion.json").write_text(json.dumps({"status":"completed"}))
""")
    options.server_bin = str(server)
    options.server_ready_prefix = "READY "
    options.server_ready_env = "TEST_READY"
    assert run(options)["completed"]
    assert (options.out / "launch-00001/server.log").read_text() == "available\n"


@pytest.mark.skipif(not Path("/usr/sbin/lsof").is_file(), reason="needs lsof, as macOS has it")
def test_windows_are_not_opened_against_a_server_of_somebody_else(tmp_path, monkeypatch):
    options, binary = fake_options(tmp_path, monkeypatch)
    script(binary, "raise RuntimeError('should never launch')")
    with socket.create_server(("127.0.0.1", 0)) as other:
        server = tmp_path / "server"
        script(server, f"import sys\nprint('READY {{\"port\": {other.getsockname()[1]}}}', flush=True)\nsys.stdin.read()\n")
        options.server_bin, options.server_ready_prefix, options.server_ready_env = str(server), "READY ", "TEST_READY"
        with pytest.raises(DevelopmentError, match="UI_SMOKE_SERVER_FOREIGN"):
            run(options)
    assert not list(options.out.glob("attempt-*"))


def test_driver_treats_absent_entry_as_generic_open():
    # Unity JsonUtility fills an absent serializable field with an empty object,
    # so a context with only onCreated must still use the generic open path.
    from pathlib import Path
    import grea.development.ui_smoke as module
    source = (Path(module.__file__).parent / "targets" / module.DRIVER).read_text()
    assert "context?.entry != null" not in source
    assert "static bool HasEntry(Context context) => !string.IsNullOrEmpty(context?.entry?.method);" in source
