"""The to-project flow: identification, step verdicts, continuation and the report."""

import contextlib
import io
import json
import os
import shutil
import struct
import zipfile
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.commands.catalog import commands
from grea.commands.interface import route
from grea.contracts.flow import DOCUMENT
from grea.features.workflow import flow_runner, flows, to_project
from grea.features.workflow.source_identity import Stop, identify
from grea.kernel.errors import DevelopmentError
from grea.recovery.pipeline.package import convert_package

from recovery.fixtures import fixture
from recovery.test_cocos38 import fixture38
from recovery.test_package import wxpackage

from .sample import generate

EDITOR = "6000.7.1f1"


def cli(*args):
    output = io.StringIO()
    with contextlib.redirect_stdout(output):
        code = route([str(arg) for arg in args])
    return code, json.loads(output.getvalue())


def write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value), encoding="utf-8")
    return path


@pytest.fixture
def package(tmp_path):
    return generate(tmp_path / "package")


@pytest.fixture
def editor(tmp_path):
    path = tmp_path / "Unity"
    path.write_text("#!/bin/sh\nexit 7\n")
    path.chmod(0o755)
    return path


# -- identification ----------------------------------------------------------------------------------------------


@pytest.mark.parametrize("make", [fixture, fixture38])
def test_identity_selects_the_same_creator_version_as_the_converter(tmp_path, make):
    source = make(tmp_path / "source").parent
    found = identify(source)
    engine = convert_package(source, "unity6", tmp_path / "out")["creatorEngine"]
    assert (found["engineVersion"], found["baseline"]) == (engine["sourceVersion"], engine["baseline"])
    assert found["basis"] == "evidence" and found["sourceProfile"] is None and found["evidence"]


def unversioned(root, extra=()):
    config = fixture(root)
    data = json.loads(config.read_bytes())
    del data["engineVersion"]
    write(config, data)
    for name in extra:
        (root / name).write_text("// engine\n")
    return root


def test_missing_version_is_assumed_only_for_a_proven_2x_package(tmp_path):
    with pytest.raises(Stop) as stop:
        identify(unversioned(tmp_path / "plain"))
    assert stop.value.code == "SOURCE_VERSION_UNKNOWN" and "cocos-2.4-bundle" in stop.value.next
    found = identify(unversioned(tmp_path / "engine", ["cocos2d-js-min.js"]))
    assert (found["basis"], found["sourceProfile"], found["engineVersion"]) == ("assumed", "cocos-2.4-bundle", None)
    declared = identify(tmp_path / "plain", "cocos-2.4-bundle")
    assert (declared["basis"], declared["sourceProfile"]) == ("declared", "cocos-2.4-bundle")
    with pytest.raises(Stop) as stop:  # The converter refuses 3.x without an original version declaration.
        identify(tmp_path / "plain", "cocos-3.8-bundle")
    assert stop.value.code == "SOURCE_VERSION_UNKNOWN"


def test_the_engine_plugin_names_the_version(tmp_path):
    source = unversioned(tmp_path / "game")
    plugin = {"cocos": {"version": "2.4.15"}}
    write(source / "app-config.json", {"gamePlugins": plugin})
    found = identify(source)
    assert (found["engineVersion"], found["sourceProfile"], found["basis"]) == ("2.4.15", "cocos-2.4.15-bundle", "evidence")
    assert found["evidence"] == ["creator-engine-plugin: app-config.json"]
    # The converter reads this script too and refuses a declared version that differs from it.
    (source / "subContext.js").write_text('t.CocosEngine = cc.ENGINE_VERSION = "2.4.13";\n')
    found = identify(source)
    assert (found["engineVersion"], found["sourceProfile"]) == ("2.4.13", None)
    assert found["evidence"] == ["creator-engine-literal: subContext.js"]


def test_conflicting_profile_stops_before_the_conversion(package):
    with pytest.raises(Stop) as stop:
        identify(package, "cocos-3.8.7-bundle")
    assert stop.value.code == "SOURCE_ENGINE_PROFILE_CONFLICT"


def archive(path, names):
    with zipfile.ZipFile(path, "w") as out:
        for name in names:
            out.writestr(name, b"x")
    return path


def stops(root):
    root.mkdir()
    (root / "encrypted.wxapkg").write_bytes(b"V1MMWX" + bytes(64))
    yield root / "encrypted.wxapkg", "SOURCE_ENCRYPTED"
    (root / "level.bundle").write_bytes(b"UnityFS\0" + bytes(64))
    yield root / "level.bundle", "SOURCE_UNITY_NOT_SUPPORTED"
    yield archive(root / "unity.apk", ["assets/bin/Data/data.unity3d", "classes.dex"]), "SOURCE_UNITY_NOT_SUPPORTED"
    (root / "minigame.wxapkg").write_bytes(wxpackage({"game.json": b"{}", "data/webgl.data.unityweb.bin.br": b"x"}))
    yield root / "minigame.wxapkg", "SOURCE_UNITY_NOT_SUPPORTED"
    folder = root / "bundles"
    folder.mkdir()
    shutil.copy(root / "level.bundle", folder / "level.bundle")
    yield folder, "SOURCE_UNITY_NOT_SUPPORTED"
    project = root / "project"
    write(project / "ProjectSettings/ProjectVersion.txt", {})
    yield project, "SOURCE_IS_UNITY_PROJECT"
    packages = root / "packages"
    packages.mkdir()
    shutil.copy(root / "minigame.wxapkg", packages / "main.wxapkg")
    yield packages, "SOURCE_UNITY_NOT_SUPPORTED"  # read as the one game its packages are
    shutil.copy(root / "encrypted.wxapkg", packages / "sub.wxapkg")
    yield packages, "SOURCE_ENCRYPTED"
    installers = root / "installers"
    installers.mkdir()
    shutil.copy(root / "unity.apk", installers / "unity.apk")
    yield installers, "SOURCE_IS_PACKAGE_FOLDER"
    yield archive(root / "split.xapk", ["base.apk", "manifest.json"]), "SOURCE_IS_SPLIT_PACKAGE"
    (root / "game.bin").write_bytes(wxpackage({"game.js": b"1"}))
    yield root / "game.bin", "SOURCE_SUFFIX"
    (root / "notes.txt").write_text("hello")
    yield root / "notes.txt", "SOURCE_UNKNOWN"
    (root / "laya").mkdir()
    (root / "laya/laya.core.js").write_text("1")
    yield root / "laya", "SOURCE_ENGINE_NOT_SUPPORTED"
    for name, code, stop in (("laya-code", "Laya.init(1,1);", "SOURCE_ENGINE_NOT_SUPPORTED"),
                             ("egret-code", "t.runEgret=function(s){}", "SOURCE_ENGINE_NOT_SUPPORTED"),
                             ("unity-code", "GameGlobal.unityNamespace={}", "SOURCE_UNITY_NOT_SUPPORTED")):
        (root / name).mkdir()
        (root / name / "game.js").write_text(code)
        yield root / name, stop
    (root / "empty").mkdir()
    (root / "empty/readme.txt").write_text("1")
    yield root / "empty", "SOURCE_UNKNOWN"
    yield root / "absent", "SOURCE_MISSING"


def test_other_sources_stop_with_a_reason(tmp_path):
    for source, code in stops(tmp_path / "sources"):
        with pytest.raises(Stop) as stop:
            identify(source)
        assert stop.value.code == code, source.name
        status, receipt = cli("workflow", "to-project", "--source", source, "--output", tmp_path / "out")
        assert (status, receipt["status"], receipt["result"]["reason"]["code"]) == (3, "blocked", code)
        Draft202012Validator(DOCUMENT).validate(receipt["result"])
        assert not (tmp_path / "out").exists()


def test_a_cocos_package_with_one_entry_is_not_mistaken_for_unity(tmp_path):
    source = tmp_path / "one.wxapkg"
    source.write_bytes(wxpackage({"settings.json": b"{}"}))
    with pytest.raises(Stop) as stop:
        identify(source)
    assert stop.value.code == "SOURCE_UNKNOWN"
    assert struct.unpack_from(">I", source.read_bytes(), 14)[0] == 1


# -- planning ----------------------------------------------------------------------------------------------------


def parse(command):
    """The public parser accepts this command, so a renamed parameter fails here and not in a long run."""
    assert command[0] == "grea"
    return commands()[command[1], command[2]].parser.parse_args(command[3:])


def test_dry_run_plans_public_commands_and_writes_nothing(tmp_path, package, editor):
    out = tmp_path / "out"
    code, receipt = cli("workflow", "to-project", "--source", package, "--output", out,
                        "--editor-path", editor, "--dry-run")
    result = receipt["result"]
    assert code == 0 and result["dryRun"] and not result["product"]["complete"] and not out.exists()
    Draft202012Validator(DOCUMENT).validate(result)
    assert [row["id"] for row in result["steps"]] == list(to_project.STEPS[1:]) == list(flows.STEP_NAMES["to-project"][1:])
    for row in result["steps"]:
        parse(row["command"])


def game_in_parts(root):
    """The sample as a mini game ships it: start-up code in two packages, its bundle on a server and in the cache."""
    package, server = generate(root / "whole"), "https://cdn.example.org/game/"
    packages, cache = root / "packages", root / "gamecaches"
    packages.mkdir()
    cache.mkdir()
    settings = ('window._CCSettings={platform:"wechatgame",remoteBundles:["main"],server:"%s",hasResourcesBundle:!0,'
                'bundleVers:{main:"aaaaa"},jsList:[]};cc.ENGINE_VERSION="2.4.15";' % server).encode()
    (packages / "main.wxapkg").write_bytes(wxpackage({"/game.js": settings, "/game.json": b"{}"}))
    (packages / "sub.wxapkg").write_bytes(wxpackage({"/subpackages/hall/game.js": b"var hall=1;"}))
    entries = {}
    bundle = package / "assets/main"
    for index, path in enumerate(sorted(path for path in bundle.rglob("*") if path.is_file())):
        shutil.copy(path, cache / f"{index}.bin")
        name = path.relative_to(bundle).as_posix().replace("config.json", "config.aaaaa.json")
        entries[f"{server}remote/main/{name}"] = {"url": f"wxfile://usr/gamecaches/{index}.bin"}
    write(cache / "cacheList.json", {"files": entries})
    return packages, cache


def test_a_game_in_parts_is_assembled_and_then_converted(tmp_path):
    packages, cache = game_in_parts(tmp_path)
    run = ("workflow", "to-project", "--source", packages, "--output", tmp_path / "run", "--stop-after", "convert")
    code, receipt = cli(*run, "--remote", cache, "--dry-run")
    assert code == 0 and [row["id"] for row in receipt["result"]["steps"]] == ["assemble", "convert"]
    for row in receipt["result"]["steps"]:
        parse(row["command"])
    code, receipt = cli(*run, "--remote", cache)
    result = receipt["result"]
    Draft202012Validator(DOCUMENT).validate(result)
    assert (code, result["status"]) == (0, "ok"), result
    facts = result["product"]["facts"]
    assert (facts["资源包（下载）"], facts["图片帧"]) == (1, 1) and facts["节点"] > 0
    # Unchanged parts are kept; another download starts again with the assembly.
    flow = flows.opened(tmp_path / "run")
    assert [step.id for step in flow.steps] == ["assemble", "convert", "import", "check"]
    before = flow.key(flow.steps[0])
    (cache / "late.bin").write_bytes(b"1")
    assert flow.key(flow.steps[0]) != before


def test_downloads_that_cannot_be_read_stop_before_anything_is_written(tmp_path, package):
    run = ("workflow", "to-project", "--source", package, "--output", tmp_path / "out", "--stop-after", "convert")
    code, receipt = cli(*run, "--remote", tmp_path / "absent")
    assert (code, receipt["result"]["reason"]["code"]) == (3, "REMOTE_UNREADABLE") and not (tmp_path / "out").exists()


def test_a_missing_editor_stops_before_the_conversion(tmp_path, package, monkeypatch):
    monkeypatch.setattr(to_project, "find_editor", lambda: None)
    run = ("workflow", "to-project", "--source", package, "--output", tmp_path / "out")
    code, receipt = cli(*run)
    assert code == 3 and receipt["result"]["reason"]["code"] == "EDITOR_MISSING"
    assert receipt["result"]["next"] == ["grea", "install", "unity-editor"] and not (tmp_path / "out").exists()
    assert cli(*run, "--stop-after", "convert", "--dry-run")[0] == 0


def test_output_must_be_new_and_apart_from_the_source(tmp_path, package, editor):
    (tmp_path / "used").mkdir()
    for output, code in ((package / "out", "FLOW_OUTPUT_OVERLAP"), (tmp_path / "used", "FLOW_OUTPUT_EXISTS")):
        status, receipt = cli("workflow", "to-project", "--source", package, "--output", output, "--editor-path", editor)
        assert status == 2 and code in receipt["diagnostics"]


# -- import verdicts ---------------------------------------------------------------------------------------------


def judged(tmp_path, *, rows=(), log="", saved=None, **result):
    directory = tmp_path / "attempt"
    shutil.rmtree(directory, ignore_errors=True)
    verification = {"verifiedPrefabSet": saved} if saved else {}
    write(directory / "output/execution-result.json", {
        "processExitCode": 0, "nativeProgress": {"status": "completed_partial"}, "redactedLog": "import.redacted.log",
        "verification": verification, **result})
    (directory / "output/import.redacted.log").write_text(log)
    write(directory / "output/Verification/verification.json", {"blockingDiagnostics": list(rows)})
    return to_project.import_judge({}, None, directory)


GAP = dict(code="UNSUPPORTED_ASSET", origins=["source"], message="x")
ECHO = dict(code="SOURCE_GAPS", origins=["native-readback", "native"], message="SOURCE_GAPS: 1")
LIMIT = dict(code="NATIVE_AGGREGATE_READBACK_LIMIT", message="large")


def test_source_gaps_are_follow_up_work_and_other_findings_are_not(tmp_path):
    clean = judged(tmp_path)
    assert clean.status == "ok" and not clean.follow_ups
    gaps = judged(tmp_path, rows=[GAP, GAP, ECHO])
    assert gaps.status == "ok" and gaps.failure is None
    assert not gaps.follow_ups  # The convert step already counted them.
    for row, cause in ((dict(code="NATIVE_FILE_CHANGED", message="changed"), "FILE_CHANGED"),
                       (dict(GAP, origins=["source", "native"]), "UNEXPECTED")):
        mixed = judged(tmp_path, rows=[GAP, row])
        assert mixed.status == "partial" and mixed.failure["details"] == {cause: 1} and mixed.outputs["project"]
        # The cause is listed with its effect and what to do, not only counted.
        listed = next(item for item in mixed.follow_ups if item["code"] == "CHECK_" + cause)
        assert listed["count"] == 1 and "处理：" in listed["message"] and listed["details"] == {row["code"]: 1}


def test_text_measurements_need_a_visual_comparison_but_do_not_fail_the_import(tmp_path):
    rows = [dict(code="LABEL_LINE_METRICS_REQUIRE_REFERENCE", origins=["native"], message="x")] * 2
    outcome = judged(tmp_path, rows=rows)
    assert outcome.status == "ok" and [(row["code"], row["count"]) for row in outcome.follow_ups] == [("TEXT_APPEARANCE", 2)]
    # A warning by name, yet a wrong reference in the saved Prefab.
    wrong = dict(code="SOURCE_PREFAB_REFERENCE_MISMATCH", severity="warning", message="x")
    assert judged(tmp_path, rows=[*rows, wrong]).status == "partial"


def test_the_importers_removed_scratch_folder_is_not_a_changed_file(tmp_path):
    row = dict(code="NATIVE_FILE_CHANGED", location="Assets/GreaSerializationDraft.meta", message="x")
    assert judged(tmp_path, rows=[row]).status == "ok"
    assert judged(tmp_path, rows=[dict(row, location="Assets/Game/A.prefab.meta")]).status == "partial"
    project = tmp_path / "attempt/output/UnityProject"
    assert not to_project.removed_draft(row, write(project / row["location"], {}).parents[1])


def test_large_readback_is_accepted_only_after_every_prefab_was_verified(tmp_path):
    assert judged(tmp_path, rows=[LIMIT]).status == "partial"
    saved = judged(tmp_path, rows=[LIMIT], saved=dict(count=9, nodes=40, referencesVerified=7))
    assert saved.status == "ok" and saved.follow_ups[0] == dict(
        code="PREFAB_REFERENCES", message=saved.follow_ups[0]["message"], count=2)


def test_per_prefab_verification_has_its_own_report_shape(tmp_path):
    saved = dict(count=2, nodes=9, referencesVerified=2)
    judged(tmp_path, saved=saved)
    directory = tmp_path / "attempt"
    write(directory / "output/Verification/verification.json", {"verifiedPrefabSet": saved, "diagnostics": [LIMIT]})
    assert to_project.import_judge({}, None, directory).status == "ok"
    write(directory / "output/Verification/verification.json",
          {"verifiedPrefabSet": saved, "diagnostics": [LIMIT, dict(code="NAMED_SPRITE_ATLAS_READBACK_MISSING", message="x")]})
    assert to_project.import_judge({}, None, directory).status == "partial"


def test_large_reports_list_their_blocking_rows(tmp_path):
    """The per-Prefab report keeps the size note in its diagnostics and the Editor's own findings in its blocking list."""
    saved = dict(count=2, nodes=9, referencesVerified=2)
    judged(tmp_path, saved=saved)
    directory = tmp_path / "attempt"
    report = {"verifiedPrefabSet": saved, "diagnostics": [LIMIT, ECHO], "blockingDiagnostics": [ECHO]}
    write(directory / "output/Verification/verification.json", report)
    assert to_project.import_judge({}, None, directory).status == "ok"
    sprite = dict(code="SPRITE_MISSING", origin="native-readback", message="SPRITE_MISSING: n1")
    write(directory / "output/Verification/verification.json", dict(report, blockingDiagnostics=[ECHO, sprite]))
    outcome = to_project.import_judge({}, None, directory)
    assert outcome.status == "partial" and outcome.failure["details"] == {"ASSET_NOT_RECOVERED": 1}


def test_compiler_errors_fail_an_import_that_otherwise_passed(tmp_path):
    outcome = judged(tmp_path, log="Assets/A.cs(1,2): error CS0103: x\n")
    assert outcome.status == "partial" and outcome.failure["details"] == {"NATIVE_SCRIPT_COMPILE_FAILED": 1}


def test_compressed_verification_reports_are_read(tmp_path):
    import gzip

    directory = tmp_path / "Verification"
    write(directory / "verification.json", {"fullVerificationReport": {"path": "verification.json.gz"}})
    with gzip.open(directory / "verification.json.gz", "wt") as stream:
        json.dump({"blockingDiagnostics": [GAP]}, stream)
    assert to_project.blockers(directory) == [GAP]


@pytest.mark.parametrize("log, result, code, retry", [
    ("An error occurred while resolving packages:\n  unable to access 'https://host/x.git': early EOF\n", {}, "PACKAGE_DOWNLOAD", True),
    ("An error occurred while resolving packages:\n  version 9.9.9 not found\n", {}, "NATIVE_IMPORT_FAILED", False),
    ("A.cs(1,2): error CS0103: x\nA.cs(1,2): error CS0103: x\n", {}, "SCRIPT_COMPILE", False),
    ("", {"stopReason": "outer_timebox"}, "IMPORT_TIMEOUT", False),
])
def test_failed_imports_name_their_cause(tmp_path, log, result, code, retry):
    outcome = judged(tmp_path, log=log, processExitCode=1, reason="NATIVE_IMPORT_FAILED", **result)
    assert (outcome.status, outcome.failure["code"], outcome.retry) == ("error", code, retry)
    assert outcome.failure.get("count", 1) == 1


# -- health check ------------------------------------------------------------------------------------------------


class FakeFlow:
    def __init__(self, engine="cocos"):
        self.source = {"engine": engine}

    def outputs(self, step):
        return {"project": "/project"}


def health(exit_code, **data):
    return {"exit_code": exit_code, "result": {"data": {"report": "/x.json", "found": [], **data}}}


def test_health_findings_and_checks_missing_an_input_are_follow_up_work(tmp_path):
    needs = lambda reason: {"status": "not_checked", "cause": "needs-input", "reason": reason}
    checks = {"clipPaths": {"status": "found", "files": 2},
              "spineTextures": {"status": "not_checked", "cause": "no-content", "reason": "no Spine"},
              "tmpShaders": needs("ugui is not resolved"), "fieldDefaults": needs("pass --source-version"),
              "trimmedSprites": needs("pass --bundles")}
    data = dict(found=["clipPaths"], notChecked=sorted(checks.keys() - {"clipPaths"}), checks=checks, status="partial")
    outcome = to_project.check_judge(health(1, **data), FakeFlow(), tmp_path)
    assert outcome.status == "ok"
    assert [row["code"] for row in outcome.follow_ups] == ["HEALTH_CLIPPATHS", "HEALTH_NOT_CHECKED"]
    # A Cocos source has no Unity version or AssetBundles, and a project without Spine leaves no work.
    assert outcome.follow_ups[1]["details"] == {"tmpShaders": "ugui is not resolved"}
    unity = to_project.check_judge(health(1, **data), FakeFlow("unity"), tmp_path)
    assert unity.follow_ups[1]["details"] == {"fieldDefaults": "pass --source-version", "tmpShaders": "ugui is not resolved",
                                              "trimmedSprites": "pass --bundles"}


def test_a_cocos_project_whose_only_gaps_need_unity_inputs_has_no_unchecked_work(tmp_path):
    checks = {"clipPaths": {"status": "clean", "files": 0},
              "fieldDefaults": {"status": "not_checked", "cause": "needs-input", "reason": "pass --source-version"}}
    outcome = to_project.check_judge(health(1, notChecked=["fieldDefaults"], checks=checks, status="partial"),
                                     FakeFlow(), tmp_path)
    assert (outcome.status, outcome.follow_ups) == ("ok", [])


def test_a_health_check_with_nothing_to_read_is_no_pass(tmp_path):
    checks = {"clipPaths": {"status": "not_checked", "reason": "no AnimationClip"}}
    outcome = to_project.check_judge(health(3, status="not_checked", notChecked=["clipPaths"], checks=checks),
                                     FakeFlow(), tmp_path)
    assert (outcome.status, outcome.failure["code"]) == ("partial", "HEALTH_NOT_CHECKED")
    assert outcome.failure["details"] == {"clipPaths": "no AnimationClip"}


def test_a_clean_health_check_adds_no_follow_up_work(tmp_path):
    outcome = to_project.check_judge(health(0, status="clean", notChecked=[], checks={"clipPaths": {"status": "clean"}}),
                                     FakeFlow(), tmp_path)
    assert (outcome.status, outcome.follow_ups, outcome.failure) == ("ok", [], None)


# -- running and continuing --------------------------------------------------------------------------------------


class Commands:
    """Stand-in for the step processes: the real conversion, then a scripted Editor import and health check."""

    def __init__(self, monkeypatch, imports=("ok",)):
        self.calls, self.imports, self.real = [], list(imports), flow_runner.execute
        monkeypatch.setattr(flow_runner, "execute", self)

    def __call__(self, argv, directory, *run):
        self.calls.append(argv[1])
        options = parse(["grea", *argv])
        output = Path(options.output if hasattr(options, "output") else options.out)
        if argv[1] == "convert":
            return self.real(argv, directory, *run)
        if argv[1] == "native-import":
            result = self.imports.pop(0)
            if result == "interrupt":
                raise KeyboardInterrupt
            log = "resolving packages: ETIMEDOUT" if result == "download" else ""
            project = output / "UnityProject"
            project.mkdir(parents=True)
            write(output / "execution-result.json", {
                "processExitCode": 0 if result == "ok" else 1, "nativeProgress": {"status": "completed"}, "reason": "FAILED"})
            (output / "import.redacted.log").write_text(log)
            write(output / "Verification/verification.json", {"blockingDiagnostics": []})
            return {"status": "partial", "exit_code": 1, "result": {}}
        return {"status": "partial", "exit_code": 1, "result": {"data": {
            "found": ["clipPaths"], "checks": {"clipPaths": {"files": 2}}, "report": str(output / "x.json")}}}


def start(tmp_path, editor, *extra):
    package = generate(tmp_path / "package")
    return cli("workflow", "to-project", "--source", package, "--output", tmp_path / "run", "--editor-path", editor, *extra)


def resume(tmp_path, *extra):
    return cli("workflow", "run-resume", "--run", tmp_path / "run", *extra)


def states(receipt):
    return {row["id"]: (row["status"], row["attempts"]) for row in receipt["result"]["steps"]}


def test_complete_run_reports_the_product_and_follow_up_work(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch)
    code, receipt = start(tmp_path, editor)
    result = receipt["result"]
    assert (code, receipt["status"], steps.calls) == (0, "ok", ["convert", "native-import", "check-conversion"])
    assert result["product"]["complete"] and Path(result["product"]["path"]).name == "UnityProject" and result["next"] is None
    assert result["product"]["facts"]["图片帧"] == 1
    assert [row["code"] for row in result["followUps"]] == ["CODE_DRAFTS", "HEALTH_CLIPPATHS"]
    assert result == json.loads((tmp_path / "run/report.json").read_text(encoding="utf-8"))
    text = (tmp_path / "run/report.md").read_text(encoding="utf-8")
    assert result["product"]["path"] in text and "HEALTH_CLIPPATHS" in text and "没有验证" in text
    # A finished run has nothing to repeat.
    assert resume(tmp_path)[0] == 0 and len(steps.calls) == 3


def test_failed_import_continues_without_converting_again(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch, ["failed", "ok"])
    code, receipt = start(tmp_path, editor)
    assert (code, receipt["result"]["reason"]["code"]) == (2, "FAILED")
    assert states(receipt) == {"identify": ("ok", 1), "convert": ("ok", 1), "import": ("error", 1), "check": ("planned", 0)}
    assert receipt["result"]["next"] == ["grea", "workflow", "run-resume", "--run", str(tmp_path / "run")]
    parse(receipt["result"]["next"])
    code, receipt = resume(tmp_path)
    assert code == 0 and steps.calls == ["convert", "native-import", "native-import", "check-conversion"]
    assert states(receipt)["import"] == ("ok", 2)
    assert [row["code"] for row in receipt["result"]["steps"][2]["failures"]] == ["FAILED"]
    assert (tmp_path / "run/steps/03-import/attempt-1").is_dir()


def test_package_downloads_are_retried_and_then_reported(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch, ["download", "ok"])
    code, receipt = start(tmp_path, editor)
    assert code == 0 and states(receipt)["import"] == ("ok", 2) and steps.calls.count("convert") == 1
    steps.imports = ["download"] * 3
    code, receipt = resume(tmp_path, "--from", "import")
    assert code == 2 and receipt["result"]["reason"]["code"] == "PACKAGE_DOWNLOAD" and states(receipt)["import"] == ("error", 5)


def test_interrupted_step_is_repeated(tmp_path, editor, monkeypatch):
    Commands(monkeypatch, ["interrupt", "ok"])
    code, receipt = start(tmp_path, editor)
    assert code == 2 and states(receipt)["import"] == ("interrupted", 1) and receipt["result"]["reason"]["code"] == "INTERRUPTED"
    assert resume(tmp_path)[0] == 0


def test_a_step_that_finished_after_the_flow_died_is_adopted(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch, ["ok", "ok"])
    start(tmp_path, editor)
    state = json.loads((tmp_path / "run/state.json").read_bytes())
    receipt_file = tmp_path / "run/steps/03-import/attempt-1/receipt.json"
    for receipt, imports in (('{"status": "partial", "exit_code": 1, "result": {}}', 1), ("", 2)):
        row = {key: value for key, value in state["steps"]["import"].items() if key in ("key", "command", "directory", "attempts", "startedUtc")}
        state["steps"] = {"convert": state["steps"]["convert"], "import": dict(row, status="running", outputs={}, failures=[], seconds=0)}
        write(tmp_path / "run/state.json", state)
        receipt_file.write_text(receipt)
        assert resume(tmp_path)[0] == 0 and steps.calls.count("native-import") == imports


def test_stop_after_a_step_then_continue(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch)
    code, receipt = start(tmp_path, editor, "--stop-after", "convert")
    assert code == 0 and not receipt["result"]["product"]["complete"] and receipt["result"]["next"]
    assert steps.calls == ["convert"]
    code, receipt = resume(tmp_path)
    assert code == 0 and receipt["result"]["product"]["complete"] and steps.calls.count("convert") == 1


def test_changed_results_versions_and_editors_are_not_reused(tmp_path, editor, monkeypatch):
    steps = Commands(monkeypatch, ["ok"] * 4)
    start(tmp_path, editor)
    other = editor.with_name("Other") / "Unity"
    other.parent.mkdir()
    shutil.copy(editor, other)
    code, receipt = resume(tmp_path, "--editor-path", other)
    assert code == 0 and steps.calls.count("convert") == 1 and steps.calls.count("native-import") == 2
    assert {"name": "editor", "value": str(other), "basis": "declared"} in receipt["result"]["inferred"]
    manifest = tmp_path / "run/steps/02-convert/attempt-1/output/UnityProject/manifest.json"
    manifest.write_bytes(manifest.read_bytes() + b"\n")
    assert resume(tmp_path)[0] == 0 and steps.calls.count("convert") == 2
    monkeypatch.setattr(flow_runner, "__version__", "0.0.0")
    assert resume(tmp_path)[0] == 0 and steps.calls.count("convert") == 3


def test_source_changed_since_the_run_started_is_refused(tmp_path, editor, monkeypatch):
    Commands(monkeypatch)
    assert start(tmp_path, editor)[0] == 0
    (tmp_path / "package/assets/main/index.js").write_text("changed")
    assert resume(tmp_path)[0] == 0  # A finished conversion no longer needs the source.
    code, receipt = resume(tmp_path, "--from", "convert")
    assert code == 2 and receipt["result"]["reason"]["code"] == "SOURCE_CHANGED"


def test_one_run_directory_has_one_runner(tmp_path, editor, monkeypatch):
    Commands(monkeypatch)
    start(tmp_path, editor, "--stop-after", "convert")
    flow = flow_runner.Flow(tmp_path / "run", flow_runner.Flow.document_at(tmp_path / "run"), to_project.steps())
    with flow.locked():
        code, receipt = resume(tmp_path)
        assert code == 2 and "FLOW_RUNNING" in receipt["diagnostics"]
    assert resume(tmp_path)[0] == 0
    for args in ((tmp_path, None), (tmp_path / "run", "unknown")):
        with pytest.raises(DevelopmentError):
            flows.resume(*args)


def test_source_gaps_are_counted_from_the_conversion(tmp_path, editor, monkeypatch):
    Commands(monkeypatch)
    source = fixture(tmp_path / "source").parent
    run = tmp_path / "new/folder/run"  # Missing parents are created with the run.
    code, receipt = cli("workflow", "to-project", "--source", source, "--output", run, "--editor-path", editor)
    gaps = next(row for row in receipt["result"]["followUps"] if row["code"] == "SOURCE_GAPS")
    assert code == 0 and gaps["count"] == sum(gaps["details"].values()) > 0


def test_a_source_without_any_recovered_resource_is_not_a_success(tmp_path, editor, monkeypatch):
    Commands(monkeypatch)
    source = tmp_path / "package"
    write(source / "config.json", dict(name="main", engineVersion="2.4.15", uuids=["00000000-0000-4000-8000-000000000001"],
                                       paths={"0": ["a", 0]}, types=["cc.Texture2D"], packs={}))
    code, receipt = cli("workflow", "to-project", "--source", source, "--output", tmp_path / "run", "--editor-path", editor)
    assert (code, receipt["status"]) == (1, "partial") and receipt["result"]["reason"]["code"] == "NOTHING_RECOVERED"
    assert not receipt["result"]["product"]["complete"]


def test_skipped_structured_recovery_fails_although_the_converter_reports_completion(tmp_path):
    source, directory = unversioned(tmp_path / "source"), tmp_path / "attempt"
    directory.mkdir()
    receipt = flow_runner.execute(["source", "convert", "--source", str(source), "--target", "unity6",
                                   "--output", str(directory / "output")], directory)
    assert receipt["result"]["completed"] is True
    # The command itself no longer reads as finished: its product is incomplete.
    assert receipt["exit_code"] == 1 and receipt["result"]["product"]["complete"] is False
    outcome = to_project.convert_judge(receipt, None, directory)
    assert (outcome.status, outcome.failure["code"]) == ("error", "SOURCE_PROFILE_REQUIRED")


def test_a_finished_conversion_exits_zero_and_the_step_agrees(tmp_path):
    source, directory = fixture(tmp_path / "source").parent, tmp_path / "attempt"
    directory.mkdir()
    receipt = flow_runner.execute(["source", "convert", "--source", str(source), "--target", "unity6",
                                   "--output", str(directory / "output")], directory)
    assert (receipt["exit_code"], receipt["status"]) == (0, "ok") and receipt["result"]["product"]["complete"]
    assert to_project.convert_judge(receipt, None, directory).status == "ok"


def test_an_unreadable_result_fails_the_step_and_keeps_a_report(tmp_path, editor, monkeypatch):
    Commands(monkeypatch)
    monkeypatch.setattr(to_project, "convert_judge", lambda receipt, flow, directory: json.loads("{"))
    code, receipt = start(tmp_path, editor)
    assert code == 2 and receipt["result"]["reason"]["code"] == "RESULT_UNREADABLE" and (tmp_path / "run/report.md").is_file()


@pytest.mark.skipif(os.name == "nt", reason="The stand-in Editor is a POSIX script")
def test_public_commands_run_as_processes_up_to_the_editor(tmp_path, editor):
    code, receipt = start(tmp_path, editor)
    assert code == 2 and states(receipt)["convert"] == ("ok", 1) and states(receipt)["import"] == ("error", 1)
    assert json.loads((tmp_path / "run/steps/03-import/attempt-1/output/execution-result.json").read_bytes())["processExitCode"] == 7


def test_flows_stay_out_of_the_historical_stage_commands():
    from grea.compat.develop_cli import parser as develop
    from grea.compat.recover_cli import parser as recover

    for parser in (develop(), recover()):
        names = next(action.choices for action in parser._actions if action.choices)
        assert not {"to-project", "run-resume"} & set(names)
    assert to_project.EDITOR_VERSION == EDITOR
