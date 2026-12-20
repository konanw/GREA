"""What `project native-import` reports: the imported project is the product, open work is listed apart.

The Editor and the verifier are stand-ins. They write the files the real ones write, so these tests fix the command's
status and exit code for each kind of result.
"""

import contextlib
import io
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from grea.commands.interface import route
from grea.recovery.editor import native
from grea.recovery.layout.standard import find_analysis
from grea.recovery.pipeline.package import convert_package
from grea.recovery.sources.compiled import fail
from grea.recovery.sources.containers import fingerprint

from recovery.fixtures import fixture

LIMIT = dict(code="NATIVE_AGGREGATE_READBACK_LIMIT", location="Analysis/Readback/editor-readback.json", message="large")
GAP = dict(code="UNSUPPORTED_ASSET", origins=["source"], message="x")
ECHO = dict(code="SOURCE_GAPS", origin="native-readback", message="SOURCE_GAPS: 3")
LINES = dict(code="LABEL_LINE_METRICS_REQUIRE_REFERENCE", origin="native-readback", message="x")
MISSING = dict(code="SOURCE_PREFAB_NOT_VERIFIED", sourceId="p1", message="Independent native prefab save/reopen evidence is absent")


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture(scope="module")
def candidate(tmp_path_factory):
    root = tmp_path_factory.mktemp("candidate")
    convert_package(fixture(root / "source").parent, "unity6", root / "out")
    return root / "out/UnityProject"


class Editor:
    """A finished Unity run: the exit code, its log and the importer's progress file."""

    pid = 4242

    def __init__(self, code=0, progress="completed", log=""):
        self.code, self.progress, self.log = code, progress, log

    def __call__(self, args, **kwargs):
        project = Path(args[args.index("-projectPath") + 1])
        plan = json.loads((project.parent / "native-plan.json").read_text())["importPlanSha256"]
        write(find_analysis(project, "native-progress.json"), dict(
            schemaVersion=1, phase="complete", status=self.progress, planSha256=plan, processed=1, total=1,
            elapsedSeconds=1.0, nativeResumeSupported=False))
        Path(args[args.index("-logFile") + 1]).write_text(self.log, encoding="utf-8")
        return self

    def poll(self):
        return self.code

    def wait(self, timeout=None):
        return self.code


def verified(diagnostics=(), blocking=None, saved=None, error=None):
    """Stand-in for the Editor verification, writing either report shape."""

    def verify(project, output, level):
        if error:
            fail(*error)
        output.mkdir(parents=True)
        rows = list(diagnostics)
        report = dict(diagnostics=rows, editorValidation="pass" if not rows else "partial")
        if saved:  # Per-Prefab verification of a large project.
            report.update(verifiedPrefabSet=saved, verificationScope="independent-saved-source-prefabs")
        report["blockingDiagnostics"] = rows if blocking is None else list(blocking)
        (output / "verification.json").write_text(json.dumps(report))
        return dict(report, status="partial" if report["blockingDiagnostics"] else "candidate")

    return verify


def run(tmp_path, candidate, monkeypatch, editor=None, verify=None):
    monkeypatch.setattr(native.subprocess, "Popen", editor or Editor())
    monkeypatch.setattr(native.unity, "verify", verify or verified())
    instant = datetime.now(timezone.utc)
    unity = tmp_path / "Unity"
    unity.write_text("#!/bin/sh\nexit 0\n")
    unity.chmod(0o700)
    out = tmp_path / "native"
    stdout = io.StringIO()
    with contextlib.redirect_stdout(stdout):
        code = route(["project", "native-import", "--candidate", str(candidate), "--out", str(out),
                      "--editor-path", str(unity), "--expected-manifest", fingerprint(candidate / "manifest.json"),
                      "--deadline-utc", native.stamp(instant + timedelta(minutes=10)),
                      "--window-end-utc", native.stamp(instant + timedelta(minutes=12)), "--execute"])
    receipt = json.loads(stdout.getvalue())
    assert receipt["exit_code"] == code
    saved = json.loads((out / "execution-result.json").read_text())
    return code, receipt, saved


# -- complete imports --------------------------------------------------------------------------------------------


def test_a_large_import_verified_prefab_by_prefab_is_complete(tmp_path, candidate, monkeypatch):
    saved = dict(count=3, nodes=12, referencesVerified=3, report="prefab-files.json")
    code, receipt, result = run(tmp_path, candidate, monkeypatch, verify=verified([LIMIT], blocking=[], saved=saved))
    assert (code, receipt["status"]) == (0, "ok")
    data = receipt["result"]
    assert data["status"] == "candidate" and data["product"] == dict(complete=True, path=str(tmp_path / "native/UnityProject"))
    assert data["followUps"] == [] and result["product"]["complete"] and "reason" not in result


def test_a_report_without_the_blocking_list_still_ignores_the_size_note(tmp_path, candidate, monkeypatch):
    """Reports written before the verifier listed its blocking rows."""
    def verify(project, output, level):
        output.mkdir(parents=True)
        (output / "verification.json").write_text(json.dumps(dict(diagnostics=[LIMIT], verifiedPrefabSet=dict(
            count=2, nodes=4, referencesVerified=1))))
        return dict(diagnostics=[LIMIT], verifiedPrefabSet=dict(count=2, nodes=4, referencesVerified=1), status="partial")

    code, receipt, _ = run(tmp_path, candidate, monkeypatch, verify=verify)
    assert (code, receipt["status"]) == (0, "ok")
    assert [(row["code"], row["count"]) for row in receipt["result"]["followUps"]] == [("PREFAB_REFERENCES", 1)]


def test_source_gaps_and_text_measurements_are_follow_up_work(tmp_path, candidate, monkeypatch):
    code, receipt, _ = run(tmp_path, candidate, monkeypatch, editor=Editor(progress="completed_partial"),
                           verify=verified([GAP, ECHO, LINES, LINES]))
    assert (code, receipt["status"]) == (0, "ok") and receipt["result"]["product"]["complete"]
    assert [(row["code"], row["count"]) for row in receipt["result"]["followUps"]] == [("TEXT_APPEARANCE", 2)]


# -- incomplete imports ------------------------------------------------------------------------------------------


def test_a_missing_prefab_is_not_complete(tmp_path, candidate, monkeypatch):
    code, receipt, result = run(tmp_path, candidate, monkeypatch, verify=verified([MISSING, GAP]))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]
    assert result["reason"] == "NATIVE_ACCEPTANCE_PARTIAL"
    assert [(row["code"], row["count"]) for row in result["failures"]] == [("OWNER_NOT_SAVED", 1)]


def test_a_missing_prefab_receipt_of_a_large_import_is_not_complete(tmp_path, candidate, monkeypatch):
    error = ("NATIVE_AGGREGATE_INVALID", "Analysis/Readback", "Missing or duplicate receipt 0.json")
    code, receipt, result = run(tmp_path, candidate, monkeypatch, verify=verified(error=error))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]
    assert result["reason"] == "NATIVE_VERIFICATION_EXCEPTION"


def test_editor_findings_of_a_large_import_are_not_ignored(tmp_path, candidate, monkeypatch):
    sprite = dict(code="SPRITE_MISSING", origin="native-readback", message="SPRITE_MISSING: n1")
    saved = dict(count=3, nodes=12, referencesVerified=3)
    code, receipt, _ = run(tmp_path, candidate, monkeypatch, verify=verified([LIMIT, sprite], blocking=[sprite], saved=saved))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]


def test_a_compile_failure_is_not_complete(tmp_path, candidate, monkeypatch):
    log = "Assets/A.cs(3,1): error CS0246: The type or namespace name 'B' could not be found\n"
    code, receipt, _ = run(tmp_path, candidate, monkeypatch, editor=Editor(code=1, log=log))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]


def test_compiler_errors_in_the_log_outweigh_a_clean_verification(tmp_path, candidate, monkeypatch):
    log = "Scripts have compiler errors.\nAssets/A.cs(3,1): error CS1002: ; expected\n"
    code, receipt, result = run(tmp_path, candidate, monkeypatch, editor=Editor(log=log))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]
    assert result["failures"][0]["code"] == "NATIVE_SCRIPT_COMPILE_FAILED"


def test_an_unfinished_editor_run_is_not_complete(tmp_path, candidate, monkeypatch):
    code, receipt, _ = run(tmp_path, candidate, monkeypatch, editor=Editor(progress="budget_exhausted"))
    assert (code, receipt["status"]) == (1, "partial") and not receipt["result"]["product"]["complete"]


# -- the shared judgement ----------------------------------------------------------------------------------------


def test_the_judgement_needs_a_verification(tmp_path):
    from grea.recovery.editor import native_outcome

    result = dict(processExitCode=0, nativeProgress=dict(status="completed"), redactedLog="import.redacted.log")
    (tmp_path / "import.redacted.log").write_text("")
    judged = native_outcome.judge(tmp_path, result)
    assert not judged["complete"] and judged["failures"][0]["code"] == "NATIVE_VERIFICATION_MISSING"


def test_effects_played_by_the_compatibility_code_are_left_to_a_comparison():
    from grea.recovery.editor.native_outcome import open_work
    row = lambda kind, representation: dict(sourceType=kind, representation=representation)
    found = {work['code']: work['details'] for work in open_work([
        row('cc.ParticleSystem', 'source-runtime-component'), row('cc.MotionStreak', 'source-runtime-component'),
        row('cc.Label', 'source-runtime-component'), row('cc.ParticleSystem', 'no-verified-native-counterpart')])}
    assert found == {'EFFECTS_NOT_COMPARED': {'cc.ParticleSystem': 1, 'cc.MotionStreak': 1}}
