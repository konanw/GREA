"""The to-project flow for Unity mini games: identification, the plan, step verdicts and continuation."""

from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

pytest.importorskip("UnityPy")
brotli = pytest.importorskip("brotli")

from grea.contracts.flow import DOCUMENT  # noqa: E402
from grea.features.workflow import flow_runner, unity_minigame  # noqa: E402
from grea.features.workflow.source_identity import identify  # noqa: E402
from grea.features.source.unity_minigame import prepare  # noqa: E402

from features.source.test_unity_minigame import LOADER, complete, game, results  # noqa: E402
from recovery.test_package import wxpackage  # noqa: E402

from .test_to_project import cli, editor, parse, resume, states, write  # noqa: E402,F401


def test_a_mini_game_is_recognised_by_its_unity_files(tmp_path):
    packages, _ = game(tmp_path)
    found = identify(packages)
    assert (found["engine"], found["engineVersion"], found["files"]) == ("unity", "6000.6.2t1", 3)
    assert found["evidence"][0].endswith(".webgl.data.unityweb.bin.txt")
    single = tmp_path / "single.wxapkg"
    single.write_bytes(wxpackage({"game.json": b"{}", "wasmcode/0.webgl.wasm.code.unityweb.wasm.br": b"x"}))
    assert (identify(single)["engine"], identify(single)["engineVersion"]) == ("unity", None)


def test_a_game_that_keeps_all_its_data_on_a_server_needs_its_downloads(tmp_path, editor):  # noqa: F811
    _, cache = game(tmp_path)
    package = tmp_path / "code.wxapkg"
    package.write_bytes(wxpackage({"game.json": b"{}", "game.js": LOADER}))
    run = ("workflow", "to-project", "--source", package, "--output", tmp_path / "out", "--editor-path", editor, "--dry-run")
    code, receipt = cli(*run)
    assert (code, receipt["result"]["reason"]["code"]) == (3, "SOURCE_UNITY_NOT_SUPPORTED") and "--remote" in receipt["result"]["reason"]["message"]
    code, receipt = cli(*run, "--remote", cache)
    assert code == 0 and [row["id"] for row in receipt["result"]["steps"]] == list(unity_minigame.STEPS)
    _, report = prepare(package, [cache], tmp_path / "prepared", jobs=1)
    assert report["playerData"]["origin"] == "remote" and len(report["bundles"]) == 1


def test_the_plan_names_public_commands_and_writes_nothing(tmp_path, editor):  # noqa: F811
    packages, cache = game(tmp_path)
    out = tmp_path / "out"
    code, receipt = cli("workflow", "to-project", "--source", packages, "--remote", cache, "--output", out, "--editor-path", editor, "--dry-run")
    result = receipt["result"]
    Draft202012Validator(DOCUMENT).validate(result)
    assert code == 0 and not out.exists() and [row["id"] for row in result["steps"]] == list(unity_minigame.STEPS)
    for row in result["steps"]:
        parse(row["command"])
    assert str(cache) in result["steps"][0]["command"]


class Commands:
    """Stand-in for the step processes: the real preparation, then scripted results of the long steps."""

    def __init__(self, monkeypatch):
        self.calls, self.real = [], flow_runner.execute
        self.missing, self.conversion, self.imported = complete()
        self.conversion.update(project="P")
        self.imported.update(project="Q", unloadablePrefabs=[])
        monkeypatch.setattr(flow_runner, "execute", self)

    def __call__(self, argv, directory, *run):
        self.calls.append(argv[1])
        output = Path(parse(["grea", *argv]).output)
        if argv[1] in ("prepare-unity-minigame", "report-unity-minigame"):
            return self.real(argv, directory, *run)
        if argv[1] == "convert-unity-minigame":
            write(output / "conversion.json", self.conversion)
        elif argv[1] == "import-unity-minigame":
            write(output / "import.json", self.imported)
        else:
            return {"status": "ok", "exit_code": 0, "result": {"data": {"found": [], "checks": {}, "notChecked": [], "report": str(output / "x.json")}}}
        return {"status": "partial", "exit_code": 1, "result": {}}


def test_a_complete_run_ends_with_the_project_and_a_report(tmp_path, editor, monkeypatch):  # noqa: F811
    steps = Commands(monkeypatch)
    packages, cache = game(tmp_path)
    run = ("workflow", "to-project", "--source", packages, "--remote", cache, "--output", tmp_path / "run", "--editor-path", editor)
    code, receipt = cli(*run)
    result = receipt["result"]
    Draft202012Validator(DOCUMENT).validate(result)
    assert (code, result["status"]) == (0, "ok"), result
    assert steps.calls == ["prepare-unity-minigame", "convert-unity-minigame", "import-unity-minigame", "check-conversion", "report-unity-minigame"]
    assert result["product"]["complete"] and result["product"]["path"] == "Q"
    assert result["product"]["facts"]["来源"] == "团结引擎 6000.6.2t1" and result["product"]["facts"]["能加载的 Prefab"] == "4/4"
    codes = {row["code"] for row in result["followUps"]}
    assert codes >= {"SCRIPT_FIELDS_LIMITED", "SCRIPTS_FIELDS_ONLY", "SCRIPTS_MISSING", "SHADERS_NOT_RECOVERED", "PIPELINE_DEFAULT"}
    assert any("C# 方法体" in row for row in result["notVerified"])
    report = tmp_path / "run/steps/06-report/attempt-1/output/恢复报告.md"
    assert "来源：团结引擎 6000.6.2t1" in report.read_text(encoding="utf-8")
    # A finished run has nothing to repeat, and a Prefab that does not load keeps the project.
    assert resume(tmp_path)[0] == 0 and len(steps.calls) == 5
    steps.imported["unloadablePrefabs"] = [dict(path="Assets/B.prefab")]
    code, receipt = resume(tmp_path, "--from", "import")
    assert receipt["result"]["status"] == "partial" and states(receipt)["convert"] == ("ok", 1)
    assert "Assets/B.prefab" in (tmp_path / "run/steps/06-report/attempt-2/output/恢复报告.md").read_text(encoding="utf-8")


def judged(judge, name, value, tmp_path, code=1, result=None):
    write(tmp_path / "output" / name, value)
    return judge(dict(exit_code=code, result=result or {}), None, tmp_path)


def test_a_conversion_without_any_asset_is_a_failure(tmp_path):
    _, conversion, _ = complete()
    conversion.update(project="P")
    assert judged(unity_minigame.convert_judge, "conversion.json", conversion, tmp_path).status == "ok"
    empty = judged(unity_minigame.convert_judge, "conversion.json", dict(conversion, assets={".mat": 3}), tmp_path)
    assert (empty.status, empty.failure["code"]) == ("error", "NOTHING_RECOVERED")


def test_the_reason_of_a_failed_step_reaches_the_report(tmp_path):
    receipt = dict(exit_code=2, result=dict(diagnostics=[dict(code="UNITY_DATA_MISSING", message="没有主数据")]))
    outcome = unity_minigame.prepare_judge(receipt, None, tmp_path)
    assert (outcome.status, outcome.failure["code"], outcome.failure["message"]) == ("error", "UNITY_DATA_MISSING", "没有主数据")
    stopped = dict(status="failed", reason=dict(code="IMPORT_TIMEOUT", message="超时"))
    assert judged(unity_minigame.import_judge, "import.json", stopped, tmp_path).failure["code"] == "IMPORT_TIMEOUT"


@pytest.mark.parametrize("version, plain", [("2022.3.62t7", "2022.3.62f1"), ("2021.3.8f1c1", "2021.3.8f1"), ("6000.0.1f1", "6000.0.1f1")])
def test_the_health_check_compares_unity_versions(version, plain):
    assert unity_minigame.plain_version(version) == plain


def test_what_was_given_and_not_recovered_makes_the_run_partial(tmp_path):
    """Files that were not given are follow-up work; with a bundle, a component or a Prefab lost the run is partial."""
    prepared, conversion, imported = complete()
    conversion.update(project="P")
    imported.update(project="Q")
    prepare = lambda **changes: judged(unity_minigame.prepare_judge, "prepared.json", dict(prepared, **changes), tmp_path)
    convert = lambda **changes: judged(unity_minigame.convert_judge, "conversion.json", dict(conversion, **changes), tmp_path)
    load = lambda **changes: judged(unity_minigame.import_judge, "import.json", dict(imported, **changes), tmp_path)
    assert [step().status for step in (prepare, convert, load)] == ["ok"] * 3
    assert {"TEXTURES_NOT_GIVEN", "BUNDLES_NOT_GIVEN"} <= {row["code"] for row in prepare().follow_ups}
    one = prepare(unreadable=[dict(name="a", reason="LZ4BlockError: x")])
    assert (one.status, one.failure["code"], one.failure["count"]) == ("partial", "BUNDLES_UNREADABLE", 1) and one.outputs["prepared"]
    assert "给出 5 个资源包，读出 4 个" in one.failure["message"]
    unread = convert(components=dict(read=9, unread=2, reasons=[]), batches=[dict(bundles=3, leftOut=[dict(name="b", reason="x")])])
    assert (unread.status, unread.failure["code"], unread.follow_ups[0]["code"]) == ("partial", "BUNDLES_LEFT_OUT", "COMPONENTS_UNREAD")
    lost = load(unloadablePrefabs=[dict(path="Assets/B.prefab")])
    assert (lost.status, lost.failure["code"]) == ("partial", "PREFABS_NOT_LOADED") and lost.outputs["project"] == "Q"
    silent = [dict(path="Assets/A.wav", kind="sound", detail="Failed decoding audio clip.")]
    unusable = load(unusableAssets=silent)
    assert (unusable.status, unusable.failure["code"], unusable.failure["count"]) == ("partial", "ASSETS_NOT_USABLE", 1) and "音频 1" in unusable.failure["message"]
    both = load(unloadablePrefabs=[dict(path="Assets/B.prefab")], unusableAssets=silent)
    assert (both.failure["code"], both.follow_ups[0]["code"]) == ("PREFABS_NOT_LOADED", "ASSETS_NOT_USABLE")


def test_a_run_with_unread_bundles_ends_partial_with_exit_code_1(tmp_path, editor, monkeypatch):  # noqa: F811
    Commands(monkeypatch)
    packages, cache = game(tmp_path)
    (cache / "StreamingAssets/own.bundle").write_bytes(b"UnityFS\0" + bytes(range(1, 200)))
    code, receipt = cli("workflow", "to-project", "--source", packages, "--remote", cache, "--output", tmp_path / "run", "--editor-path", editor)
    result = receipt["result"]
    assert (code, result["status"], result["reason"]["code"], result["product"]["complete"]) == (1, "partial", "BUNDLES_UNREADABLE", False)
    top = (tmp_path / "run/steps/06-report/attempt-1/output/恢复报告.md").read_text(encoding="utf-8").split("## ")[0]
    assert "部分完成" in top and "读不出 1 个" in top
