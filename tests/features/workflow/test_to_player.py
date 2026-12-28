"""The to-player flow: what it fills in, when it stops, and what each step's receipt means."""

import json
from pathlib import Path

import pytest
from jsonschema import Draft202012Validator

from grea.contracts.flow import DOCUMENT
from grea.features.workflow import flow_runner, flows, to_player

from development.test_build_player import unity_project
from development.test_build_player import write
from .test_to_project import cli, parse, states


@pytest.fixture
def bench(tmp_path, monkeypatch):
    monkeypatch.setattr(to_player, "supported", lambda: True)
    write(tmp_path / "Unity", "")
    return unity_project(tmp_path / "project").parent


def call(bench, *extra):
    return cli("workflow", "to-player", "--project", bench / "project", "--output", bench / "run",
               "--editor-path", bench / "Unity", "--prepare-method", "Game.Content.Pack", "--define", "GAME_QA", *extra)


def suite(bench, **runner):
    """A valid suite with one case. Its own Player does not exist: the flow puts the new one in its place."""
    write(bench / "scene.json", {"id": "one"})
    return write(bench / "suite.json", dict(
        schemaVersion=1, contract="grea-qa-progression-suite/1", profiles={"default": "/profile"},
        cases=[dict(id="one", profile="default", scenario=str(bench / "scene.json"), seed="fresh")],
        runner=dict(app="Build/old.app", server=dict(command=["/server"], readyEnv="READY"), player=dict(scenarioEnv="SCENE"),
                    gateway="server-data/gateway.jsonl",
                    snapshot=dict(sqlite="server-data/save.sqlite", query="SELECT 1", jsonColumnKey="Account"), **runner)))


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_dry_run_plans_public_commands_and_writes_nothing(bench):
    code, receipt = call(bench, "--dry-run", "--suite", suite(bench))
    result = receipt["result"]
    assert code == 0 and result["dryRun"] and not (bench / "run").exists()
    Draft202012Validator(DOCUMENT).validate(result)
    assert [row["id"] for row in result["steps"]] == list(flows.STEP_NAMES["to-player"])
    for row in result["steps"]:
        parse(row["command"])


def reason(bench, *extra):
    code, receipt = call(bench, *extra)
    assert code == 3 and receipt["status"] == "blocked" and not (bench / "run").exists()
    Draft202012Validator(DOCUMENT).validate(receipt["result"])
    return receipt["result"]["reason"]


def test_it_stops_before_the_first_step_when_something_is_unclear(bench, monkeypatch):
    project = bench / "project"
    write(project / "Assets/Scenes/Boot.unity", "x").rename(project / "Assets/Scenes/One.unity")
    write(project / "Assets/Scenes/Two.unity", "x")
    unclear = reason(bench)
    assert unclear["code"] == "SCENE_UNCLEAR" and unclear["details"] == ["Assets/Scenes/One.unity", "Assets/Scenes/Two.unity"]
    code, receipt = call(bench, "--dry-run", "--scene", "Assets/Scenes/Two.unity")
    assert code == 0 and {"name": "场景", "value": ["Assets/Scenes/Two.unity"], "basis": "declared"} in receipt["result"]["inferred"]
    for extra, name in ((("--scene", "Assets/Absent.unity"), "SCENE_MISSING"), (("--viewport", "big"), "VIEWPORT_SIZE"),
                        (("--prepare-method", "Pack"), "PREPARE_METHOD"),
                        (("--define", "A;B"), "BUILD_DEFINES")):
        code, receipt = call(bench, *extra)
        assert code == 2 and name in receipt["diagnostics"]
    write(project / "ProjectSettings/ProjectVersion.txt", "m_EditorVersion: 2022.3.1f1\n")
    assert reason(bench)["code"] == "UNITY_PROJECT_VERSION"
    (project / "ProjectSettings/ProjectVersion.txt").unlink()
    assert reason(bench)["code"] == "PROJECT_UNKNOWN"
    monkeypatch.setattr(to_player, "supported", lambda: False)
    assert reason(bench)["code"] == "PLATFORM_UNSUPPORTED"


def test_the_output_stays_out_of_the_project(bench):
    code, receipt = cli("workflow", "to-player", "--project", bench / "project", "--output", bench / "project/Build/x")
    assert code == 2 and "FLOW_OUTPUT_OVERLAP" in receipt["diagnostics"]


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_an_invalid_suite_is_refused_without_showing_its_values(bench):
    path = suite(bench, env={"TOKEN": 12345678})
    code, receipt = call(bench, "--suite", path)
    assert code == 2 and "SUITE_INVALID" in receipt["diagnostics"] and "12345678" not in receipt["diagnostics"]


class Steps:
    """Stand-in for the step processes; a test replaces the answer of single commands."""

    def __init__(self, bench, monkeypatch):
        self.bench, self.calls, self.smoke, self.build_log, self.counts = bench, [], {}, None, dict(passed=2, failed=0)
        self.errors, self.suite = dict(count=0, messages=[]), {}
        monkeypatch.setattr(flow_runner, "execute", self)

    def __call__(self, argv, directory, *run):
        self.calls.append(argv[1])
        options = parse(["grea", *argv])
        output = Path(options.out if hasattr(options, "out") else options.output)
        data = getattr(self, argv[1].replace("-", "_"))(options, output)
        if data is None:
            return dict(status="error", exit_code=2, result=dict(diagnostics=[dict(code="UNITY_NATIVE_FAILED", message="failed")]))
        return dict(status="ok", exit_code={"failed": 2, "not_checked": 3}.get(data.get("status"), 0), result=dict(data=data))

    def player_copy(self, options, output):
        report = write(output / "player-copy.json", {})
        return dict(status="ok", sourceSha256="5" * 64, report=str(report),
                    changes=dict(monoInsteadOfIl2cpp=True))

    def made(self, path, **more):
        write(path, {})
        return dict(status="ok", manifest=str(path), manifestSha256=flow_runner.sha(path.read_bytes()), **more)

    def player_build(self, options, output):
        if self.build_log:
            write(output / "build-1/apply.log", self.build_log)
            return None
        assert options.scene == ["Assets/Scenes/Boot.unity"] and options.product_name == "MyGame2"
        assert (options.prepare_method, options.define) == (["Game.Content.Pack"], ["GAME_QA"])
        return self.made(output / "build-1/artifact-manifest.json", buildErrors=self.errors)

    def player_package(self, options, output):
        return self.made(output / "artifact-manifest.json", player=str(output / "player/My.app"))

    def player_smoke(self, options, output):
        assert options.viewport == "750x1334"
        return dict(status="ok", findings=[], seconds=30.2, exceptions=0, missingScripts=0, report="r", log="l",
                    screen=dict(path="/screen.jpg", size=[750, 1334], plainColor=False)) | self.smoke

    def progression_suite(self, options, output):
        document = json.loads(Path(options.manifest).read_bytes())
        assert document["runner"]["app"].endswith("player/My.app") and document["runner"]["env"]["GREA_VIEWPORT"] == "750x1334"
        status = "failed" if self.counts["failed"] else "passed"
        return dict(status=status, counts=self.counts, report="results.json", summary="summary.md", textIssues=0) | self.suite


def resume(bench, *extra):
    return cli("workflow", "run-resume", "--run", bench / "run", *extra)


def test_without_a_suite_the_report_says_that_gameplay_was_not_tested(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    code, receipt = call(bench)
    result = receipt["result"]
    assert code == 0 and steps.calls == ["player-copy", "player-build", "player-package", "player-smoke"]
    assert result["product"]["complete"] and result["product"]["path"].endswith("My.app")
    assert result["product"]["facts"]["截图"] == "/screen.jpg" and "没有提供测试清单" in result["notVerified"][0]
    assert [row["code"] for row in result["followUps"]] == ["TEST_BACKEND"]
    Draft202012Validator(DOCUMENT).validate(result)


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_a_suite_runs_on_the_new_player_and_decides_the_result(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.counts = dict(passed=1, failed=1)
    path = suite(bench)
    code, receipt = call(bench, "--suite", path)
    assert code == 1 and receipt["result"]["reason"]["code"] == "SUITE_FAILED" and not receipt["result"]["product"]["complete"]
    assert "没有覆盖" in receipt["result"]["notVerified"][0]
    steps.counts = dict(passed=2, failed=0)
    write(bench / "scene.json", {"id": "changed"})  # A changed scenario is tested again; the build is not repeated.
    code, receipt = resume(bench)
    assert code == 0 and receipt["result"]["product"]["facts"]["测试"] == "2/2 通过"
    assert steps.calls.count("player-build") == 1 and steps.calls.count("progression-suite") == 2


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_a_suite_that_checked_nothing_is_neither_passed_nor_broken(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.suite = dict(status="not_checked")
    code, receipt = call(bench, "--suite", suite(bench))
    result = receipt["result"]
    assert code == 1 and result["reason"]["code"] == "SUITE_NOT_CHECKED" and not result["product"]["complete"]
    assert states(receipt)["suite"] == ("partial", 1) and result["product"]["facts"]["测试"] == "没有检查"
    for audit, expected in (("not_checked", True), ("partly_checked", True), ("clean", False)):
        steps.suite = dict(textAudit=audit)
        code, receipt = resume(bench, "--from", "suite")
        codes = [row["code"] for row in receipt["result"]["followUps"]]
        assert code == 0 and ("SUITE_TEXTS_NOT_CHECKED" in codes) is expected


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_a_player_that_does_not_start_is_not_tested_further(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.smoke = dict(status="partial", screen=None, findings=[dict(code="PLAYER_EXITED", message="code 3"),
                                                                dict(code="PLAYER_NO_PICTURE", message="none")])
    code, receipt = call(bench, "--suite", suite(bench))
    assert code == 2 and receipt["result"]["reason"]["code"] == "PLAYER_EXITED" and "progression-suite" not in steps.calls


def test_startup_exceptions_leave_a_usable_but_unaccepted_player(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.smoke = dict(screen=dict(path="/screen.jpg", size=[750, 1334], plainColor=True))
    code, receipt = call(bench)
    assert code == 1 and receipt["result"]["reason"]["code"] == "SCREEN_PLAIN"  # Nothing proves that the game drew anything.
    steps.smoke = dict(status="partial", exceptions=2, findings=[dict(code="PLAYER_EXCEPTIONS", message="Null", count=2)],
                       screen=dict(path="/screen.jpg", size=[750, 1334], plainColor=True))
    code, receipt = resume(bench, "--from", "smoke")
    result = receipt["result"]
    assert code == 1 and result["reason"]["count"] == 2 and result["product"]["path"] and not result["product"]["complete"]
    steps.smoke = dict(status="partial", findings=[dict(code="PLAYER_SOURCE_ERRORS", message="stopped", count=1)],
                       screen=dict(path="/screen.jpg", size=[750, 1334], plainColor=False))
    code, receipt = resume(bench, "--from", "smoke")
    assert code == 1 and receipt["result"]["reason"]["code"] == "PLAYER_SOURCE_ERRORS"


def test_a_build_with_logged_errors_is_tested_but_not_accepted(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.errors = dict(count=23, messages=["Shader error"])
    code, receipt = call(bench)
    result = receipt["result"]
    assert code == 1 and result["reason"]["code"] == "BUILD_ERRORS" and result["reason"]["count"] == 23
    assert steps.calls[-1] == "player-smoke" and result["product"]["path"] and not result["product"]["complete"]


def test_a_failed_build_names_the_compile_error_and_continues_there(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.build_log = "Assets/A.cs(1,2): error CS0103: x\n"
    code, receipt = call(bench)
    assert code == 2 and receipt["result"]["reason"]["code"] == "SCRIPT_COMPILE"
    assert states(receipt)["build"] == ("error", 1) and states(receipt)["package"] == ("planned", 0)
    steps.build_log = "Error building Player: BuildFailedException: pack the content first\n"
    reason = resume(bench)[1]["result"]["reason"]
    assert reason["code"] == "BUILD_PLAYER" and "pack the content first" in reason["message"]
    steps.build_log = "nothing useful"
    assert resume(bench)[1]["result"]["reason"]["code"] == "UNITY_NATIVE_FAILED"
    steps.build_log = None
    assert resume(bench)[0] == 0 and steps.calls.count("player-copy") == 1


def test_a_project_changed_during_the_run_needs_a_new_run(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    real = steps.player_copy
    steps.player_copy = lambda options, output: write(bench / "project/Assets/New.cs", "1") and real(options, output)
    code, receipt = call(bench)
    assert code == 2 and receipt["result"]["reason"]["code"] == "SOURCE_CHANGED"
    assert resume(bench)[1]["result"]["reason"]["code"] == "SOURCE_CHANGED" and steps.calls == ["player-copy"]


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_a_project_without_a_suite_gets_a_first_one_and_runs_it(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    steps.counts = dict(passed=1, failed=0)
    code, receipt = call(bench, "--starter")
    assert code == 2 and receipt["result"]["reason"]["code"] == "STARTER_NO_SCREEN" and "progression-suite" not in steps.calls
    outline = write(bench / "outline.json", dict(contract="grea-steps-outline/1", roots=["Canvas"], texts=[], buttons=[
        dict(root="Canvas", name="Start", path="/Start", text="开始", reachable=True, since=2)]))
    steps.smoke = dict(outline=str(outline), home=str(bench / "home"))
    code, receipt = resume(bench)
    result = receipt["result"]
    assert code == 0 and result["product"]["complete"] and result["product"]["facts"]["测试"] == "1/1 通过"
    assert result["product"]["facts"]["启动后能点的按钮"] == "Start（开始）" and "没有点任何按钮" in result["notVerified"][0]
    first = bench / "run/first-suite/first.json"
    assert json.loads(first.read_text(encoding="utf-8"))["steps"][0]["visible"] == ["Start"]
    write(first, {"id": "first", "steps": [{"root": "Canvas", "click": "Start"}]})  # The project goes on from here.
    code, receipt = resume(bench)
    assert code == 0 and steps.calls.count("player-smoke") == 2 and steps.calls.count("progression-suite") == 2
    assert json.loads(first.read_text())["steps"][0]["click"] == "Start"


def test_a_suite_and_a_starter_exclude_each_other(bench):
    code, _ = call(bench, "--starter", "--suite", "x.json")
    assert code == 2 and not (bench / "run").exists()


def test_the_step_runner_of_the_project_is_named_when_it_differs(bench, monkeypatch):
    steps = Steps(bench, monkeypatch)
    real = steps.player_copy
    for state, code in (("old", "STEP_RUNNER_OLD"), ("no-ugui", "STEP_RUNNER_NO_UGUI")):
        steps.player_copy = lambda options, output: (lambda data: data | dict(changes=data["changes"] | dict(stepRunner=state)))(real(options, output))
        outcome = to_player.copy_judge(dict(exit_code=0, result=dict(data=steps.player_copy(None, bench / state))),
                                       type("Flow", (), dict(request=dict(project=str(bench / "project")),
                                                             source=dict(stateSha256=to_player.state_digest(str(bench / "project"))))), bench)
        assert outcome.status == "ok" and code in [row["code"] for row in outcome.follow_ups]


@pytest.mark.skipif(flow_runner.os.name == "nt", reason="A suite names its files by absolute POSIX paths")
def test_results_below_a_profile_are_refused_before_the_build(bench):
    path = suite(bench)
    document = json.loads(path.read_text())
    document["profiles"]["default"] = "."
    code, receipt = call(bench, "--suite", write(path, document))
    assert code == 2 and "FLOW_OUTPUT_OVERLAP" in receipt["diagnostics"] and not (bench / "run").exists()
    for name in ("server", "gateway", "snapshot"):
        del document["runner"][name]
    document["runner"]["save"] = {"file": "save.json"}  # Without a server the folder is not read.
    code, _ = call(bench, "--dry-run", "--suite", write(path, document))
    assert code == 0
